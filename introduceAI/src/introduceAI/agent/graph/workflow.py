import logging


from collections.abc import Callable, Iterable, Sequence

from typing import Annotated, NamedTuple, NotRequired, TypedDict


from langchain_core.messages import HumanMessage, SystemMessage, message_chunk_to_message
from langgraph.runtime import Runtime
from langchain_core.messages import AIMessage, BaseMessage, RemoveMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Overwrite, Send

from agent.core.llm import create_model
import operator

from agent.core.parallel import Parallel, SubagentResult, SubagentInput, SUBAGENT_WORKERS
from agent.core.react import LoopResult, React
from agent.core.supervisor import Dispatch, TODO_LISTS, Supervisor
from agent.core.tool_registry import ToolRegistry
from agent.core.verifier import Verifier
from agent.graph.todo_confirmation import (
    TodoConfirmation,
    pending_todo_confirmation,
    prepare_todo,
    read_todo_intent,
    start_todo_confirmation,
)
from agent.graph.workflow_telemetry import (
    ReviewOutcome,
    observe_dispatch,
    observe_execution,
    observe_verification,
)
from agent.model_telemetry import observe_model_call
from agent.prompt.prompt import FINANCE_CHECKLIST, PRIMARY_PROMPT, RESEARCH_PROMPT
from agent.memory.memory import Memory
from tools.notepad_tool import create_notepad
from tools.web_search_tools import WEB_SEARCH_TOOL, web_sources

logger=logging.getLogger(__name__)

class AgentContext(TypedDict):
    """本轮身份、模型上下文及流式传输回调。"""

    user_id:str
    thread_id:str
    model_messages:NotRequired[list[BaseMessage]]
    pending_todo:NotRequired[TodoConfirmation|None]
    allow_notepad_write:NotRequired[bool]
    stream_chunks:NotRequired[list[str]]
    activity:NotRequired[Callable[[dict],None]]
    activity_records:NotRequired[dict[str,dict]]
    reply_delta:NotRequired[Callable[[str],None]]


class AgentInput(TypedDict):

    """追加信息"""

    messages:Annotated[list[BaseMessage],add_messages]


class AgentOutput(AgentInput):
    todo_confirmation: NotRequired[dict | None]
    todo_confirmation_blocked: NotRequired[bool]


class AgentState(AgentOutput,total=False):

    """state"""

    agent:str
    todo_list:str
    reply:AIMessage | None
    tool_results:list[ToolMessage]
    retry_count: int
    review_feedback: str
    subagent_results:Annotated[list[SubagentResult],operator.add]
    parallel_tasks:list


class Verification(NamedTuple):
    outcome: ReviewOutcome
    update: AgentState
    reply: AIMessage | None = None


