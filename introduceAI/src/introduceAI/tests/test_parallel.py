import pytest
from unittest.mock import MagicMock, patch
from agent.core.parallel import (
    Parallel, SubagentPlan, SubagentTask, SubagentResult,
    ParallelJoinResult, SUBAGENT_WORKERS, MAX_SUBAGENTS,
)
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage


class TestParallelConstants:
    def test_workers(self):
        assert SUBAGENT_WORKERS == ("jason", "wage", "muck")

    def test_max_subagents(self):
        assert MAX_SUBAGENTS == 3


class TestParallelPlan:
    def _make_parallel(self, plan_result):
        model = MagicMock()
        return Parallel(model, []), model

    @patch("agent.core.parallel.invoke_structured")
    def test_plan_single_task(self, mock_invoke):
        mock_invoke.return_value = SubagentPlan(tasks=[
            SubagentTask(worker="jason", task="查天气"),
        ])
        parallel, _ = self._make_parallel(None)
        msgs = [HumanMessage(content="今天天气如何")]
        tasks = parallel.plan_tasks(msgs, "research")
        assert [(task.worker, task.task) for task in tasks] == [("jason", "查天气")]

    @patch("agent.core.parallel.invoke_structured")
    def test_plan_three_tasks(self, mock_invoke):
        mock_invoke.return_value = SubagentPlan(tasks=[
            SubagentTask(worker="jason", task="查天气数据"),
            SubagentTask(worker="wage", task="查新闻来源"),
            SubagentTask(worker="muck", task="查项目知识库"),
        ])
        parallel, _ = self._make_parallel(None)
        msgs = [HumanMessage(content="综合天气和新闻")]
        tasks = parallel.plan_tasks(msgs, "research")
        assert [task.worker for task in tasks] == ["jason", "wage", "muck"]

    @patch("agent.core.parallel.invoke_structured")
    def test_plan_truncates_over_limit(self, mock_invoke):
        mock_invoke.return_value = SubagentPlan(tasks=[
            SubagentTask(worker="jason", task="A"),
            SubagentTask(worker="wage", task="B"),
            SubagentTask(worker="muck", task="C"),
            SubagentTask(worker="jason", task="D"),
        ])
        parallel, _ = self._make_parallel(None)
        tasks = parallel.plan_tasks([HumanMessage(content="x")], "general")
        assert len(tasks) == 3


class TestParallelJoin:
    def _make_result(self, worker, summary, status="success"):
        return SubagentResult(
            worker=worker, task=f"task-{worker}", summary=summary,
            status=status,
            reply=AIMessage(content=f"reply from {worker}") if status == "success" else None,
            tool_results=[],
        )

    def test_join_all_success(self):
        model = MagicMock()
        model.invoke.return_value = AIMessage(content="merged answer")
        parallel = Parallel(model, [])
        results = [self._make_result("jason", "ok"), self._make_result("wage", "ok")]
        msgs = [HumanMessage(content="test")]
        result = parallel.join(results, msgs, "research")
        assert result["reply"].text == "merged answer"
        assert len(result["subagent_results"]) == 2
        assert len(result["tool_results"]) == 0

    def test_join_partial_failure(self):
        model = MagicMock()
        model.invoke.return_value = AIMessage(content="merged answer")
        parallel = Parallel(model, [])
        results = [
            self._make_result("jason", "ok", status="success"),
            self._make_result("wage", "", status="failed"),
        ]
        result = parallel.join(results, [], "research")
        assert result["reply"].text == "merged answer"
        assert len(result["subagent_results"]) == 2
        assert result["subagent_results"][1]["status"] == "failed"

    def test_join_all_failed(self):
        model = MagicMock()
        parallel = Parallel(model, [])
        results = [
            self._make_result("jason", "", status="failed"),
            self._make_result("wage", "", status="failed"),
        ]
        result = parallel.join(results, [], "research")
        assert "失败" in result["reply"].text
        assert len(result["tool_results"]) == 0

    def test_join_merges_tool_results(self):
        tool_msg = ToolMessage(content="search result", tool_call_id="c1", name="web_search_tool")
        model = MagicMock()
        model.invoke.return_value = AIMessage(content="merged")
        parallel = Parallel(model, [])
        results = [self._make_result("jason", "ok")]
        results[0]["tool_results"] = [tool_msg]
        result = parallel.join(results, [], "research")
        assert len(result["tool_results"]) == 1
        assert result["tool_results"][0].name == "web_search_tool"
