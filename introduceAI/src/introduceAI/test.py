import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_core.messages import HumanMessage
from langchain_openai import OpenAIEmbeddings
from langgraph.checkpoint.memory import InMemorySaver
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent.graph.workflow import build_workflow
from agent.observability import configure_telemetry, observed_turn
from tools.project_search_tool import create_project_search


def main()->None:

    """用项目查询验证 trace 父子关系和最终回复的出处。"""

    load_dotenv(Path(__file__).with_name(".env"))
    exporter=InMemorySpanExporter()
    tracer_provider,meter_provider=configure_telemetry(span_exporter=exporter)
    try:
        source="KB-TRACE-001"
        project_search=create_project_search(
            [Document(
                page_content="introduceAI 是为个人网站准备的问答助手。",
                metadata={"source":source},
            )],
            OpenAIEmbeddings(model=os.environ["OPENAI_EMBEDDING_MODEL"]),
        )
        workflow=build_workflow(
            tools=[project_search],
            research_tool_names=[project_search.name],
            checkpointer=InMemorySaver(),
        )

        with observed_turn() as span:
            res=workflow.invoke(
                {"messages":[HumanMessage(
                    content="请用 project_search 查询 introduceAI 的用途并给出完整出处。"
                )]},
                config={"configurable":{"thread_id":"local-trace-test"}},
            )
            root=span.get_span_context()

        spans=exporter.get_finished_spans()
        by_id={item.context.span_id:item for item in spans}
        parents={
            "agent.dispatch":"agent.turn",
            "agent.execute":"agent.turn",
            "agent.verify":"agent.turn",
            "agent.tool":"agent.execute",
            "rag.retrieve":"agent.tool",
        }
        llm_parents={"supervisor":"agent.dispatch","verifier":"agent.verify",
                     "primary":"agent.execute","research":"agent.execute"}
        required={"agent.turn","llm.call",*parents}
        missing=required-{item.name for item in spans}
        assert not missing, f"缺少 span：{sorted(missing)}"
        for item in spans:
            assert item.context.trace_id == root.trace_id, item.name
            if item.name == "llm.call":
                assert item.parent is not None
                assert by_id[item.parent.span_id].name == llm_parents[item.attributes["role"]]
                assert item.attributes["usage_status"] in {"reported","missing"}
            elif item.name in parents:
                assert item.parent is not None
                assert by_id[item.parent.span_id].name == parents[item.name], item.name

        reviews=[item for item in spans if item.name == "agent.verify"]
        assert reviews[-1].attributes["approved"] is True, "最终候选回复未通过复核"
        answer=res["messages"][-1].text
        assert source in answer, "最终回复未包含检索出处"
        print(f"trace_id={root.trace_id:032x}")
        print(f"spans={', '.join(item.name for item in spans)}")
        print(answer)
    finally:
        meter_provider.shutdown()
        tracer_provider.shutdown()


if __name__ == "__main__":
    main()
