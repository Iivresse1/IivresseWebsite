from typing import Annotated

from langchain_core.tools import InjectedToolCallId, tool
from langgraph.runtime import get_runtime

from service.todo.todos import TodoCreate, TodoPreview, Todos

CREATE_TODO_TOOL_NAME = "create_plan_todo"


def create_todo_tool(todos: Todos):
    """注册只允许为认证账号新增待办的工具。"""
    @tool(CREATE_TODO_TOOL_NAME)
    def create_plan_todo(
        title: str,
        date: str | None,
        start: str | None,
        end: str | None,
        deadline: str | None,
        operation_id: Annotated[str, InjectedToolCallId],
    ) -> str:
        """将已获批的计划待办保存到账户。"""
        preview = TodoPreview(title=title, date=date, start=start, end=end, deadline=deadline)
        todo = TodoCreate(**preview.model_dump(), done=False)
        todos.create(
            get_runtime().context["user_id"],
            todo.model_dump(),
            operation_id=operation_id,
        )
        return "待办已保存"

    return create_plan_todo
