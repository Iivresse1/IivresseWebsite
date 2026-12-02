from collections.abc import Sequence
from typing import Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from agent.core.react import React
from agent.model_telemetry import invoke_structured, observe_model_call
from agent.prompt.prompt import PARALLEL_PLAN_PROMPT, SUBAGENT_PROMPT

SUBAGENT_WORKERS = ("jason", "wage", "muck")
MAX_SUBAGENTS = 3

class SubagentTask(BaseModel):

    """拆分后的单个子任务"""

    worker: Literal["jason","wage","muck"]=Field(description="负责该子任务的子Agent名字")
    task: str=Field(description="子任务描述，具体且可独立执行")


class SubagentPlan(BaseModel):

    """拆分器输出：最多3个独立子任务"""

    tasks: list[SubagentTask]=Field(description="拆分后的子任务列表，最多3个")


class SubagentInput(TypedDict):

    """Send 派发给子Agent节点的输入"""

    worker:str
    task:str
    todo_list:str
    messages:list[BaseMessage]


class SubagentResult(TypedDict):

    """单个子Agent的完整执行记录，汇入 AgentState.subagent_results"""

    worker:str
    task:str
    summary:str
    status:str
    reply:AIMessage|None
    tool_results:list[ToolMessage]


class ParallelJoinResult(TypedDict):

    """join 节点的输出，供 execute 层写入 AgentState"""

    reply:AIMessage
    tool_results:list[ToolMessage]
    subagent_results:list[SubagentResult]


class Parallel:

    """将当前任务拆分给多个子Agent并行执行，再合并结果"""

    def __init__(self,model:BaseChatModel,registry:BaseTool|list[BaseTool],*,role:str="parallel")->None:

        """为每个命名子Agent创建同质 React 实例。"""

        tools = registry.all_tools() if hasattr(registry, "all_tools") else list(registry)
        self._model=model
        self._planner=model.with_structured_output(SubagentPlan,method="function_calling",include_raw=True)
        self._workers={
            name: React(model,tools,SUBAGENT_PROMPT,role=f"{role}:{name}")
            for name in SUBAGENT_WORKERS
        }

    def plan_tasks(
        self,
        messages:Sequence[BaseMessage],
        todo_list:str,
        review_feedback:str="",
    )->list[SubagentTask]:

        """调用拆分器，产出最多 MAX_SUBAGENTS 个子任务。"""

        checklist=f"当前任务清单\n{todo_list}"
        if review_feedback:
            checklist+=f"\n上次复核发现的缺口：\n{review_feedback}"
        inputs=[SystemMessage(content=PARALLEL_PLAN_PROMPT),SystemMessage(content=checklist),*messages]
        result:SubagentPlan=invoke_structured(
            self._planner,inputs,role="parallel_plan",result_type=SubagentPlan,
        )
        return result.tasks[:MAX_SUBAGENTS]

    def join(
        self,
        results:list[SubagentResult],
        messages:Sequence[BaseMessage],
        todo_list:str,
    )->ParallelJoinResult:

        """合并各子Agent结果，产出最终执行回复和摘要列表。"""

        successful=[r for r in results if r["status"]=="success" and r["reply"] is not None]
        if not successful:
            fallback=AIMessage(content="所有子Agent执行失败，未能完成任务。")
            return ParallelJoinResult(
                reply=fallback,
                tool_results=[],
                subagent_results=list(results),
            )

        parts=[]
        for r in successful:
            sub_tools="\n".join(
                f"  [{t.name}] {t.content}" for t in r["tool_results"]
            ) or "  （无工具调用）"
            parts.append(
                f"子Agent {r['worker']} 的任务：{r['task']}\n"
                f"回复：\n{r['reply'].text}\n"
                f"工具结果：\n{sub_tools}"
            )
        evidence="\n\n---\n\n".join(parts)
        checklist=f"本轮任务清单\n{todo_list}"
        synthesis_prompt=(
            f"{checklist}\n"
            f"以下是各子Agent的执行结果。请合并成一个最终回复，"
            f"保留各部分的关键信息和出处，解决冲突时说明差异。\n\n{evidence}"
        )
        synthesis_messages = [SystemMessage(content=synthesis_prompt), *messages]
        final = observe_model_call(
            "parallel.synthesis", synthesis_messages, lambda: self._model.invoke(synthesis_messages),
        )
        if not isinstance(final,AIMessage):
            final=AIMessage(content=str(final))

        flat_tools=[]
        for r in successful:
            flat_tools.extend(r["tool_results"])

        return ParallelJoinResult(
            reply=final,
            tool_results=flat_tools,
            subagent_results=list(results),
        )


