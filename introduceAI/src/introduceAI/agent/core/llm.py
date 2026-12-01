import os

from langchain_openai import ChatOpenAI
from pydantic import PrivateAttr

from agent.free_model_pool import FreeModelPool, FreePoolUnavailable


class FreePoolChatOpenAI(ChatOpenAI):
    """把免费池当前可用模型接入现有的 ChatOpenAI 调用。"""

    _pool: FreeModelPool | None = PrivateAttr(default=None)

    @property
    def pool(self):
        """读取免费池目录，供会话模型选择使用。"""
        return self._pool

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        """填入免费模型名，并为纯文本模型保留附件提示。"""
        if self._pool is None:
            raise FreePoolUnavailable("当前没有启用聊天模型")
        entry = self._pool.select()
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        payload["model"] = entry["id"]
        if self._pool.headers:
            payload["extra_headers"] = {**(payload.get("extra_headers") or {}), **self._pool.headers}
        modalities = (entry.get("architecture") or {}).get("input_modalities") or []
        if "image" not in modalities:
            for message in payload["messages"]:
                content = message.get("content")
                if isinstance(content, list):
                    message["content"] = [
                        {"type": "text", "text": "[此处附有图片，当前模型无法读取。请向用户说明，并根据现有文字回答。]"}
                        if isinstance(block, dict) and block.get("type") == "image_url" else block
                        for block in content
                    ]
        return payload

    async def aclose(self):
        """关闭免费池探测连接和聊天 SDK 客户端。"""
        if self._pool is not None:
            self._pool.close()
        self.root_client.close()
        await self.root_async_client.close()


def create_model() -> ChatOpenAI:
    """优先使用自定义 OpenAI 兼容模型，未配置时使用免费池。"""
    model = os.environ.get("OPENAI_MODEL", "").strip()
    if model:
        base_url = os.environ.get("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1"
        return ChatOpenAI(model=model, base_url=base_url, timeout=30, max_retries=0)

    pool = FreeModelPool.from_environment()
    model = FreePoolChatOpenAI(
        model="free-pool",
        api_key=(pool.api_key or "anonymous") if pool else "disabled",
        base_url=pool.base_url if pool else "https://api.openai.com/v1",
        timeout=pool.timeout if pool else None,
        max_retries=0,
        use_responses_api=False,
    )
    model._pool = pool
    return model
