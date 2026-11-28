import json
import logging


from collections.abc import Callable, Iterable, Sequence

from typing import Annotated, NotRequired, TypedDict


from langchain_core.messages import HumanMessage, SystemMessage, message_chunk_to_message
from langgraph.runtime import Runtime
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from agent.core.llm import create_model
from agent.core.react import React, web_sources
from agent.core.supervisor import TODO_LISTS, Supervisor
from agent.core.tool_registry import ToolRegistry
from agent.core.verifier import Verifier
from agent.prompt.prompt import PRIMARY_PROMPT, RESEARCH_PROMPT
from agent.observability import decisions, judges, observed_span, record_llm_usage
from agent.memory.memory import Memory

logger=logging.getLogger(__name__)

class AgentContext(TypedDict):
    """save本轮用户，会话标识以及已生效的偏好"""

    preferences:dict[str,str]
    user_id:str
    thread_id:str
    candidate_chunks:NotRequired[list[str]]
    activity:NotRequired[Callable[[dict],None]]
    activity_records:NotRequired[dict[str,dict]]
    reply_delta:NotRequired[Callable[[str],None]]


class AgentInput(TypedDict):

    """追加信息"""

    messages:Annotated[list[BaseMessage],add_messages]


class AgentState(AgentInput,total=False):

    """state"""

    agent:str
    todo_list:str
    candidate_reply:AIMessage | None
    tool_results:list[ToolMessage]
    retry_count: int
    review_feedback: str
    approved:bool