def build_workflow(tools:Iterable[BaseTool],
                   research_tool_names:Sequence[str],
                   checkpointer:BaseCheckpointSaver,
                   *,memory:Memory|None=None,model=None,todo_workflow=None)->CompiledStateGraph:

    """组装直接回复、派发、执行和复核节点，并绑定会话存储。"""

    if model is None:
        model=create_model()
    registry = ToolRegistry(tools)

    supervisor=Supervisor(model)
    verifier=Verifier(model)
    primary_tools = list(registry.all_tools())
    if memory is not None:
        primary_tools.append(create_notepad(memory))
    primary = React(model, primary_tools, PRIMARY_PROMPT, role="primary")
    research = React(model, registry.select(research_tool_names), RESEARCH_PROMPT, role="research")
    parallel = Parallel(model, registry)

    def start_turn(state:AgentState,runtime:Runtime[AgentContext],config:RunnableConfig)->AgentState:
        """清空上轮状态，并一次选定直接回复或执行路径。"""
        context = runtime.context
        if context:
            pending = None
            if todo_workflow is not None:
                pending = pending_todo_confirmation(todo_workflow, config["configurable"]["thread_id"])
            context["pending_todo"] = pending
            if memory is not None:
                process_memory(state, runtime)
                working = {"pending_todo": pending.todo.model_dump(mode="json")} if pending else {}
                context["model_messages"] = memory.messages_with_memory(
                    context["user_id"], context["thread_id"], state["messages"], working,
                )
        reset={"retry_count":0,"review_feedback":"","todo_confirmation":None,"todo_confirmation_blocked":False,
               "reply":None,"tool_results":[],"subagent_results":Overwrite([]),"parallel_tasks":[]}
        return {**reset,**dispatch({**state,**reset},runtime)}

    def simple(state:AgentState,runtime:Runtime[AgentContext])->AgentState:
        """直接回复，将正文增量交给现有聊天流并保存会话消息。"""
        if (reply := state.get("reply")) is not None:
            return {"messages": [finish_reply(reply, runtime)]}

        prompt=SystemMessage(content="你是个人网站助手。根据会话直接回答当前问题，并遵循适用的用户协作约定。")
        messages=[prompt,*messages_with_memory(state,runtime)]
        chunks=runtime.context.get("stream_chunks") if runtime.context else None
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


    def dispatch(state: AgentState,runtime:Runtime[AgentContext],*,allow_todo:bool=True) -> AgentState:

        """根据当前请求和复核反馈选择执行者与任务清单。"""

        retries = state["retry_count"]
        allow_todo = allow_todo and todo_workflow is not None and not retries
        current = state["messages"][-1] if state["messages"] else None
        parts = current.text.split(maxsplit=1) if isinstance(current, HumanMessage) else []
        finance_command = bool(parts) and parts[0] == "/finance"
        finance_help = finance_command and len(parts) == 1

        def select_executor() -> Dispatch:
            if finance_help:
                return Dispatch(executor="simple", todo_list="general")
            if finance_command:
                return Dispatch(executor="finance", todo_list="research")
            return supervisor.dispatch(
                messages_with_memory(state, runtime), state["review_feedback"], allow_todo=allow_todo,
            )

        result = observe_dispatch(select_executor, retries)
        if retries and result.executor not in ("research", "parallel"):
            return {"agent": state["agent"], "todo_list": state["todo_list"]}
        executor = "primary" if result.executor == "todo" and not allow_todo else result.executor
        if runtime.context:
            runtime.context["allow_notepad_write"] = (
                result.executor == "primary" and result.todo_list == "action" and result.allow_notepad_write
            )
        todo_list = "finance" if executor == "finance" else result.todo_list
        update: AgentState = {"agent": executor, "todo_list": todo_list}
        if finance_help:
            update["reply"] = AIMessage(content="请在 `/finance` 后输入问题，例如 `/finance 查询腾讯港股代码`。")
        return update

    def choose_agent(state:AgentState)-> str:

        """当前轮次路由至Supervisor选定的agent"""

        return state["agent"]

    def messages_with_memory(state:AgentState,runtime:Runtime[AgentContext])->list[BaseMessage]:
        """复用本轮在主图组装的模型上下文，原始消息留在检查点。"""
        return (runtime.context or {}).get("model_messages", state["messages"])

    def todo(state:AgentState,runtime:Runtime[AgentContext],config:RunnableConfig)->AgentState:
        intake = read_todo_intent(model, messages_with_memory(state, runtime))
        if intake.intent == "ordinary":
            return dispatch(state, runtime, allow_todo=False)

        question = intake.question or "请告诉我这条待办的标题，并确认你要安排的日期或时间。"
        if intake.intent == "create":
            try:
                preview = prepare_todo(intake)
            except (ValueError, OverflowError):
                if not intake.title or not intake.title.strip():
                    question = "你想记录什么待办？"
            else:
                current = state["messages"][-1]
                if not isinstance(current, HumanMessage) or not current.id:
                    raise RuntimeError("待办请求缺少当前用户消息")
                if (runtime.context or {}).get("pending_todo") is not None:
                    return {"todo_confirmation_blocked": True, "messages": [RemoveMessage(id=current.id)]}
                thread_key = config["configurable"]["thread_id"]
                pending = start_todo_confirmation(todo_workflow, thread_key, preview, current)
                return {"todo_confirmation": pending.model_dump(mode="json")}

        reply = AIMessage(content=question)
        return {"messages": [finish_reply(reply, runtime)]}

    def route_after_todo(state:AgentState)->str:
        return "process_memory" if state["agent"] == "todo" else state["agent"]

    def run_executor(state: AgentState, runtime: Runtime[AgentContext]) -> LoopResult:
        agent = primary if state["agent"] == "primary" else research
        context = runtime.context or {}
        return agent.run(
            messages_with_memory(state, runtime),
            TODO_LISTS[state["todo_list"]],
            state["review_feedback"],
            stream_chunks=context.get("stream_chunks"),
            activity=context.get("activity"),
            user_id=context.get("user_id"),
            allow_notepad_write=context.get("allow_notepad_write", False),
        )

    def execute(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        result = observe_execution(
            lambda: run_executor(state, runtime), state["agent"], state["retry_count"],
        )
        if state["agent"] == "primary":
            return {"messages": [finish_reply(result["reply"], runtime)]}
        return {"reply": result["reply"], "tool_results": result["tool_results"]}

    def review_reply(state: AgentState, runtime: Runtime[AgentContext]) -> Verification:
        reply = state["reply"]
        if reply is None:
            raise RuntimeError("复核节点缺少执行回复")

        action = state["todo_list"] == "action"
        finance = state["todo_list"] == "finance"
        results = state["tool_results"]
        cleared: AgentState = {"reply": None, "tool_results": [], "review_feedback": "", "parallel_tasks": []}
        if finance:
            results = [
                result for result in results
                if result.name == WEB_SEARCH_TOOL and result.status == "success" and web_sources(result.content)
            ]
            if not results:
                reply = AIMessage(content="暂时缺少可核实的公开资料。可提供公司全称、上市市场或官方公告链接，以便继续查询。")
                return Verification("exhausted", cleared, reply)
        elif not action and reply.text.strip():
            searches = [result for result in results if result.name == WEB_SEARCH_TOOL]
            if searches and all(result.status == "success" for result in searches):
                return Verification("skip_after_web_search", cleared, reply)

        try:
            judge = verifier.verify(
                messages_with_memory(state, runtime),
                FINANCE_CHECKLIST if finance else TODO_LISTS[state["todo_list"]],
                {"reply": reply, "tool_results": results},
            )
        except Exception:
            if action:
                raise
            logger.warning("查询回复的复核不可用，请查看 agent.verify span")
            if finance:
                reply = AIMessage(content="已找到公开资料，但本次未能完成核对。请稍后重试。")
            return Verification("unavailable", cleared, reply)

        if judge.approved:
            return Verification("approved", cleared, reply)

        feedback = judge.feedback or "执行回复未满足本轮要求。"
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

    def parallel_checklist(state: AgentState) -> str:
        if state["todo_list"] == "finance":
            return "\n".join(FINANCE_CHECKLIST)
        return state["todo_list"]

    def parallel_fanout(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        """调用拆分器获取子任务列表，存入 state 供条件边路由。"""
        tasks = parallel.plan_tasks(
            messages_with_memory(state, runtime),
            parallel_checklist(state),
            state["review_feedback"],
        )
        return {"parallel_tasks": [task.model_dump() for task in tasks], "subagent_results": Overwrite([])}

    def route_parallel_tasks(state: AgentState) -> list[Send] | str:
        """将拆分结果转为 Send 指令，派给子Agent节点。"""
        tasks = state.get("parallel_tasks") or []
        if not tasks:
            return "parallel_join"
        return [
            Send(
                f"subagent_{task['worker']}",
                SubagentInput(
                    worker=task["worker"],
                    task=task["task"],
                    todo_list=state["todo_list"],
                    messages=state["messages"],
                ),
            )
            for task in tasks
        ]

    def make_subagent_node(worker: str):
        """为指定 worker 生成子Agent节点函数。"""
        def subagent_node(payload: SubagentInput, runtime:Runtime[AgentContext]) -> dict:
            react = parallel._workers[worker]
            tasks = [payload["task"]]
            if payload["todo_list"] == "finance":
                tasks.extend(FINANCE_CHECKLIST)
            try:
                result = react.run(
                    (runtime.context or {}).get("model_messages", payload["messages"]),
                    tasks,
                    stream_chunks=None,
                    activity=None,
                )
                sub_result = SubagentResult(
                    worker=worker,
                    task=payload["task"],
                    summary=result["reply"].text[:200],
                    status="success",
                    reply=result["reply"],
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
                    reply=None,
                    tool_results=[],
                )
                return {"subagent_results": [sub_result]}
        return subagent_node

    def parallel_join(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        """合并各子Agent结果，产出最终执行回复。"""
        results = state["subagent_results"]
        join_result = parallel.join(
            results,
            messages_with_memory(state, runtime),
            parallel_checklist(state),
        )
        return {
            "reply": join_result["reply"],
            "tool_results": join_result["tool_results"],
        }


    def verify(state: AgentState, runtime: Runtime[AgentContext]) -> AgentState:
        with observe_verification(state["agent"], state["todo_list"], state["retry_count"]) as record:
            outcome, update, reply = review_reply(state, runtime)
            record(outcome)
            if reply is not None:
                update["messages"] = [finish_reply(reply, runtime)]
            return update

    def finish_reply(reply:AIMessage,runtime:Runtime[AgentContext])->AIMessage:
        """发送确认后的正文，并随消息保存实际工具记录。"""
        context=runtime.context or {}
        publish=context.get("reply_delta")
        chunks=context.get("stream_chunks") or []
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
        return "finish"

    def process_memory(state:AgentState,runtime:Runtime[AgentContext])->dict:
        """按需压缩较早的会话消息。"""
        if memory is None or not runtime.context:
            return {}
        try:
            memory.update_thread_summary(
                runtime.context["user_id"],runtime.context["thread_id"],state["messages"],
                model=model,
            )
        except Exception:
            logger.warning("本轮会话摘要更新失败，请查看 memory.summary 的模型调用")
        return {}

    
    graph=StateGraph(AgentState,
                     input_schema=AgentInput,
                     output_schema=AgentOutput,
                     context_schema=AgentContext,)
    
    graph.add_node("start_turn", start_turn)
    graph.add_node("dispatch",dispatch)
    graph.add_node("primary", execute)
    graph.add_node("research", execute)
    graph.add_node("todo", todo)
    graph.add_node("verify",verify)
    graph.add_node("process_memory",process_memory)
    graph.add_node("simple",simple)
    graph.add_node("parallel_fanout", parallel_fanout)
    for worker_name in SUBAGENT_WORKERS:
        graph.add_node(f"subagent_{worker_name}", make_subagent_node(worker_name))
    graph.add_node("parallel_join", parallel_join)

    graph.add_edge(START, "start_turn")
    routes = {"primary":"primary", "research":"research", "simple":"simple",
              "parallel":"parallel_fanout", "finance":"parallel_fanout", "todo":"todo"}
    graph.add_conditional_edges("start_turn", choose_agent, routes)
    graph.add_conditional_edges("dispatch", choose_agent, routes)
    graph.add_conditional_edges("todo", route_after_todo, {**routes, "process_memory":"process_memory"})
    graph.add_edge("simple","process_memory")
    graph.add_conditional_edges(
        "parallel_fanout", route_parallel_tasks,
        ["parallel_join", *(f"subagent_{worker}" for worker in SUBAGENT_WORKERS)],
    )
    for worker in SUBAGENT_WORKERS:
        graph.add_edge(f"subagent_{worker}", "parallel_join")
    graph.add_edge("parallel_join","verify")
    graph.add_edge("primary","process_memory")
    graph.add_edge("research","verify")
    graph.add_conditional_edges(
        "verify", route_after_verify, {"retry": "dispatch", "finish": "process_memory"}
    )
    graph.add_edge("process_memory",END)
    

    return graph.compile(checkpointer=checkpointer)














