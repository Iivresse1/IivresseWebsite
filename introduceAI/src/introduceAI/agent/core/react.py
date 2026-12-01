from collections.abc import Callable, Sequence
from typing import TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from agent.core.react_middleware import (
    TOOL_CALL_LIMIT,
    enforce_tool_budget,
    publish_tool_activity,
    recover_search_failure,
    trace_model_calls,
    trace_tool_calls,
)


class LoopResult(TypedDict):

    """返回本轮回复及工具回执。"""

    reply:AIMessage
    tool_results:list[ToolMessage]


class ReactContext(TypedDict):
    """传递已认证用户和本轮工具活动回调。"""

    activity:Callable[[dict],None]|None
    user_id:str|None
    allow_notepad_write:bool


class React:

    """调用工具执行loop"""

    def __init__(self,model:BaseChatModel,tools:list[BaseTool],prompt:str,*,role:str="react")->None:

        """组装模型、检索策略、工具回执和追踪。"""

        self._agent=create_agent(
            model=model,tools=tools,system_prompt=prompt,
            middleware=[
                ToolCallLimitMiddleware(run_limit=TOOL_CALL_LIMIT),
                enforce_tool_budget(prompt),
                trace_model_calls(role),
                publish_tool_activity,
                trace_tool_calls,
                recover_search_failure,
            ],
            context_schema=ReactContext,
        )

    def run(
        self,
        messages: Sequence[BaseMessage],
        todo_list: Sequence[str],
        review_feedback: str = "", *,stream_chunks:list[str]|None=None,
        activity:Callable[[dict],None]|None=None,
        user_id:str|None=None,
        allow_notepad_write:bool=False,
    ) -> LoopResult:
        """按任务清单和复核反馈执行本轮请求。"""
        
        checklist = "\n".join(todo_list)
        instructions = f"本轮任务清单\n{checklist}"
        if review_feedback:
            instructions += f"\n上次复核发现的缺口：\n{review_feedback}"

        inputs = [SystemMessage(content=instructions), *messages]
        config={"recursion_limit":20}
        context={"activity":activity,"user_id":user_id,"allow_notepad_write":allow_notepad_write}
        if stream_chunks is None:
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
            stream_chunks.clear()
            stream_chunks.extend(chunks.get(outputs["messages"][-1].id,[]))
        new_messages = outputs["messages"][len(inputs):]

        if not new_messages or not isinstance(new_messages[-1],AIMessage):
            raise RuntimeError("Agent didn't return a reply")

        return {"reply":new_messages[-1],
                "tool_results":[msg for msg in new_messages if isinstance(msg,ToolMessage)]}
    
