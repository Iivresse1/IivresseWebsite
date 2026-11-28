import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from langchain_core.tools import BaseTool, tool

from agent.observability import observed_span


def create_notepad(db_path:Path)->BaseTool:

    """绑定 SQLite 数据库并创建持久笔记工具。"""

    db_path=db_path.resolve()
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS notes (title TEXT PRIMARY KEY,content TEXT NOT NULL)"
        )

    @tool("notepad_tool")
    def notepad(action:Literal["read","save","list"],title:str="",content:str|None=None)->dict:

        """列出笔记标题、读取指定标题，或按标题保存并覆盖持久笔记。"""

        title=title.strip()
        if action != "list" and not title:
            raise ValueError("请输入笔记标题")
        if action == "save" and content is None:
            raise ValueError("保存笔记时需要提供内容")
        with observed_span(f"db.note_{action}"), closing(sqlite3.connect(db_path)) as conn, conn:
            if action == "list":
                rows=conn.execute("SELECT title FROM notes ORDER BY title LIMIT 101").fetchall()
                return {"titles":[row[0] for row in rows[:100]],"truncated":len(rows)>100}
            if action == "read":
                row=conn.execute("SELECT content FROM notes WHERE title=?",(title,)).fetchone()
                if row is None:
                    return {"title":title,"status":"not_found"}
                return {"title":title,"content":row[0],"status":"found"}
            conn.execute(
                "INSERT INTO notes(title,content) VALUES(?,?) "
                "ON CONFLICT(title) DO UPDATE SET content=excluded.content",
                (title,content),
            )
            return {"title":title,"status":"saved"}

    return notepad

