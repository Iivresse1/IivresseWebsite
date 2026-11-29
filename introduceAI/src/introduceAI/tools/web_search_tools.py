import json
from typing import Annotated
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from langchain_core.tools import BaseTool, tool
from pydantic import Field


WEB_SEARCH_TOOL = "web_search_tool"


def web_sources(content: str | list[dict[str, str]] | object) -> list[dict[str, str]]:
    """从网页搜索回执提取可公开展示的标题和地址。"""
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return []
    sources = []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict) or not isinstance(url := item.get("source"), str):
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        sources.append({"url": url, "title": str(item.get("title") or parsed.hostname)[:160]})
    return sources[:5]


def create_web_search(api_key:str)->BaseTool:

    """绑定 Tavily API 密钥并创建网页搜索工具。"""

    api_key=api_key.strip()
    if not api_key:
        raise ValueError("请配置 TAVILY_API_KEY")

    @tool(WEB_SEARCH_TOOL)
    def search(query:str,limit:Annotated[int,Field(ge=1,le=20)]=5)->list[dict[str,str]]:

        """搜索公开网页，返回标题、摘要和可引用的网页地址。"""

        query=query.strip()
        if not query or len(query)>600 or len(query.split())>75:
            raise ValueError("请输入不超过 600 字符且不超过 75 词的查询")
        payload=json.dumps({"query":query,"max_results":limit,"search_depth":"basic"})
        request=Request(
            "https://api.tavily.com/search",
            data=payload.encode("utf-8"),
            headers={"Accept":"application/json","Content-Type":"application/json",
                     "Authorization":f"Bearer {api_key}"},
            method="POST",
        )
        with urlopen(request, timeout=15) as response:
            try:
                payload = json.load(response)
            except ValueError as error:
                raise OSError("网页搜索服务返回了无效的 JSON。") from error

        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            raise OSError("网页搜索服务返回了无效的结果。")

        sources = []
        for item in results[:limit]:
            if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not isinstance(item.get("url"), str):
                raise OSError("网页搜索服务返回了无效的结果条目。")
            sources.append({"title": item["title"], "content": item.get("content", ""), "source": item["url"]})
        return sources

    return search
