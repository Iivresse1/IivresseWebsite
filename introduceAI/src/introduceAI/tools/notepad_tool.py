from typing import Literal

from langchain_core.tools import BaseTool, tool
from langgraph.runtime import get_runtime

from agent.memory.memory import Memory


def create_notepad(memory: Memory) -> BaseTool:
    """绑定记忆存储并创建持久笔记工具。"""

    @tool("notepad_tool")
    def notepad(action: Literal["read", "save", "list"], title: str = "", content: str | None = None) -> dict:
        """列出或读取当前账户的笔记。仅在用户明确要求时按标题保存并覆盖笔记。"""

        title = title.strip()
        if action != "list" and not title:
            raise ValueError("请输入笔记标题")
        if action == "save" and content is None:
            raise ValueError("保存笔记时需要提供内容")

        context = get_runtime().context or {}
        user_id = context.get("user_id")
        if not user_id:
            raise ValueError("访问笔记需要认证账户")
        if action == "list":
            titles = memory.list_notepads(user_id)
            return {"titles": titles[:100], "truncated": len(titles) > 100}
        if action == "read":
            note = memory.read_notepad(user_id, title)
            if note is None:
                return {"title": title, "status": "not_found"}
            return {"title": title, "content": note, "status": "found"}

        if not context.get("allow_notepad_write"):
            return {"title": title, "status": "write_not_allowed"}
        memory.save_notepad(user_id, title, content)
        return {"title": title, "status": "saved"}

    return notepad
