import json
from collections.abc import Callable, Sequence
from typing import TypedDict
from urllib.parse import urlsplit

from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware, wrap_model_call, wrap_tool_call
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from opentelemetry.trace import Status, StatusCode

from agent.observability import observed_span, record_llm_usage


def web_sources(content)->list[dict[str,str]]:
    """从网页搜索回执提取可公开展示的标题和地址。"""
    if isinstance(content,str):
        try:
            content=json.loads(content)
        except ValueError:
            return []
    sources=[]
    for item in content if isinstance(content,list) else []:
        if not isinstance(item,dict) or not isinstance(url:=item.get("source"),str):
            continue
        try:
            parsed=urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme not in ("http","https") or not parsed.hostname:
            continue
        sources.append({"url":url,"title":str(item.get("title") or parsed.hostname)[:160]})
    return sources[:5]


class LoopResult(TypedDict):

    """返回本轮输出供复核"""

    candidate:AIMessage
    tool_results:list[ToolMessage]


class ReactContext(TypedDict):
    """传递本轮的工具活动回调。"""

    activity:Callable[[dict],None]|None


class React:

    """调用工具执行loop"""

    def __init__(self,model:BaseChatModel,tools:list[BaseTool],prompt:str,*,role:str="react")->None:

        """初始化模型和工具循环，并为每次调用添加追踪。"""

        @wrap_model_call
        def trace_model(request,handler):
            """记录一次 ReAct 模型调用及返回的 token 用量。"""
            if sum(isinstance(msg,ToolMessage) for msg in request.messages) >= 4:
                instructions=SystemMessage(content=prompt+"\n检索额度已用完。请直接用现有证据回答，说明缺少的细节。")
                request=request.override(tools=[],tool_choice=None,system_message=instructions)
            with observed_span("llm.call",attributes={"role":role}) as span:
                res=handler(request)
                message=next((msg for msg in reversed(res.result) if isinstance(msg,AIMessage)),None)
                record_llm_usage(span,role,message)
                return res

        @wrap_tool_call
        def trace_tool(request,handler):
            """记录并实时报告工具调用的开始和结果。"""
            name=request.tool.name if request.tool is not None else "unknown_tool"
            publish=(request.runtime.context or {}).get("activity")
            event={"kind":"tool","id":request.tool_call["id"],"name":name}
            if name in ("web_search_tool","project_search"):
                event["query"]=str(request.tool_call["args"].get("query",""))[:600]
            if publish:
                publish({**event,"status":"running"})
            status="error"
            sources=[]
            try:
                with observed_span("agent.tool",attributes={"tool.name":name}) as span:
                    try:
                        res=handler(request)
                    except OSError:
                        if name not in ("web_search_tool","project_search"):
                            raise
                        res=ToolMessage(content="检索服务暂时不可用。",name=name,
                                        tool_call_id=request.tool_call["id"],status="error")
                    if isinstance(res,ToolMessage):
                        span.set_attribute("tool.status",res.status)
                        if res.status == "error":
                            span.set_status(Status(StatusCode.ERROR))
                    status="error" if isinstance(res,ToolMessage) and res.status == "error" else "done"
                    if publish and name == "web_search_tool" and isinstance(res,ToolMessage):
                        sources=web_sources(res.content)
                    return res
            finally:
                if publish:
                    publish({**event,"status":status,"sources":sources})

        self._agent=create_agent(
            model=model,tools=tools,system_prompt=prompt,
            middleware=[ToolCallLimitMiddleware(run_limit=4),trace_model,trace_tool],
            context_schema=ReactContext,
        )

    def run(
        self,
        messages: Sequence[BaseMessage],
        todo_list: Sequence[str],
        review_feedback: str = "", *,candidate_chunks:list[str]|None=None,
        activity:Callable[[dict],None]|None=None) -> LoopResult:
        """按任务清单和复核反馈执行并返回候选回复。"""
        
        checklist = "\n".join(todo_list)
        instructions = f"本轮任务清单\n{checklist}"
        if review_feedback:
            instructions += f"\n上次复核发现的缺口：\n{review_feedback}"

        inputs = [SystemMessage(content=instructions), *messages]
        config={"recursion_limit":20}
        context={"activity":activity}
        if candidate_chunks is None:
            outputs=self._agent.invoke({"messages":inputs},config=config,context=context)
        else:
            chunks:dict[str,list[str]]={}
            for mode,data in self._agent.stream({"messages":inputs},config=config,context=context,stream_mode=["messages","values"]):
                if mode == "values":
                    outputs=data
                else:
                    message,_=data
                    if isinstance(message,AIMessageChunk) and message.id and message.text:
                        chunks.setdefault(message.id,[]).append(message.text)
            candidate_chunks.clear()
            candidate_chunks.extend(chunks.get(outputs["messages"][-1].id,[]))
        new_messages = outputs["messages"][len(inputs):]

        if not new_messages or not isinstance(new_messages[-1],AIMessage):
            raise RuntimeError("Agent didn't return candidate reply")

        return {"candidate":new_messages[-1],
                "tool_results":[msg for msg in new_messages if isinstance(msg,ToolMessage)]}
    
