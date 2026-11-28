from threading import Lock

from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import StatusCode


class RagSyncSpanProcessor(BatchSpanProcessor):
    """同步结束后只将失败的后台同步 trace 交给导出队列。"""

    def __init__(self,exporter:SpanExporter)->None:
        """初始化批量导出队列和正在执行的同步 trace。"""
        super().__init__(exporter)
        self._sync_traces:dict[int,list[ReadableSpan]]={}
        self._lock=Lock()

    def on_start(self,span:Span,parent_context:Context|None=None)->None:
        """从后台同步的根 span 开始暂存同一条 trace。"""
        context=span.get_span_context()
        if span.name == "rag.sync" and span.parent is None and context.trace_flags.sampled:
            with self._lock:
                self._sync_traces[context.trace_id]=[]

    def on_end(self,span:ReadableSpan)->None:
        """照常排队其他 trace，并在同步失败时提交根 span 和子 spans。"""
        context=span.context
        if context is None:
            return
        with self._lock:
            pending=self._sync_traces.get(context.trace_id)
            if pending is not None:
                pending.append(span)
                if span.parent is not None:
                    return
                del self._sync_traces[context.trace_id]
        if pending is None:
            super().on_end(span)
        elif span.status.status_code == StatusCode.ERROR:
            for item in pending:
                super().on_end(item)
