import json
from typing import Annotated
from urllib.request import Request, urlopen

from langchain_core.tools import BaseTool, tool
from pydantic import Field


def create_web_search(api_key:str)->BaseTool:

    """绑定 Tavily API 密钥并创建网页搜索工具。"""

    api_key=api_key.strip()
    if not api_key:
        raise ValueError("请配置 TAVILY_API_KEY")

    @tool("web_search_tool")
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
        with urlopen(request,timeout=15) as response:
            res=json.load(response)
        return [
            {"title":item["title"],"content":item.get("content",""),"source":item["url"]}
            for item in res["results"][:limit]
        ]

    return search
