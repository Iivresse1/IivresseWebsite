import json,os
from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agent.core.react import LoopResult
from agent.observability import observed_span, record_llm_usage
from agent.prompt.prompt import VERIFIER_PROMPT


class Judge(BaseModel):

    """记录复核的结论/缺口"""

    approved:bool

    feedback:str=Field(description="复核未通过时向用户说明缺口，通过则为空")
    revised_answer:str=Field(default="",description="查询或问答未通过时可直接发送给用户的完整修正回复")


class Verifier:

    """检查执行结果是否满足本轮需求"""

    def __init__(self,model:BaseChatModel):
        
        """配置复核结果的结构化输出，并保留原始消息供计量。"""

        self._model=model.with_structured_output(Judge,method="function_calling",include_raw=True)


    def verify(self,messages:Sequence[BaseMessage],
               todo_list:Sequence[str],
               result:LoopResult)->Judge:

        """对照会话，todolist以及工具结果复核候选回复"""

        images=[]
        conversation=[]
        for msg in messages:
            content=msg.content
            if isinstance(msg,HumanMessage) and isinstance(content,list):
                content=[]
                for block in msg.content:
                    if isinstance(block,dict) and block.get("type") == "image_url":
                        images.append(block)
                        content.append(f"[附图 {len(images)}]")
                    else:
                        content.append(block)
            conversation.append({"role":msg.type,"content":content})
        evidence={"conversation":conversation,
                  "todo_list":list(todo_list),
                  "candidate_reply":result["candidate"].content,
                  "tool_results":[{"tool":res.name,
                                 "status":res.status,
                                 "content":res.content}
                                 for res in result["tool_results"]]
                 }

        evidence_text=json.dumps(evidence,ensure_ascii=False)
        evidence_content=[{"type":"text","text":evidence_text},*images] if images else evidence_text
        with observed_span("llm.call",attributes={"role":"verifier"}) as span:
            res=self._model.invoke([
                SystemMessage(content=VERIFIER_PROMPT),
                HumanMessage(content=evidence_content),
            ])
            record_llm_usage(span,"verifier",res["raw"])
            if res["parsing_error"] is not None:
                raise res["parsing_error"]
            return Judge.model_validate(res["parsed"])
