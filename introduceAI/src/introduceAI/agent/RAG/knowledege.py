import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import numpy as np
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_text_splitters import RecursiveCharacterTextSplitter
from markitdown import MarkItDown

from agent.model_telemetry import observe_model_call
from agent.observability import observed_span, record_trace_value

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
                if (path.suffix.lower() not in {".md",".txt",".html",".pdf",".docx",".pptx",".xlsx"}
                    or not path.is_file() or not path.resolve().is_relative_to(self._root)):
                    continue
                source=path.relative_to(self._root).as_posix()
                digest=sha256(path.read_bytes()).hexdigest()
                previous=self._files.get(source)
                if previous is not None and previous[0] == digest:
                    files[source]=previous
                    continue
                with observed_span("rag.convert"):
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

    def search(self,query:str,question:str,*,model=None)->list[dict[str,str]]:
        """用原始问题决定 HyDE，用工具查询词和扩展查询召回资料。"""
        with observed_span("rag.retrieve", attributes={
            "openinference.span.kind": "RETRIEVER", "rag.source": "project_kb",
        }) as span:
            record_trace_value(span, "input", {"query": query, "question": question})
            rows,matrix,summary_vector=self._snapshot
            span.set_attribute("rag.hyde_threshold",self._hyde_threshold)
            if matrix is None:
                span.set_attributes({"rag.strategy": "empty_index", "rag.hit_count": 0})
                record_trace_value(span, "output", {"documents": []})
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
            record_trace_value(span, "output", {"documents": res})
            return res

    def _ask(self,role:str,instructions:str,text:str,*,model=None)->str:
        """执行一次检索相关的模型调用并记录用量。"""
        model = self._model if model is None else model
        messages = [
            SystemMessage(content=instructions),
            HumanMessage(content=json.dumps(text, ensure_ascii=False)),
        ]
        return observe_model_call(role, messages, lambda: model.invoke(messages)).text.strip()

    def _embed(self,texts:list[str])->np.ndarray:
        """批量向量化查询文本。"""
        return self._normalize(self._embeddings.embed_documents(texts))

    @staticmethod
    def _normalize(vectors)->np.ndarray:
        """将非零向量单位化以便用点积计算余弦相似度。"""
        matrix=np.asarray(vectors,dtype=float)
        norm=np.linalg.norm(matrix,axis=1,keepdims=True)
        return matrix/np.where(norm == 0,1,norm)
