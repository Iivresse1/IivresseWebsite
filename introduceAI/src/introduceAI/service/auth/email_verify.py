"""集中管理用途隔离、一次性邮件验证码与计时。"""

import re
from secrets import randbelow
from threading import Lock
from time import monotonic
from hmac import compare_digest


def normalize_email(value):
    """统一注册邮箱格式，保留加号及点号别名的独立身份。"""
    value = value.strip().casefold()
    if len(value) > 254 or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", value):
        raise ValueError('请输入有效邮箱')
    local = value.split('@')[0]
    if len(local) > 64 or local.startswith('.') or local.endswith('.') or '..' in local:
        raise ValueError('请输入有效邮箱')
    return value


class EmailVerify:
    def __init__(self, sender, clock=monotonic):
        """持有发信依赖、时钟与本进程验证码状态。"""
        self.sender = sender
        self.clock = clock
        self.codes = {}
        self.sent_at = {}
        self.lock = Lock()

    def send(self, email, purpose, *, deliver=True):
        """强制邮箱共享冷却，未知邮箱只记冷却，实际发信成功才替换验证码。"""
        email = normalize_email(email)
        if purpose not in {'register', 'reset'}:
            raise ValueError('验证码用途无效')
        with self.lock:
            now = self.clock()
            self.codes = {key: item for key, item in self.codes.items() if item['expires_at'] > now}
            self.sent_at = {key: sent for key, sent in self.sent_at.items() if now - sent < 60}
            if email in self.sent_at:
                raise ValueError('请在60秒后重新发送')
            if not deliver:
                self.sent_at[email] = now
                return
            old = self.codes.get((email, purpose))
            code = f'{randbelow(1000000):06d}'
            while old and code == old['code']:
                code = f'{randbelow(1000000):06d}'
            try:
                self.sender.send(email, purpose, code)
            except Exception:
                raise ValueError('验证码发送失败，请稍后重试') from None
            sent = self.clock()
            self.codes[email, purpose] = {'code': code, 'expires_at': sent + 900, 'errors': 0}
            self.sent_at[email] = sent

    def verify(self, email, purpose, code):
        """校验用途、期限及错误次数，成功后消费验证码。"""
        email = normalize_email(email)
        with self.lock:
            key = email, purpose
            item = self.codes.get(key)
            if item is None or item['expires_at'] <= self.clock():
                self.codes.pop(key, None)
                raise ValueError('验证码无效或已失效')
            if not compare_digest(item['code'].encode(), code.encode()):
                item['errors'] += 1
                if item['errors'] >= 5:
                    del self.codes[key]
                raise ValueError('验证码无效或已失效')
            del self.codes[key]
