from pathlib import Path

from langchain_core.tools import BaseTool, tool
from pydantic import Field
from typing import Annotated

from tools._filesystem import resolve_path


def create_read(root:Path)->BaseTool:

    """绑定工作目录并创建 UTF-8 文本读取工具。"""

    root=root.resolve(strict=True)

    @tool("read_tool")
    def read(path:str,
             start_line:Annotated[int,Field(ge=1)]=1,
             limit:Annotated[int,Field(ge=1,le=500)]=200)->dict:

        """读取相对路径的文本，返回行号、内容和续读位置。"""

        target=resolve_path(root,path)
        if not target.is_file():
            raise ValueError("读取目标必须是普通文件")
        with target.open(encoding="utf-8-sig") as file:
            for _ in range(start_line-1):
                if not file.readline():
                    break
            lines=[]
            for _ in range(limit):
                line=file.readline(4097)
                if not line:
                    break
                if len(line)>4096:
                    raise ValueError("单行超过 4096 字符")
                lines.append(line.rstrip("\n"))
            next_line=start_line+len(lines) if file.read(1) else None
        return {"path":target.relative_to(root).as_posix(),
                "start_line":start_line,"lines":lines,"next_line":next_line}

    return read
