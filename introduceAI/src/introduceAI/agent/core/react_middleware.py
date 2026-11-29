from langchain.agents.middleware import wrap_model_call, wrap_tool_call
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from opentelemetry.trace import Status, StatusCode

from agent.model_telemetry import observe_model_call
from agent.observability import observed_span
from tools.web_search_tools import WEB_SEARCH_TOOL, web_sources


PROJECT_SEARCH_TOOL = "project_search"
SEARCH_TOOLS: tuple[str, str] = (WEB_SEARCH_TOOL, PROJECT_SEARCH_TOOL)
TOOL_CALL_LIMIT = 4


def enforce_tool_budget(prompt: str):
    """预算提示与 ToolCallLimitMiddleware 共用同一个限额常量，避免两处各自计数。"""
    @wrap_model_call
    def apply_budget(request, handler):
        if sum(isinstance(message, ToolMessage) for message in request.messages) >= TOOL_CALL_LIMIT:
            instructions = SystemMessage(
                content=prompt + "\n检索额度已用完。请直接用现有证据回答，说明缺少的细节。"
            )
            request = request.override(tools=[], tool_choice=None, system_message=instructions)
        return handler(request)

    return apply_budget


def trace_model_calls(role: str):
    def last_reply(response) -> AIMessage | None:
        return next((message for message in reversed(response.result) if isinstance(message, AIMessage)), None)

    @wrap_model_call
    def trace_model(request, handler):
        return observe_model_call(role, lambda: handler(request), last_reply)

    return trace_model


def tool_name(request) -> str:
    return request.tool.name if request.tool is not None else "unknown_tool"


@wrap_tool_call
def publish_tool_activity(request, handler):
    publish = (request.runtime.context or {}).get("activity")
    if not publish:
        return handler(request)

    name = tool_name(request)
    event = {"kind": "tool", "id": request.tool_call["id"], "name": name}
    if name in SEARCH_TOOLS:
        event["query"] = str(request.tool_call["args"].get("query", ""))[:600]
    publish({**event, "status": "running"})

    status = "error"
    sources = []
    try:
        result = handler(request)
        if not isinstance(result, ToolMessage) or result.status != "error":
            status = "done"
        if name == WEB_SEARCH_TOOL and isinstance(result, ToolMessage):
            sources = web_sources(result.content)
        return result
    finally:
        publish({**event, "status": status, "sources": sources})


@wrap_tool_call
def trace_tool_calls(request, handler):
    with observed_span("agent.tool", attributes={"tool.name": tool_name(request)}) as span:
        result = handler(request)
        if isinstance(result, ToolMessage):
            span.set_attribute("tool.status", result.status)
            if result.status == "error":
                span.set_status(Status(StatusCode.ERROR))
        return result


@wrap_tool_call
def recover_search_failure(request, handler):
    try:
        return handler(request)
    except OSError:
        name = tool_name(request)
        if name not in SEARCH_TOOLS:
            raise
        return ToolMessage(
            content="检索服务暂时不可用。",
            name=name,
            tool_call_id=request.tool_call["id"],
            status="error",
        )
