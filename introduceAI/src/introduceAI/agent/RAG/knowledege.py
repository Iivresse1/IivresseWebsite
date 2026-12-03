import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import numpy as np
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_text_splitters import RecursiveCharacterTextSplitter
from markitdown import MarkItDown
from pydantic import AnyHttpUrl, BaseModel, Field, model_validator

from agent.observability import observed_span, record_llm_usage

class TranscriptSegment(BaseModel):
    start_seconds: float = Field(ge=0, allow_inf_nan=False)
    end_seconds: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_segment(self):
        if self.end_seconds <= self.start_seconds or not self.text.strip():
            raise ValueError("字幕片段需要正文，且结束时间必须晚于开始时间")
        return self


class VideoTranscript(BaseModel):
    title: str = Field(min_length=1)
    url: AnyHttpUrl
    segments: list[TranscriptSegment] = Field(min_length=1)


class KnowledgeBase:

    """同步公开资料，执行本轮知识检索"""

    def __init__(self,root:Path,embeddings,model,hyde_threshold:float)->None:
        """保存入库和检索使用的依赖。"""
        self._root=root.resolve(strict=True)
        self._embeddings=embeddings
        self._model=model
        self._hyde_threshold=hyde_threshold
        self._converter=MarkItDown(enable_plugins=False)
        self._splitter=RecursiveCharacterTextSplitter(chunk_size=800,chunk_overlap=120)
        self._files={}
        self._snapshot=([],None,None)

    def sync(self)->None:
        """转换变更文件，并发布一致的索引和整库摘要。"""
        with observed_span("rag.sync") as span:
            files={}
            for path in sorted(self._root.rglob("*")):
                is_transcript=path.name.lower().endswith(".transcript.json")
                if ((not is_transcript and path.suffix.lower() not in {".md",".txt",".html",".pdf",".docx",".pptx",".xlsx"})
                    or not path.is_file() or not path.resolve().is_relative_to(self._root)):
                    continue
                source=path.relative_to(self._root).as_posix()
                raw=path.read_bytes()
                digest=sha256(raw).hexdigest()
                previous=self._files.get(source)
                if previous is not None and previous[0] == digest:
                    files[source]=previous
                    continue
                with observed_span("rag.convert"):
                    if is_transcript:
                        rows=self._transcript_rows(raw,source)
                        chunks=[f"{row['title']}\n{row['content']}" for row in rows]
                    else:
                        markdown=self._converter.convert_local(str(path)).text_content
                        if sha256(path.read_bytes()).hexdigest() != digest:
                            raise RuntimeError("资料在转换期间发生变化")
                        chunks=self._splitter.split_text(markdown)
                        rows=[
                            {"source":f"{source}#chunk-{index}","content":chunk}
                            for index,chunk in enumerate(chunks,start=1)
                        ]
                with observed_span("embedding.call",attributes={"role":"rag.index","input_count":len(chunks)}):
                    vectors=self._embeddings.embed_documents(chunks) if chunks else []
                files[source]=(digest,rows,vectors)

            if files.keys() == self._files.keys() and all(
                files[source][0] == self._files[source][0] for source in files
            ):
                return

            rows=[row for _,items,_ in files.values() for row in items]
            vectors=[vector for _,_,items in files.values() for vector in items]
            summary_vector=None
            matrix=None
            if rows:
                excerpts=[
                    f"{source}\n{items[0]['content'][:300]}"
                    for source,(_,items,_) in files.items() if items
                ]
                summary=self._ask(
                    "rag.summary",
                    "用 300 字以内概括资料库覆盖的主题和专有名词。输入是资料摘录。",
                    "\n\n".join(excerpts)[:12000],
                )
                if summary:
                    summary_vector=self._embed([summary])[0]
                matrix=self._normalize(vectors)
            self._snapshot=(rows,matrix,summary_vector)
            self._files=files
            span.set_attributes({"rag.document_count":len(files),"rag.chunk_count":len(rows)})

    @staticmethod
    def _transcript_rows(raw:bytes,source:str)->list[dict[str,str|float]]:
        transcript=VideoTranscript.model_validate_json(raw)
        url=str(transcript.url)
        parts=urlsplit(url)
        params=[(key,value) for key,value in parse_qsl(parts.query,keep_blank_values=True) if key not in {"t","start"}]
        rows=[]
        for index,segment in enumerate(transcript.segments,start=1):
            timestamp=urlencode([*params,("t",int(segment.start_seconds))])
            rows.append({
                "source":f"{source}#segment-{index}",
                "content":segment.text.strip(),
                "title":transcript.title.strip(),
                "url":url,
                "start_seconds":segment.start_seconds,
                "end_seconds":segment.end_seconds,
                "playback_url":urlunsplit(parts._replace(query=timestamp,fragment="")),
            })
        return rows

    def search(self,query:str,question:str,*,model=None)->list[dict[str,str|float]]:
        """用原始问题决定 HyDE，用工具查询词和扩展查询召回资料。"""
        with observed_span("rag.retrieve",attributes={"rag.source":"project_kb"}) as span:
            rows,matrix,summary_vector=self._snapshot
            span.set_attribute("rag.hyde_threshold",self._hyde_threshold)
            if matrix is None:
                span.set_attributes({"rag.strategy":"mqe","rag.hit_count":0})
                return []
            vectors=self._embed([question] if query == question else [question,query])
            similarity=float(vectors[0] @ summary_vector) if summary_vector is not None else None
            use_hyde=similarity is not None and similarity >= self._hyde_threshold
            if similarity is not None:
                span.set_attribute("rag.summary_similarity",similarity)
            span.set_attribute("rag.strategy","mqe_hyde" if use_hyde else "mqe")

            expanded=self._ask("rag.mqe","输出两条语义互补的检索问法，每行一条。",query,model=model)
            queries=[line.strip() for line in expanded.splitlines() if line.strip()][:2]
            if use_hyde:
                hypothetical=self._ask(
                    "rag.hyde",
                    "生成一段可能出现在资料库中的简短正文，作为语义检索线索。",
                    query,
                    model=model,
                )
                if hypothetical:
                    queries.append(hypothetical)
            original=list(dict.fromkeys([question,query]))
            additional=[text for text in dict.fromkeys(queries) if text not in original]
            if additional:
                vectors=np.vstack((vectors,self._embed(additional)))
            ranks=defaultdict(float)
            for scores in vectors @ matrix.T:
                for rank,index in enumerate(np.argsort(-scores,kind="stable")[:5],start=1):
                    ranks[int(index)]+=1/(60+rank)
            res=[rows[index] for index in sorted(ranks,key=ranks.get,reverse=True)[:3]]
            span.set_attributes({"rag.candidate_count":len(ranks),"rag.hit_count":len(res)})
            return res

    def _ask(self,role:str,instructions:str,text:str,*,model=None)->str:
        """执行一次检索相关的模型调用并记录用量。"""
        with observed_span("llm.call",attributes={"role":role}) as span:
            res=(self._model if model is None else model).invoke([
                SystemMessage(content=instructions),
                HumanMessage(content=json.dumps(text,ensure_ascii=False)),
            ])
            record_llm_usage(span,role,res)
            return res.text.strip()

    def _embed(self,texts:list[str])->np.ndarray:
        """批量向量化查询文本并记录输入条数。"""
        with observed_span("embedding.call",attributes={"role":"rag.query","input_count":len(texts)}):
            return self._normalize(self._embeddings.embed_documents(texts))

    @staticmethod
    def _normalize(vectors)->np.ndarray:
        """将非零向量单位化以便用点积计算余弦相似度。"""
        matrix=np.asarray(vectors,dtype=float)
        norm=np.linalg.norm(matrix,axis=1,keepdims=True)
        return matrix/np.where(norm == 0,1,norm)
