from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Literal

from agent.core.react import LoopResult
from agent.core.supervisor import Dispatch
from agent.observability import decisions, executions, judges, observed_span


type ReviewOutcome = Literal["skip_after_web_search", "unavailable", "approved", "retry", "exhausted"]


def observe_dispatch(run: Callable[[], Dispatch], retry_count: int) -> Dispatch:
    with observed_span("agent.dispatch", attributes={"retry_count": retry_count}) as span:
        result = run()
        attributes = {"executor": result.executor, "todo_list": result.todo_list}
        span.set_attributes(attributes)
        decisions.add(1, attributes)
        return result


def observe_execution(run: Callable[[], LoopResult], executor: str, retry_count: int) -> LoopResult:
    attributes = {"executor": executor, "retry_count": retry_count}
    with observed_span("agent.execute", attributes=attributes) as span:
        result = run()
        span.set_attribute("tool_result_count", len(result["tool_results"]))
        executions.add(1, attributes)
        return result


@contextmanager
def observe_verification(
    executor: str, todo_list: str, retry_count: int
) -> Iterator[Callable[[ReviewOutcome], None]]:
    attributes = {"executor": executor, "todo_list": todo_list}
    with observed_span("agent.verify", attributes={**attributes, "retry_count": retry_count}) as span:
        def record(outcome: ReviewOutcome) -> None:
            if outcome == "unavailable":
                return
            if outcome == "skip_after_web_search":
                # The direct-reply label keeps dashboard queries stable while the
                # state name explains why verification was skipped.
                span.set_attribute("outcome", "read_only_answer")
                return

            span.set_attribute("outcome", outcome)
            approved = outcome == "approved"
            span.set_attribute("approved", approved)
            judges.add(1, {**attributes, "outcome": outcome})
            if not approved:
                span.add_event("agent.bad_case", {"source": "verifier", "outcome": outcome})

        yield record
