from collections.abc import Iterable

from langchain_core.tools import BaseTool


class ToolRegistry:

    """按名称注册并选择工具。"""

    def __init__(self, tools: Iterable[BaseTool]) -> None:

        """建立工具名称索引并拒绝重名。"""
        
        self._tools: dict[str, BaseTool] = {}
        
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"工具名称重复：{tool.name}")
        
            self._tools[tool.name] = tool
            print(f"{tool.name}注册成功")

    def select(self,names: Iterable[str]) -> list[BaseTool]:

        """按指定顺序取得执行者可调用的工具。"""
        
        return [self._tools[name] for name in names]

    def all_tools(self) -> list[BaseTool]:

        """返回已注册的全部工具。"""
        
        return list(self._tools.values())