def build_workflow(tools:Iterable[BaseTool],
                   research_tool_names:Sequence[str],
                   checkpointer:BaseCheckpointSaver,
                   *,memory:Memory|None=None,model=None)->CompiledStateGraph:

    """组装直接回复、派发、执行和复核节点，并绑定会话存储。"""

    if model is None:
        model=create_model()
    registry = ToolRegistry(tools)

    supervisor=Supervisor(model)
    verifier=Verifier(model)
    primary = React(model, registry.all_tools(), PRIMARY_PROMPT, role="primary")
    research = React(model, registry.select(research_tool_names), RESEARCH_PROMPT, role="research")

    def start_turn(state:AgentState,runtime:Runtime[AgentContext])->AgentState:
        """清空上轮状态，并一次选定直接回复或执行路径。"""
        reset={"retry_count":0,"review_feedback":"","approved":False,
               "candidate_reply":None,"tool_results":[]}
        return {**reset,**dispatch({**state,**reset},runtime)}

    def simple(state:AgentState,runtime:Runtime[AgentContext])->AgentState:
        """直接回复，将正文增量交给现有聊天流并保存会话消息。"""
        prompt=SystemMessage(content="你是个人网站助手。根据会话直接回答当前问题，并遵循适用的用户协作约定。")
        messages=[prompt,*messages_with_preferences(state,runtime)]
        chunks=runtime.context.get("candidate_chunks") if runtime.context else None
        publish=runtime.context.get("reply_delta") if runtime.context else None
        with observed_span("llm.call",attributes={"role":"simple"}) as span:
            if chunks is None:
                reply=model.invoke(messages)
            else:
                reply_chunk=None
                for chunk in model.stream(messages):
                    if chunk.text:
                        chunks.append(chunk.text)
                        if publish:
                            publish(chunk.text)
                    reply_chunk=chunk if reply_chunk is None else reply_chunk+chunk
                if reply_chunk is None:
                    raise RuntimeError("模型未返回回复")
                reply=message_chunk_to_message(reply_chunk)
            record_llm_usage(span,"simple",reply)
        return {"messages":[reply]}


    def dispatch(state: AgentState,runtime:Runtime[AgentContext]) -> AgentState:

        """根据当前请求和复核反馈选择执行者与任务清单。"""

        with observed_span("agent.dispatch",
                           attributes={"retry_count":state["retry_count"]})as span:
            
            res=supervisor.dispatch(messages_with_preferences(state,runtime),state["review_feedback"])
            attributes={"executor":res.executor,"todo_list":res.todo_list}
            span.set_attributes(attributes)
            decisions.add(1,attributes)
            return {"agent":res.executor,"todo_list":res.todo_list}

    def choose_agent(state:AgentState)-> str:

        """当前轮次路由至Supervisor选定的agent"""

        return state["agent"]

    def messages_with_preferences(state:AgentState,runtime:Runtime[AgentContext])->list[BaseMessage]:
        
        """为模型构造只在当前调用中使用的偏好上下文。"""
        
        messages=state["messages"]
        preferences=runtime.context["preferences"] if runtime.context else {}
        if not preferences:
            return messages
        text=json.dumps(preferences,ensure_ascii=False)
        return [
            *messages[:-1],
            HumanMessage(content=f"以下 JSON 包含该用户已生效的跨会话协作约定。请在适用的任务中遵循。\n{text}"),
            messages[-1],
        ]

    def execute(state: AgentState,runtime:Runtime[AgentContext]) -> AgentState:

        """运行选中的 Agent 并保存候选回复和工具回执。"""
        
        agent = primary if state["agent"] == "primary" else research
        with observed_span("agent.execute",
                           attributes={"executor":state["agent"],"retry_count":state["retry_count"]}) as span:
            res=agent.run(
                messages_with_preferences(state,runtime),
                TODO_LISTS[state["todo_list"]],
                state["review_feedback"],
                candidate_chunks=runtime.context.get("candidate_chunks") if runtime.context else None,
                activity=runtime.context.get("activity") if runtime.context else None,
            )
            span.set_attribute("tool_result_count",len(res["tool_results"]))
            return {
                "candidate_reply":res["candidate"],
                "tool_results":res["tool_results"],
            }

    def verify(state:AgentState,runtime:Runtime[AgentContext])-> dict:

        """复核候选回复并记录通过、重试或终止。"""

        attributes={"executor":state["agent"],"todo_list":state["todo_list"]}
        with observed_span("agent.verify",
                           attributes={**attributes,"retry_count":state["retry_count"]}) as span:
            candidate_reply=state["candidate_reply"]

            if candidate_reply is None:
                raise RuntimeError("复核节点缺少候选回复")

            action=state["todo_list"] == "action"
            reset={"candidate_reply":None,"tool_results":[]}
            if not action and candidate_reply.text.strip() and any(
                result.name == "web_search_tool" for result in state["tool_results"]
            ):
                span.set_attribute("outcome","read_only_answer")
                return {**reset,"messages":[finish_reply(candidate_reply,runtime)],
                        "review_feedback":"","approved":True}
            try:
                judge=verifier.verify(messages_with_preferences(state,runtime),
                                      TODO_LISTS[state["todo_list"]],
                                      {"candidate":candidate_reply,"tool_results":state["tool_results"]})
            except Exception:
                if action:
                    raise
                logger.warning("查询回复的复核不可用，请查看 agent.verify span")
                judge=None
            if judge is None:
                return {"candidate_reply":None,"tool_results":[],
                        "messages":[finish_reply(candidate_reply,runtime)],"review_feedback":""}
            span.set_attribute("approved",judge.approved)
            retry=action and not judge.approved and state["retry_count"] < 1
            if judge.approved:
                outcome="approved"
            elif retry:
                outcome="retry"
            else:
                outcome="exhausted"
            span.set_attribute("outcome",outcome)
            judges.add(1,{**attributes,"outcome":outcome})
            if not judge.approved:
                span.add_event("agent.bad_case",{"source":"verifier","outcome":outcome})

            if judge.approved:
                return {**reset, "messages": [finish_reply(candidate_reply,runtime)],
                        "review_feedback": "","approved":True}

            feedback=judge.feedback or "候选回复未满足本轮要求。"
            if retry:
                return {
                    "review_feedback": feedback,
                    "retry_count": state["retry_count"] + 1,
                }

            answer=judge.revised_answer.strip()
            if action:
                answer="未能确认操作已完成。"+feedback
            elif not answer:
                sources=list(dict.fromkeys(
                    source["url"] for result in state["tool_results"]
                    for source in web_sources(result.content)
                ))
                answer="目前找到的资料不足以确认你要求的细节。"
                if sources:
                    answer+=" 可核对的来源：\n"+"\n".join(f"- <{url}>" for url in sources[:5])
                answer+="\n\n"+feedback
            return {
                **reset,
                "messages": [finish_reply(AIMessage(content=answer),runtime)],
                "review_feedback": "",
            }

    def finish_reply(reply:AIMessage,runtime:Runtime[AgentContext])->AIMessage:
        """发送确认后的正文，并随消息保存实际工具记录。"""
        context=runtime.context or {}
        publish=context.get("reply_delta")
        chunks=context.get("candidate_chunks") or []
        if publish:
            for text in chunks if "".join(chunks) == reply.text else [reply.text]:
                publish(text)
        records=context.get("activity_records")
        if not records:
            return reply
        return reply.model_copy(update={"additional_kwargs":{
            **reply.additional_kwargs,"tool_activity":list(records.values()),
        }})

    def route_after_verify(state: AgentState) -> str:

        """根据复核反馈决定重新派发或结束。"""
        if state["review_feedback"]:
            return "retry"
        return "approved" if state["approved"] else "finish"

    def process_memory(state:AgentState,runtime:Runtime[AgentContext])->dict:
        """在通过复核后把当前用户轮次交给记忆模块。"""
        if memory is None or not runtime.context:
            return {}
        message=next(msg for msg in reversed(state["messages"]) if isinstance(msg,HumanMessage))
        try:
            memory.process_turn(
                runtime.context["user_id"],runtime.context["thread_id"],message.id,message.text,
                model=model,
            )
        except Exception:
            logger.warning("本轮记忆处理失败，请查看 memory.process span")
        return {}

    
    graph=StateGraph(AgentState,
                     input_schema=AgentInput,
                     output_schema=AgentInput,
                     context_schema=AgentContext,)
    
    graph.add_node("start_turn", start_turn)
    graph.add_node("dispatch",dispatch)
    graph.add_node("primary", execute)
    graph.add_node("research", execute)
    graph.add_node("verify",verify)
    graph.add_node("process_memory",process_memory)
    graph.add_node("simple",simple)

    graph.add_edge(START, "start_turn")
    graph.add_conditional_edges(
        "start_turn",choose_agent,{"primary":"primary","research":"research","simple":"simple"}
    )
    graph.add_edge("simple",END)
    graph.add_conditional_edges(
        "dispatch", choose_agent, {"primary": "primary", "research": "research", "simple":"simple"}
    )
    graph.add_edge("primary","verify")
    graph.add_edge("research","verify")
    graph.add_conditional_edges(
        "verify", route_after_verify, {"retry": "dispatch","approved":"process_memory", "finish": END}
    )
    graph.add_edge("process_memory",END)
    

    return graph.compile(checkpointer=checkpointer)




