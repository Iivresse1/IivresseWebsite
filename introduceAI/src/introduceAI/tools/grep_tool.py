import json
from pathlib import Path
from typing import Annotated

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from tools._filesystem import resolve_path, run_rg


def create_grep(root:Path)->BaseTool:

    """绑定工作目录并创建 ripgrep 文本搜索工具。"""

    root=root.resolve(strict=True)

    @tool("grep_tool")
    def grep(pattern:str,path:str=".",literal:bool=False,
             limit:Annotated[int,Field(ge=1,le=200)]=50)->dict:

        """按正则表达式或字面文本查找匹配行，返回路径、行号和内容。"""

        if not pattern:
            raise ValueError("搜索内容不能为空")
        target=resolve_path(root,path).relative_to(root)
        args=["--json","--sort","path","--max-count",str(limit+1),
              "--max-columns","1000","--max-columns-preview"]
        if literal:
            args.append("--fixed-strings")
        output=run_rg(root,[*args,"-e",pattern,"--",str(target)])
        matches=[]
        for line in output.splitlines():
            item=json.loads(line)
            if item["type"] != "match":
                continue
            data=item["data"]
            path_text=data["path"].get("text")
            if path_text is None:
                continue
            matches.append({"path":Path(path_text).as_posix(),
                            "line":data["line_number"],
                            "text":data["lines"].get("text","").rstrip("\r\n")})
            if len(matches)>limit:
                break
        return {"matches":matches[:limit],"truncated":len(matches)>limit}

    return grep
