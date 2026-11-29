import json
import logging


from collections.abc import Callable, Iterable, Sequence

from typing import Annotated, NamedTuple, NotRequired, TypedDict


from langchain_core.messages import HumanMessage, SystemMessage, message_chunk_to_message
from langgraph.runtime import Runtime
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send

from agent.core.llm import create_model
import operator

from agent.core.parallel import Parallel, ParallelJoinResult, SubagentResult, SubagentInput, SUBAGENT_WORKERS
from agent.core.react import LoopResult, React
from agent.core.supervisor import TODO_LISTS, Supervisor
from agent.core.tool_registry import ToolRegistry
from agent.core.verifier import Verifier
from agent.graph.workflow_telemetry import (
    ReviewOutcome,
    observe_dispatch,
    observe_execution,
    observe_verification,
)
from agent.model_telemetry import observe_model_call
from agent.prompt.prompt import PRIMARY_PROMPT, RESEARCH_PROMPT
from agent.memory.memory import Memory
from tools.web_search_tools import web_sources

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
    subagent_results:Annotated[list[SubagentResult],operator.add]
    parallel_tasks:list


class Verification(NamedTuple):
    outcome: ReviewOutcome
    update: AgentState
    reply: AIMessage | None = None


class Verification(NamedTuple):
    outcome: ReviewOutcome
    update: AgentState
    reply: AIMessage | None = None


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
    parallel = Parallel(model, registry)

    def start_turn(state:AgentState,runtime:Runtime[AgentContext])->AgentState:
        """清空上轮状态，并一次选定直接回复或执行路径。"""
        reset={"retry_count":0,"review_feedback":"","approved":False,
               "candidate_reply":None,"tool_results":[],"subagent_results":[],"parallel_tasks":[]}
        return {**reset,**dispatch({**state,**reset},runtime)}

    def simple(state:AgentState,runtime:Runtime[AgentContext])->AgentState:
        """直接回复，将正文增量交给现有聊天流并保存会话消息。"""
        prompt=SystemMessage(content="你是个人网站助手。根据会话直接回答当前问题，并遵循适用的用户协作约定。")
        messages=[prompt,*messages_with_preferences(state,runtime)]
        chunks=runtime.context.get("candidate_chunks") if runtime.context else None
        publish=runtime.context.get("reply_delta") if runtime.context else None
        def reply_to_user() -> AIMessage:
            if chunks is None:
                return model.invoke(messages)

            reply_chunk = None
            for chunk in model.stream(messages):
                if chunk.text:
                    chunks.append(chunk.text)
                    if publish:
                        publish(chunk.text)
                reply_chunk = chunk if reply_chunk is None else reply_chunk + chunk
            if reply_chunk is None:
                raise RuntimeError("模型未返回回复")
            return message_chunk_to_message(reply_chunk)

        return {"messages": [observe_model_call("simple", reply_to_user)]}


    def dispatch(state: AgentState,runtime:Runtime[AgentContext]) -> AgentState:

        """根据当前请求和复核反馈选择执行者与任务清单。"""

        result = observe_dispatch(
            lambda: supervisor.dispatch(messages_with_preferences(state, runtime), state["review_feedback"]),
            state["retry_count"],
        )
        return {"agent": result.executor, "todo_list": result.todo_list}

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

    def run_executor(state: AgentState, runtime: Runtime[AgentContext]) -> LoopResult:
        agent = primary if state["agent"] == "primary" else research
        context = runtime.context or {}
        return agent.run(
            messages_with_preferences(state, runtime),
            TODO_LISTS[state["todo_list"]],
            state["review_feedback"],
            candidate_chunks=context.get("candidate_chunks"),
            activity=context.get("activity"),
        )

    def execute(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        result = observe_execution(
            lambda: run_executor(state, runtime), state["agent"], state["retry_count"],
        )
        return {"candidate_reply": result["candidate"], "tool_results": result["tool_results"]}

    def review_candidate(state: AgentState, runtime: Runtime[AgentContext]) -> Verification:
        candidate = state["candidate_reply"]
        if candidate is None:
            raise RuntimeError("复核节点缺少候选回复")

        action = state["todo_list"] == "action"
        results = state["tool_results"]
        cleared: AgentState = {"candidate_reply": None, "tool_results": [], "review_feedback": "", "subagent_results": [], "parallel_tasks": []}
        if not action and candidate.text.strip():
            searches = [result for result in results if result.name == "web_search_tool"]
            if searches and all(result.status == "success" for result in searches):
                return Verification("read_only_answer", {**cleared, "approved": True}, candidate)

        try:
            judge = verifier.verify(
                messages_with_preferences(state, runtime),
                TODO_LISTS[state["todo_list"]],
                {"candidate": candidate, "tool_results": results},
            )
        except Exception:
            if action:
                raise
            logger.warning("查询回复的复核不可用，请查看 agent.verify span")
            return Verification("unavailable", cleared, candidate)

        if judge.approved:
            return Verification("approved", {**cleared, "approved": True}, candidate)

        feedback = judge.feedback or "候选回复未满足本轮要求。"
        if action and state["retry_count"] < 1:
            return Verification("retry", {
                "review_feedback": feedback,
                "retry_count": state["retry_count"] + 1,
            })

        answer = judge.revised_answer.strip()
        if action:
            answer = "未能确认操作已完成。" + feedback
        elif not answer:
            sources = list(dict.fromkeys(
                source["url"] for result in results for source in web_sources(result.content)
            ))
            answer = "目前找到的资料不足以确认你要求的细节。"
            if sources:
                answer += " 可核对的来源：\n" + "\n".join(f"- <{url}>" for url in sources[:5])
            answer += "\n\n" + feedback
        return Verification("exhausted", cleared, AIMessage(content=answer))

    def parallel_fanout(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        """调用拆分器获取子任务列表，存入 state 供条件边路由。"""
        tasks = parallel.plan_tasks(
            messages_with_preferences(state, runtime),
            state["todo_list"],
            state["review_feedback"],
        )
        return {"parallel_tasks": tasks}

    def route_parallel_tasks(state: AgentState) -> list[Send]:
        """将拆分结果转为 Send 指令，派给子Agent节点。"""
        tasks = state.get("parallel_tasks") or []
        return [
            Send(
                f"subagent_{task.worker}",
                SubagentInput(
                    worker=task.worker,
                    task=task.task,
                    todo_list=state["todo_list"],
                    messages=state["messages"],
                ),
            )
            for task in tasks
        ]

    def make_subagent_node(worker: str):
        """为指定 worker 生成子Agent节点函数。"""
        def subagent_node(payload: SubagentInput) -> dict:
            react = parallel._workers[worker]
            try:
                result = react.run(
                    payload["messages"],
                    [payload["task"]],
                    candidate_chunks=None,
                    activity=None,
                )
                sub_result = SubagentResult(
                    worker=worker,
                    task=payload["task"],
                    summary=result["candidate"].text[:200],
                    status="success",
                    candidate=result["candidate"],
                    tool_results=result["tool_results"],
                )
                return {"subagent_results": [sub_result]}
            except Exception:
                logger.warning("子Agent %s 执行失败", worker, exc_info=True)
                sub_result = SubagentResult(
                    worker=worker,
                    task=payload["task"],
                    summary="",
                    status="failed",
                    candidate=None,
                    tool_results=[],
                )
                return {"subagent_results": [sub_result]}
        return subagent_node

    def parallel_join(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        """合并各子Agent结果，产出最终候选回复。"""
        results = state["subagent_results"]
        join_result = parallel.join(
            results,
            messages_with_preferences(state, runtime),
            state["todo_list"],
        )
        return {
            "candidate_reply": join_result["candidate"],
            "tool_results": join_result["tool_results"],
            "subagent_results": join_result["subagent_results"],
        }


    def verify(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        with observe_verification(state["agent"], state["todo_list"], state["retry_count"]) as record:
            outcome, update, reply = review_candidate(state, runtime)
            record(outcome)
            if reply is not None:
                update["messages"] = [finish_reply(reply, runtime)]
            return update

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
    graph.add_node("parallel_fanout", parallel_fanout)
    for worker_name in SUBAGENT_WORKERS:
        graph.add_node(f"subagent_{worker_name}", make_subagent_node(worker_name))
    graph.add_node("parallel_join", parallel_join)

    graph.add_edge(START, "start_turn")
    graph.add_conditional_edges(
        "start_turn",choose_agent,{"primary":"primary","research":"research","simple":"simple","parallel":"parallel_fanout"}
    )
    graph.add_edge("simple",END)
    graph.add_conditional_edges(
        "dispatch", choose_agent, {"primary": "primary", "research": "research", "simple":"simple", "parallel": "parallel_fanout"}
    )
    graph.add_conditional_edges("parallel_fanout", route_parallel_tasks)
    graph.add_edge("parallel_join","verify")
    graph.add_edge("primary","verify")
    graph.add_edge("research","verify")
    graph.add_conditional_edges(
        "verify", route_after_verify, {"retry": "dispatch","approved":"process_memory", "finish": END}
    )
    graph.add_edge("process_memory",END)
    

    return graph.compile(checkpointer=checkpointer)














