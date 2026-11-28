import subprocess
from pathlib import Path
from tempfile import TemporaryFile

from langchain_core.tools import BaseTool, tool


def create_bash(root:Path,bash_executable:Path)->BaseTool:

    """为受信任的本地入口创建 Bash 命令工具。"""

    root=root.resolve(strict=True)
    bash_executable=bash_executable.resolve(strict=True)

    @tool("bash_tool")
    def bash(command:str)->dict:

        """在配置的工作目录启动 Bash，返回退出码和合并输出。"""

        if not command.strip():
            raise ValueError("命令不能为空")
        with TemporaryFile() as output:
            res=subprocess.run(
                [str(bash_executable),"--noprofile","--norc","-c",command],
                cwd=root,stdin=subprocess.DEVNULL,stdout=output,
                stderr=subprocess.STDOUT,timeout=30,
            )
            output.seek(0)
            data=output.read(16001)
        return {"exit_code":res.returncode,"output":data[:16000].decode("utf-8",errors="replace"),
                "truncated":len(data)>16000}

    return bash
