import os
from contextlib import contextmanager
from time import perf_counter

from langchain_core.messages import AIMessage
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace import Span, Status, StatusCode

from agent.rag_sync_span_processor import RagSyncSpanProcessor

"""观测量"""
#
tracer=trace.get_tracer("introduceai")
meter=metrics.get_meter("introduceai")#
turn_count=meter.create_counter("introduce.turns")
turn_duration=meter.create_histogram("introduceai.turn.duration", unit="s")#
decisions=meter.create_counter("introduceai.decisions")#
judges=meter.create_counter("introduceai.judges")
executions=meter.create_counter("introduceai.executions")
tokens=meter.create_counter("introduceai.llm_tokens",unit="{token}")#
llm_cost = meter.create_counter("introduceai.llm.cost.estimated", unit="{USD}")
llm_calls = meter.create_counter("introduceai.llm.calls")#
#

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
            processor=(
                RagSyncSpanProcessor
                if os.getenv("INTRODUCEAI_RAG_SYNC_ERRORS_ONLY","1") == "1"
                else BatchSpanProcessor
            )
            tracer_provider.add_span_processor(processor(span_exporter))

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
    with observed_span("agent.turn") as span:
        try:
            yield span
        except Exception:
            outcome="error"
            raise
        finally:
            attributes={"outcome":outcome}
            turn_count.add(1,attributes)
            turn_duration.record(perf_counter()-started,attributes)


def record_llm_usage(span: Span, role: str, message: AIMessage | None)->None:

    """把模型返回的 token 用量写入 span 和汇总指标。"""

    usage=message.usage_metadata if message is not None else None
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

