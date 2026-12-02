from collections.abc import Sequence
from datetime import datetime
from typing import Literal, TypedDict
from uuid import uuid4

from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command
from pydantic import BaseModel

from agent.core.tool_registry import ToolRegistry
from agent.model_telemetry import invoke_structured
from agent.observability import observe_tool_call
from service.todo.todos import TIMEZONE, TodoPreview, Todos, validate_todo
from tools.todo_tool import CREATE_TODO_TOOL_NAME, create_todo_tool


class TodoIntake(BaseModel):
    """按当前用户消息判断是否新增一条待办，并提取待确认的字段。"""

    intent: Literal["ordinary", "clarify", "create"]
    title: str | None = None
    date: str | None = None
    start: str | None = None
    end: str | None = None
    deadline: str | None = None
    question: str | None = None


class TodoConfirmation(BaseModel):
    request_id: str
    todo: TodoPreview
    approved: bool = False


class TodoDecision(BaseModel, extra="forbid"):
    request_id: str
    decision: Literal["approve", "reject"]


class TodoContext(TypedDict):
    user_id: str


class TodoState(MessagesState):
    intake_message: HumanMessage


TODO_ALREADY_HANDLED = "待办确认已处理。"


INTAKE_PROMPT = """你负责判断用户当前这轮是否明确要求新建一条个人计划待办。
只有明确要求新增，或用户正在补充刚才助手明确追问的新建请求，才使用 create。
当前用户要求记录前文的计划时，用会话上下文解析指代，复用用户已明确给出的事项和时间。
问用法、讨论、转述、引用、否定、查询或修改已有待办一律使用 ordinary。
批量请求、缺少具体标题或指定时间有歧义时使用 clarify 并用中文提出一个澄清问题。
只有标题也可新增。title 只包含待办事项。没有安排日就让 date 为空。
date 只接收 YYYY-MM-DD。start 与 end 是包含完整日期的 ISO 8601 日期时间。
deadline 可以是日期或完整日期时间。区分安排与截止，不为未指定的时间填值。
使用北京时间，根据当前日期换算相对日期。只使用用户明确给出的安排。"""


def read_todo_intent(model, messages: Sequence[BaseMessage]) -> TodoIntake:
    """判断当前消息是否要求新增，并从同一会话解析已有的计划字段。"""
    today = datetime.now(TIMEZONE).date().isoformat()
    prompt = SystemMessage(content=f"{INTAKE_PROMPT}\n今天的北京时间日期为 {today}。")
    return invoke_structured(
        model.with_structured_output(TodoIntake, method="function_calling", include_raw=True),
        [prompt, *messages],
        role="todo.intake",
        result_type=TodoIntake,
    )


def prepare_todo(intake: TodoIntake) -> TodoPreview:
    """应用待办服务的日期规则，使预览和最终保存值一致。"""
    fields = TodoPreview.model_validate(intake.model_dump(exclude={"intent", "question"})).model_dump()
    validate_todo(fields)
    return TodoPreview.model_validate(fields)


def todo_config(thread_key: str) -> dict:
    """用同一个检查点数据库存放独立的待办工具流程。"""
    return {"configurable": {"thread_id": f"todo:{thread_key}"}}


def build_todo_workflow(checkpointer, todos: Todos):
    """确认一条已准备好的调用，再执行工具，无需第二次模型调用。"""
    tool = create_todo_tool(todos)
    registry = ToolRegistry([tool])
    approval = HumanInTheLoopMiddleware(interrupt_on={
        tool.name: {"allowed_decisions": ["approve", "reject"]},
    })

    def route_review(state: MessagesState) -> str:
        return END if isinstance(state["messages"][-1], ToolMessage) else "create"

    graph = StateGraph(TodoState, context_schema=TodoContext)
    graph.add_node("review", approval.after_model)
    graph.add_node("create", ToolNode(
        registry.all_tools(), handle_tool_errors=False, wrap_tool_call=observe_tool_call,
    ))
    graph.add_edge(START, "review")
    graph.add_conditional_edges("review", route_review, [END, "create"])
    graph.add_edge("create", END)
    return graph.compile(checkpointer=checkpointer)


def start_todo_confirmation(
    workflow, thread_key: str, todo: TodoPreview, message: HumanMessage,
) -> TodoConfirmation:
    request_id = str(uuid4())
    call = {"name": CREATE_TODO_TOOL_NAME, "id": request_id, "args": todo.model_dump()}
    workflow.invoke(
        {
            "messages": [AIMessage(content="", tool_calls=[call])],
            "intake_message": message,
        },
        config=todo_config(thread_key),
        durability="sync",
    )
    return TodoConfirmation(request_id=request_id, todo=todo)


def pending_todo_confirmation(workflow, thread_key: str) -> TodoConfirmation | None:
    state = workflow.get_state(todo_config(thread_key))
    if not state.next:
        return None
    # An approved call can still be pending execution after a database failure or interruption.
    message = state.values["messages"][-1]
    call = message.tool_calls[0]
    return TodoConfirmation(
        request_id=call["id"],
        todo=TodoPreview.model_validate(call["args"]),
        approved=state.next == ("create",),
    )


def resume_todo_confirmation(workflow, thread_key: str, user_id: str, decision: TodoDecision) -> TodoPreview:
    config = todo_config(thread_key)
    state = workflow.get_state(config)
    messages = state.values.get("messages", [])
    if not messages:
        raise ValueError(TODO_ALREADY_HANDLED)
    last = messages[-1]
    call = (messages[-2] if isinstance(last, ToolMessage) else last).tool_calls[0]
    if call["id"] != decision.request_id:
        raise ValueError(TODO_ALREADY_HANDLED)

    if not state.next and isinstance(last, ToolMessage):
        # The tool finished, but its reply may still need to be saved to chat history.
        completed_decision = "approve" if last.status == "success" else "reject"
        if last.tool_call_id != decision.request_id or completed_decision != decision.decision:
            raise ValueError(TODO_ALREADY_HANDLED)
        return TodoPreview.model_validate(call["args"])

    if state.interrupts:
        inputs = Command(resume={"decisions": [{"type": decision.decision}]})
    else:
        # With synchronous checkpoints, a saved review is reused if the write must be retried.
        if state.next != ("create",) or decision.decision != "approve":
            raise ValueError(TODO_ALREADY_HANDLED)
        inputs = None
    result = workflow.invoke(inputs, config=config, context={"user_id": user_id}, durability="sync")
    receipt = result["messages"][-1]
    if not isinstance(receipt, ToolMessage) or receipt.tool_call_id != decision.request_id:
        raise RuntimeError("缺少待办操作回执")
    return TodoPreview.model_validate(call["args"])
