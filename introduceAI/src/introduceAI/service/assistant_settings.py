"""保存当前账号的模型连接和联网搜索配置。"""

import sqlite3
from contextlib import closing
from ipaddress import ip_address
from pathlib import Path
from socket import SOCK_STREAM, getaddrinfo

import httpx
from fastapi import APIRouter, HTTPException, Request
from langchain_openai import ChatOpenAI
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

from service.auth.routes import UserId

DEFAULT_BASE_URL = "https://api.openai.com/v1"
router = APIRouter(prefix="/api/assistant/settings")


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    model: str = Field(default="", max_length=200)
    base_url: AnyHttpUrl | None = None
    api_key: str | None = Field(default=None, max_length=4096)
    tavily_key: str | None = Field(default=None, max_length=4096)

    @field_validator("api_key", "tavily_key")
    @classmethod
    def validate_key(cls, value):
        """限制密钥字符为 HTTP 认证头可用的可打印 ASCII 字符。"""
        if value and any(not 33 <= ord(character) <= 126 for character in value):
            raise ValueError("API Key 只能包含可打印的 ASCII 字符，且不能包含空格")
        return value


class AssistantSettings:
    def __init__(self, path: Path):
        """初始化独立的账号助手设置表。"""
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS assistant_settings (user_id TEXT PRIMARY KEY, "
                "model TEXT NOT NULL, base_url TEXT NOT NULL, "
                "api_key TEXT NOT NULL, tavily_key TEXT NOT NULL)"
            )

    @staticmethod
    def _read(db, user_id):
        """读取账号设置，缺省时返回站点默认配置的空覆盖。"""
        row = db.execute(
            "SELECT model,base_url,api_key,tavily_key FROM assistant_settings WHERE user_id=?",
            (user_id,),
        ).fetchone()
        return row or ("", "", "", "")

    def read(self, user_id):
        """获取指定账号的模型连接和 Tavily 密钥。"""
        with closing(sqlite3.connect(self.path)) as db:
            return self._read(db, user_id)

    def save(self, user_id, body: SettingsInput):
        """更新账号设置，省略密钥时保留同一连接的现有密钥。"""
        base_url = ""
        if body.model:
            base_url = str(body.base_url or DEFAULT_BASE_URL).rstrip("/")
            url = httpx.URL(base_url)
            try:
                public_address(url)
            except (ValueError, OSError):
                raise HTTPException(422, "请输入可访问的公网 HTTPS 模型接口地址") from None

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _, previous_url, api_key, tavily_key = self._read(db, user_id)
            if body.model:
                if body.api_key is not None:
                    api_key = body.api_key
                if not api_key or (body.api_key is None and previous_url != base_url):
                    raise HTTPException(422, "首次配置或更换接口地址时，请填写模型 API Key")
            else:
                api_key = ""
            if body.tavily_key is not None:
                tavily_key = body.tavily_key
            row = (body.model, base_url, api_key, tavily_key)
            db.execute(
                "INSERT INTO assistant_settings VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "model=excluded.model,base_url=excluded.base_url,api_key=excluded.api_key,"
                "tavily_key=excluded.tavily_key",
                (user_id, *row),
            )
            return row


def public_address(url: httpx.URL):
    """解析地址并选取可直连的公网 IP，拒绝私网、保留和组播地址。"""
    if (url.scheme != "https" or not url.host or url.port or url.userinfo
            or url.query or url.fragment):
        raise ValueError("无效的公网 HTTPS 地址")
    addresses = [
        ip_address(item[4][0])
        for item in getaddrinfo(url.raw_host.decode("ascii"), 443, type=SOCK_STREAM)
    ]
    if not addresses or any(not address.is_global or address.is_multicast for address in addresses):
        raise ValueError("接口地址必须解析到公网")
    return str(next((address for address in addresses if address.version == 4), addresses[0]))


def pin_public_request(request: httpx.Request):
    """连接已校验的公网 IP，并用原域名验证 TLS 证书。"""
    url = request.url
    request.extensions["sni_hostname"] = url.raw_host.decode("ascii")
    request.url = url.copy_with(host=public_address(url))


def account_model(model, base_url, api_key, client):
    """创建本轮使用的 OpenAI 兼容模型。"""
    return ChatOpenAI(
        model=model, base_url=base_url, api_key=api_key, http_client=client,
        timeout=30, max_retries=0, use_responses_api=False,
    )


def settings_view(row, request):
    """仅返回公开配置字段和是否已保存密钥。"""
    model, base_url, api_key, tavily_key = row
    return {
        "model": model,
        "base_url": base_url,
        "has_api_key": bool(api_key),
        "has_tavily_key": bool(tavily_key),
        "default_search": bool(request.app.state.tavily_key),
        "default_model": request.app.state.default_model_source,
    }


@router.get("")
def read_settings(request: Request, user_id: UserId):
    """读取当前登录账号的助手设置。"""
    return settings_view(request.app.state.assistant_settings.read(user_id), request)


@router.put("")
def save_settings(body: SettingsInput, request: Request, user_id: UserId):
    """保存当前登录账号的助手设置。"""
    return settings_view(request.app.state.assistant_settings.save(user_id, body), request)
