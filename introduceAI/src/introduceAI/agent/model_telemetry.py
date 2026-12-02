from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from agent.observability import observed_span, record_llm_usage, record_trace_value


@contextmanager
def _model_span(
    role: str, messages: Sequence[BaseMessage],
) -> Iterator[Callable[[AIMessage | None], None]]:
    with observed_span("llm.call", attributes={"role": role, "openinference.span.kind": "LLM"}) as span:
        record_trace_value(
            span, "input", {"messages": [{"role": msg.type, "text": msg.text} for msg in messages]},
        )

        def record(message: AIMessage | None) -> None:
            record_llm_usage(span, role, message)
            if message is not None:
                record_trace_value(
                    span, "output", {"text": message.text, "tool_calls": message.tool_calls},
                )

        yield record


def observe_model_call[T](
    role: str, messages: Sequence[BaseMessage], invoke: Callable[[], T],
    usage_message: Callable[[T], AIMessage | None] | None = None,
) -> T:
    with _model_span(role, messages) as record:
        result = invoke()
        message = usage_message(result) if usage_message else result
        record(message if isinstance(message, AIMessage) else None)
        return result


def invoke_structured[T: BaseModel](
    model: Runnable, messages: list[BaseMessage], *, role: str, result_type: type[T]
) -> T:
    with _model_span(role, messages) as record:
        result = model.invoke(messages)
        record(result["raw"])
        if result["parsing_error"] is not None:
            raise result["parsing_error"]
        return result_type.model_validate(result["parsed"])
