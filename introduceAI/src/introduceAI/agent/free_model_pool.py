"""沿用 planApp 免费池的零报价筛选、探测和缓存，适配同步助手工作流。"""

import asyncio
import argparse
import json
import math
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import Lock

from dotenv import dotenv_values
from openai import APIError, Omit, OpenAI, RateLimitError


class FreePoolUnavailable(RuntimeError):
    """当前免费池没有满足本轮能力要求的可用模型。"""


class _SelectedPool:
    """把免费池目录限制到单个已选模型。"""

    def __init__(self, pool, entry: dict) -> None:
        self.base_url = pool.base_url
        self.api_key = pool.api_key
        self.headers = pool.headers
        self._entry = entry

    def select(self):
        """返回切换时用户明确选定的模型。"""
        return self._entry


class FreeModelPool:
    """在单个模块内管理免费目录、健康检测与当前模型调用。"""

    def __init__(self, base_url='https://ai-gateway.kilo.ai/api/v1', api_key='',
                 models=(), interval=1800, timeout=30, probe_tokens=1024,
                 http_client=None):
        """创建无隐式重试的 SDK 客户端，保留显式模型优先顺序。"""
        if not math.isfinite(interval) or interval < 600:
            raise ValueError('FREE_POOL_INTERVAL 必须至少为 600 秒')
        if not math.isfinite(timeout) or timeout <= 0 or probe_tokens <= 0:
            raise ValueError('检测超时与 token 上限必须为正数')
        self.interval = interval
        self.timeout = timeout
        self.probe_tokens = probe_tokens
        self.models = tuple(dict.fromkeys(models))
        headers = {} if api_key else {'Authorization': Omit()}
        options = dict(api_key=api_key or 'anonymous', base_url=base_url,
                       timeout=timeout, max_retries=0)
        self.client = OpenAI(**options, http_client=http_client)
        self.base_url = base_url
        self.api_key = api_key
        self.headers = headers
        self._available = []
        self._checked_at = None
        self._lock = Lock()
        self.report = {}

    @classmethod
    def from_environment(cls, env_file=None, **options):
        """读取免费池配置，显式关闭时返回空值，指定不存在的文件直接报错。"""
        if env_file is not None and not Path(env_file).is_file():
            raise ValueError('指定的配置文件不存在或不是普通文件')
        config = dict(dotenv_values(env_file, interpolate=False)) if env_file else {}
        config.update(os.environ)
        enabled = (config.get('FREE_POOL_ENABLED') or '1').strip().lower()
        if enabled not in {'0', '1', 'true', 'false', 'on', 'off'}:
            raise ValueError('FREE_POOL_ENABLED 必须为 1 或 0')
        if enabled in {'0', 'false', 'off'}:
            return None
        return cls(
            base_url=config.get('FREE_POOL_BASE_URL') or 'https://ai-gateway.kilo.ai/api/v1',
            api_key=config.get('FREE_POOL_API_KEY') or '',
            models=[item.strip() for item in (config.get('FREE_POOL_MODELS') or '').split(',')
                    if item.strip()],
            interval=float(config.get('FREE_POOL_INTERVAL') or 1800),
            timeout=float(config.get('FREE_POOL_TIMEOUT') or 30),
            probe_tokens=int(config.get('FREE_POOL_PROBE_TOKENS') or 1024), **options)

    @staticmethod
    def _is_free(model):
        """只接受明确免费且有完整零报价的目录条目，拒绝未知或收费报价。"""
        prices = model.get('pricing')
        if model.get('isFree') is not True or not isinstance(prices, dict):
            return False
        if not {'prompt', 'completion'}.issubset(prices):
            return False
        try:
            return all(Decimal(str(value)) == 0 for value in prices.values())
        except (InvalidOperation, ValueError):
            return False

    def check_once(self, *, only_if_stale=False):
        """在整轮超时内刷新目录与可用列表，等待中的请求复用同一次检测。"""
        with self._lock:
            if (only_if_stale and self._checked_at is not None
                    and time.monotonic() - self._checked_at < self.interval):
                return self.report
            self._available = []
            self._checked_at = None
            report = {'checked_at': datetime.now(timezone.utc).isoformat(),
                      'status': 'checking', 'selected_model': None, 'models': []}
            self.report = report
            try:
                self._probe(report, time.monotonic() + self.timeout)
                if report['status'] == 'checking':
                    report['status'] = 'ready' if self._available else 'unavailable'
            except TimeoutError:
                report['status'] = 'ready' if self._available else 'unavailable'
                report['error'] = 'check_timeout'
            except (APIError, ValueError, TypeError) as error:
                report['status'] = 'catalog_error'
                report['error'] = type(error).__name__
            self._checked_at = time.monotonic()
            report['selected_model'] = self._available[0]['id'] if self._available else None
            return report

    def _probe(self, report, deadline):
        """筛选目录后逐一发送固定测试词，限流时停止且不继续试探其他模型。"""
        catalog = self.client.get('/models', cast_to=dict, options={'headers': self.headers})
        entries = catalog.get('data')
        if not isinstance(entries, list):
            raise ValueError('模型目录缺少 data 列表')
        free = {item['id']: item for item in entries
                if isinstance(item, dict) and isinstance(item.get('id'), str)
                and self._is_free(item) and 'tools' in (item.get('supported_parameters') or [])}
        ids = [name for name in self.models if name in free] if self.models else list(free)
        for name in ids[:20]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            item = {'model': name, 'available': False}
            report['models'].append(item)
            try:
                reply = self.client.chat.completions.create(
                    model=name,
                    messages=[{'role': 'user', 'content': 'Call the probe function.'}],
                    tools=[{'type': 'function', 'function': {
                        'name': 'probe', 'parameters': {'type': 'object', 'properties': {}},
                    }}],
                    tool_choice={'type': 'function', 'function': {'name': 'probe'}},
                    max_tokens=self.probe_tokens, extra_headers=self.headers,
                    timeout=min(10, remaining))
                choice = reply.choices[0] if reply.choices else None
                calls = choice.message.tool_calls if choice else None
                if calls and any(call.type == 'function' and call.function.name == 'probe' for call in calls):
                    item['available'] = True
                    self._available.append(free[name])
                else:
                    item['error'] = 'tool_call_missing'
            except RateLimitError:
                item['error'] = 'rate_limited'
                report['status'] = 'ready' if self._available else 'rate_limited'
                report['warning'] = 'check_rate_limited'
                break
            except APIError as error:
                item['error'] = type(error).__name__

    def available_models(self):
        """返回最近一次检测的可用模型标识。"""
        self.check_once(only_if_stale=True)
        with self._lock:
            return [entry["id"] for entry in self._available]

    def current_model(self):
        """返回当前优先选用的模型标识。"""
        try:
            return self.select()["id"]
        except FreePoolUnavailable:
            return ""

    def selected_model(self, model_id: str):
        """返回指定可用模型的调用适配器。"""
        from agent.core.llm import FreePoolChatOpenAI

        self.check_once(only_if_stale=True)
        with self._lock:
            entry = next((item for item in self._available if item["id"] == model_id), None)
        if entry is None:
            raise FreePoolUnavailable("模型不在可用列表中")
        model = FreePoolChatOpenAI(
            model=model_id,
            api_key=self.api_key or "anonymous",
            base_url=self.base_url,
            timeout=self.timeout,
            max_retries=0,
            use_responses_api=False,
        )
        model._pool = _SelectedPool(self, entry)
        return model

    def select(self):
        """从已检测模型中选择支持结构化工具调用的模型。"""
        self.check_once(only_if_stale=True)
        with self._lock:
            if self._available:
                return self._available[0]
        raise FreePoolUnavailable('免费模型池暂不可用，请稍后重试')

    def close(self):
        """关闭目录检测使用的 SDK 连接。"""
        self.client.close()


async def main():
    """检测当前免费模型目录并输出可用性报告。"""
    parser = argparse.ArgumentParser(description=__doc__)
    env_file = Path(__file__).resolve().parents[1] / '.env'
    parser.add_argument('--env-file', default=env_file if env_file.is_file() else None)
    parser.add_argument('--once', action='store_true', help='仅检测一次')
    args = parser.parse_args()
    pool = FreeModelPool.from_environment(args.env_file)
    if pool is None:
        print(json.dumps({'status': 'disabled'}))
        return 0
    try:
        while True:
            report = pool.check_once()
            print(json.dumps(report, ensure_ascii=False), flush=True)
            if args.once:
                return 0 if report['status'] == 'ready' else 1
            await asyncio.sleep(pool.interval)
    finally:
        pool.close()


if __name__ == '__main__':
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        pass
