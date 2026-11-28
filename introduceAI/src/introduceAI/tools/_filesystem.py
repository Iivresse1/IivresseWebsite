import subprocess
from pathlib import Path, PureWindowsPath


def resolve_path(root:Path,path:str)->Path:

    """解析工作目录下的相对路径并检查解析后的位置。"""

    relative=Path(path)
    windows_path=PureWindowsPath(path)
    if relative.anchor or windows_path.anchor or ":" in path:
        raise ValueError("请提供工作目录下的相对路径")

    target=(root/relative).resolve()
    if not target.is_relative_to(root):
        raise ValueError("路径超出工具的工作目录")
    return target


def run_rg(root:Path,args:list[str])->str:

    """在指定目录运行 ripgrep，并区分无结果与执行失败。"""

    res=subprocess.run(
        ["rg","--no-config",*args],cwd=root,
        capture_output=True,encoding="utf-8",errors="replace",timeout=15,
    )
    if res.returncode not in (0,1):
        raise RuntimeError(res.stderr.strip() or f"ripgrep 执行失败（{res.returncode}）")
    return res.stdout
