from pathlib import Path
from typing import Annotated

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from tools._filesystem import run_rg


def create_glob(root:Path)->BaseTool:

    """绑定工作目录并创建文件模式查找工具。"""

    root=root.resolve(strict=True)

    @tool("glob_tool")
    def glob(pattern:str,limit:Annotated[int,Field(ge=1,le=500)]=100)->dict:

        """查找匹配 glob 模式的文件，返回相对路径和截断状态。"""

        if not pattern.strip() or pattern.startswith("!"):
            raise ValueError("请提供包含匹配的 glob 模式")
        output=run_rg(root,["--files","--sort","path","--null","--glob",pattern,"--","."])
        files=[Path(path).as_posix() for path in output.split("\0") if path]
        return {"files":files[:limit],"truncated":len(files)>limit}

    return glob
