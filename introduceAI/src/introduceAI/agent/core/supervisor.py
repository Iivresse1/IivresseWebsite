from collections.abc import Sequence
from typing import Literal

from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from agent.model_telemetry import invoke_structured
from agent.prompt.prompt import SUPERVISOR_PROMPT


TODO_LISTS: dict[str, tuple[str, ...]] = {
    "general": (
        "理解当前请求和前文指代。",
        "逐项回答用户实际提出的问题。",
    ),
    "research": (
        "查询用户指定的资料来源，项目事实优先查项目知识库。",
        "提供可核对的出处，说明冲突或缺少的资料。",
    ),
    "action": (
        "按用户请求查资料，并执行用户明确要求的操作。",
        "根据工具回执准确说明已完成、已提交或失败。",
    ),
}


class Dispatch(BaseModel):

    """ 记录本轮：执行者/任务清单 """

    executor: Literal["simple", "primary", "research", "parallel", "finance", "todo"] = Field(
        description="直接回答、通用执行、资料查询、并行拆分、公司金融分析或新增个人待办"
    )
    todo_list: Literal["general","research","action"]=Field(description="任务清单")
    allow_notepad_write: bool = Field(
        default=False, description="仅当用户本轮明确要求保存或覆盖 Notepad 笔记时为 true"
    )


class Supervisor:

    """ 确定本轮由谁执行/使用哪份任务清单 """

    def __init__(self,model:BaseChatModel):

        """配置派发结果的结构化输出，并保留原始消息供计量。"""

        self._model=model.with_structured_output(Dispatch,method="function_calling",include_raw=True)

    def dispatch(
        self, messages: Sequence[BaseMessage], review_feedback: str = "", *, allow_todo: bool = True,
    ) -> Dispatch:
        """根据会话与复核反馈选择执行者和任务清单。"""

        names=",".join(TODO_LISTS)
        prompt=f"{SUPERVISOR_PROMPT}\n可用任务清单:{names}"
        if not allow_todo:
            prompt += "\n待办判断已完成，本次只允许 simple、primary、research、parallel 或 finance。"
        if review_feedback:
            prompt += f"\n上次复核发现的缺口：\n{review_feedback}"

        return invoke_structured(
            self._model, [SystemMessage(content=prompt), *messages],
            role="supervisor", result_type=Dispatch,
        )

    


