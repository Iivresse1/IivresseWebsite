from pathlib import Path
from tempfile import NamedTemporaryFile

from langchain_core.tools import BaseTool, tool

from tools._filesystem import resolve_path


def create_write(root:Path)->BaseTool:

    """绑定工作目录并创建 UTF-8 文本写入工具。"""

    root=root.resolve(strict=True)

    @tool("write_tool")
    def write(path:str,content:str)->dict:

        """创建或覆盖指定相对路径的 UTF-8 文件，父目录需已存在。"""

        target=resolve_path(root,path)
        file=NamedTemporaryFile(dir=target.parent,delete=False)
        temporary=Path(file.name)
        try:
            with file:
                file.write(content.encode("utf-8"))
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return {"path":target.relative_to(root).as_posix(),"status":"saved"}

    return write
