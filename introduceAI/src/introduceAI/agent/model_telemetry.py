from collections.abc import Callable, Iterator
from contextlib import contextmanager

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from agent.observability import observed_span, record_llm_usage


@contextmanager
def _model_span(role: str) -> Iterator[Callable[[AIMessage | None], None]]:
    with observed_span("llm.call", attributes={"role": role}) as span:
        def record(message: AIMessage | None) -> None:
            record_llm_usage(span, role, message)

        yield record


def observe_model_call[T](
    role: str, invoke: Callable[[], T], usage_message: Callable[[T], AIMessage | None] | None = None
) -> T:
    with _model_span(role) as record:
        result = invoke()
        message = usage_message(result) if usage_message else result
        record(message if isinstance(message, AIMessage) else None)
        return result


def invoke_structured[T: BaseModel](
    model: Runnable, messages: list[BaseMessage], *, role: str, result_type: type[T]
) -> T:
    with _model_span(role) as record:
        result = model.invoke(messages)
        record(result["raw"])
        if result["parsing_error"] is not None:
            raise result["parsing_error"]
        return result_type.model_validate(result["parsed"])
