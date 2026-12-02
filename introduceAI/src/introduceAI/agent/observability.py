import json
import os
from collections.abc import Callable
from contextlib import contextmanager
from time import perf_counter

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter
from opentelemetry.trace import Span, Status, StatusCode

from agent.rag_sync_span_processor import RagSyncSpanProcessor

_TRACE_TEXT_LIMIT = 12_000

# 创建对话、模型、工具等操作的追踪 span。
tracer=trace.get_tracer("introduceai")
# 注册助手的聚合指标。
meter=metrics.get_meter("introduceai")

# 每轮对话结束时计一次，按正常完成、等待待办确认或错误分组。
turn_count=meter.create_counter("introduce.turns")
# 每轮对话从进入追踪到结束的耗时分布，单位为秒，按结束状态分组。
turn_duration=meter.create_histogram("introduceai.turn.duration", unit="s")
# Supervisor 成功返回的分流决策次数，按执行者和 todo_list 分组。
decisions=meter.create_counter("introduceai.decisions")
# 记录通过、重试或耗尽重试的复核次数，按执行者、todo_list 和结果分组。
judges=meter.create_counter("introduceai.judges")
# execute 节点内执行者成功返回的次数，按执行者和重试次数分组。
executions=meter.create_counter("introduceai.executions")
# 累加模型实际报告的 token 数，按调用角色和输入、输出方向分组。
tokens=meter.create_counter("introduceai.llm_tokens",unit="{token}")
# 预留的模型费用累计指标，单位为美元，当前没有写入点。
llm_cost = meter.create_counter("introduceai.llm.cost.estimated", unit="{USD}")
# 统计进入用量记录的模型调用，按调用角色和用量是否上报分组。
llm_calls = meter.create_counter("introduceai.llm.calls")

def configure_telemetry(*, span_exporter: SpanExporter | None = None)->tuple[TracerProvider,MeterProvider]:

    """在进程启动时配置追踪和指标导出，允许本地验收传入 span 导出器。"""

    resource=Resource.create({"service.name":"introduceai"})
    tracer_provider=TracerProvider(resource=resource)
    metric_readers=[]
    if span_exporter is not None:
        tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    else:
        langsmith_endpoint=os.getenv("LANGSMITH_ENDPOINT","").strip().rstrip("/")
        if langsmith_endpoint:
            key=os.getenv("LANGSMITH_API_KEY","").strip()
            if key:
                headers={"x-api-key":key}
                project=os.getenv("LANGSMITH_PROJECT","").strip()
                if project:
                    headers["Langsmith-Project"]=project
                span_exporter=OTLPSpanExporter(
                    endpoint=f"{langsmith_endpoint}/otel/v1/traces",
                    headers=headers,
                )
        else:
            span_exporter=OTLPSpanExporter()
            metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())]

        if span_exporter is not None:
            tracer_provider.add_span_processor(RagSyncSpanProcessor(span_exporter))

    meter_provider=MeterProvider(resource=resource,metric_readers=metric_readers)
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(meter_provider)
    return tracer_provider,meter_provider


@contextmanager
def observed_span(name: str, *, attributes: dict | None = None):

    """创建当前 span，并在异常时记录错误类型。"""
    
    with tracer.start_as_current_span(
        name,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except Exception as error:
            span.set_attribute("error.type", type(error).__name__)
            span.set_status(Status(StatusCode.ERROR))
            raise


@contextmanager
def observed_turn():

    """追踪一轮请求并记录请求次数与耗时。"""

    started=perf_counter()
    outcome="completed"
    with observed_span("agent.turn", attributes={"openinference.span.kind": "AGENT"}) as span:
        trace_id = f"{span.get_span_context().trace_id:032x}"
        span.set_attribute("metadata", json.dumps({"otel_trace_id": trace_id}))

        def finish(answer: str, *, pending: bool) -> None:
            nonlocal outcome
            outcome = "pending_confirmation" if pending else "completed"
            record_trace_value(span, "output", {"answer": answer, "outcome": outcome})

        try:
            yield span, trace_id, finish
            span.set_status(Status(StatusCode.OK))
        except Exception:
            outcome="error"
            record_trace_value(span, "output", {"outcome": outcome})
            raise
        finally:
            span.set_attribute("outcome",outcome)
            attributes={"outcome":outcome}
            turn_count.add(1,attributes)
            turn_duration.record(perf_counter()-started,attributes)


def record_trace_value(span: Span, field: str, value) -> None:
    """记录输入输出正文，超长内容保留预览。"""
    if not span.is_recording():
        return
    encoded = json.dumps(value, ensure_ascii=False, default=lambda item: type(item).__name__)
    if len(encoded) > _TRACE_TEXT_LIMIT:
        encoded = json.dumps(
            {"preview": encoded[:_TRACE_TEXT_LIMIT], "truncated": True},
            ensure_ascii=False,
        )
    span.set_attribute(f"{field}.value", encoded)
    span.set_attribute(f"{field}.mime_type", "application/json")


def observe_tool_call(
    request: ToolCallRequest, handler: Callable[[ToolCallRequest], ToolMessage | Command],
) -> ToolMessage | Command:
    """Capture the tool call shared by ReAct and the confirmation workflow."""
    call = request.tool_call
    args = call["args"]
    with observed_span("agent.tool", attributes={
        "openinference.span.kind": "TOOL",
        "tool.name": call["name"],
        "tool.call_id": call["id"],
    }) as span:
        record_trace_value(span, "input", args)
        result = handler(request)
        if isinstance(result, ToolMessage):
            span.set_attribute("tool.status", result.status)
            record_trace_value(
                span, "output", {"text": result.text, "status": result.status},
            )
            if result.status == "error":
                span.set_status(Status(StatusCode.ERROR))
        return result


def record_llm_usage(span: Span, role: str, message: AIMessage | None)->None:

    """把模型返回的 token 用量写入 span 和汇总指标。"""

    usage=message.usage_metadata if message is not None else None
    if message is not None:
        metadata = message.response_metadata
        model_name = metadata.get("model_name") or metadata.get("model")
        if model_name:
            span.set_attribute("llm.model_name", str(model_name))
    if usage is None:
        span.set_attribute("usage_status","missing")
        llm_calls.add(1,{"role":role,"usage_status":"missing"})
        return

    span.set_attributes({
        "usage_status":"reported",
        "gen_ai.usage.input_tokens":usage["input_tokens"],
        "gen_ai.usage.output_tokens":usage["output_tokens"],
    })
    
    tokens.add(usage["input_tokens"],{"role":role,"direction":"input"})
    tokens.add(usage["output_tokens"],{"role":role,"direction":"output"})
    llm_calls.add(1,{"role":role,"usage_status":"reported"})

