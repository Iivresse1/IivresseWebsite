"""集中管理用户账号与持久登录会话。"""

import re
import sqlite3
from contextlib import closing
from hashlib import scrypt, sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_hex
from time import time

from pydantic import BaseModel, ConfigDict, Field, field_validator

from service.auth.email_verify import normalize_email


EXACT_MATCH = 2
SUBSTRING_MATCH = 1
NO_MATCH = 0


class Credentials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)

    @field_validator('username')
    @classmethod
    def validate_username(cls, value):
        """统一用户名首尾空白与大小写，并限制为文字、数字及常用连接符。"""
        value = value.strip().casefold()
        if not re.fullmatch(r'[\w.-]{3,32}', value):
            raise ValueError('用户名需为 3–32 个文字、数字、下划线、点或短横线')
        return value


class EmailAddress(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(max_length=254)

    @field_validator('email')
    @classmethod
    def validate_email(cls, value):
        """按共享规则验证并统一注册邮箱。"""
        return normalize_email(value)


class Registration(Credentials, EmailAddress):
    code: str = Field(min_length=1, max_length=64)


class PasswordReset(EmailAddress):
    code: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=128)


class Auth:
    cookie_name = 'introduceai_session'
    cookie_max_age = 90 * 24 * 60 * 60

    def __init__(self,db_path:Path)->None:
        """初始化账号和登录会话数据库。"""
        self.registry=db_path
        with closing(sqlite3.connect(self.registry)) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                    salt TEXT NOT NULL, password_hash BLOB NOT NULL, email TEXT UNIQUE NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL,
                    expires_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS sessions_account ON sessions(account_id);
            ''')

    @staticmethod
    def _password(password, salt):
        """使用独立随机盐和 scrypt 计算密码摘要，不保存密码原文。"""
        return scrypt(password.encode('utf-8'), salt=bytes.fromhex(salt),
                      n=2**17, r=8, p=1, maxmem=256 * 1024 * 1024, dklen=64)

    def _session(self, db, account_id, username):
        """签发固定90天有效的新会话，数据库仅保存令牌摘要。"""
        token = token_hex(32)
        expires_at = time() + self.cookie_max_age
        db.execute('DELETE FROM sessions WHERE expires_at <= ?', (time(),))
        db.execute('INSERT INTO sessions VALUES (?, ?, ?)',
                   (sha256(token.encode()).hexdigest(), account_id, expires_at))
        return token, {'user_id': account_id, 'username': username, 'expires_at': expires_at}

    def register(self, credentials):
        """保存具有唯一邮箱的空数据账号并签发会话。"""
        salt = token_hex(16)
        password_hash = self._password(credentials.password, salt)
        with closing(sqlite3.connect(self.registry)) as db, db:
            account_id = token_hex(32)
            try:
                db.execute('INSERT INTO accounts (id, username, salt, password_hash, email) VALUES (?, ?, ?, ?, ?)',
                           (account_id, credentials.username, salt, password_hash, credentials.email))
            except sqlite3.IntegrityError:
                raise ValueError('用户名或邮箱已被使用') from None
            return self._session(db, account_id, credentials.username)

    def email_registered(self, email):
        """按已统一格式的邮箱判断账号是否存在。"""
        with closing(sqlite3.connect(self.registry)) as db:
            return db.execute('SELECT 1 FROM accounts WHERE email = ?', (email,)).fetchone() is not None

    def search_users(self, query: str, offset: int, limit: int) -> list[dict[str, str]]:
        """按标准化用户名做 KMP 子串匹配，优先返回完全匹配。"""
        pattern = query.strip().casefold()
        if not pattern:
            return []

        # 一次构建前缀表，供所有用户名匹配复用。
        prefix = [0] * len(pattern)
        matched = 0
        for index in range(1, len(pattern)):
            while matched and pattern[index] != pattern[matched]:
                matched = prefix[matched - 1]
            if pattern[index] == pattern[matched]:
                matched += 1
            prefix[index] = matched

        def match_rank(username: str) -> int:
            username = username.strip().casefold()
            if username == pattern:
                return EXACT_MATCH
            matched = 0
            for char in username:
                while matched and char != pattern[matched]:
                    matched = prefix[matched - 1]
                if char == pattern[matched]:
                    matched += 1
                    if matched == len(pattern):
                        return SUBSTRING_MATCH
            return NO_MATCH

        with closing(sqlite3.connect(self.registry)) as db:
            db.create_function('match_rank', 1, match_rank, deterministic=True)
            rows = db.execute('''
                SELECT id, username, match_rank(username) AS rank
                FROM accounts WHERE rank > ?
                ORDER BY rank DESC, username, id
                LIMIT ? OFFSET ?
            ''', (NO_MATCH, limit, offset))
            return [{'user_id': user_id, 'username': username} for user_id, username, _ in rows]

    def get_user(self, user_id: str) -> dict[str, str] | None:
        """按稳定用户 ID 读取公开账号资料。"""
        with closing(sqlite3.connect(self.registry)) as db:
            row = db.execute('SELECT username FROM accounts WHERE id = ?', (user_id,)).fetchone()
        return {'user_id': user_id, 'username': row[0]} if row else None

    def reset_password(self, credentials):
        """按唯一注册邮箱更新密码，并在同一事务撤销该账号全部会话。"""
        salt = token_hex(16)
        password_hash = self._password(credentials.password, salt)
        with closing(sqlite3.connect(self.registry)) as db, db:
            row = db.execute('SELECT id FROM accounts WHERE email = ?', (credentials.email,)).fetchone()
            if row is None:
                raise ValueError('验证码无效或已失效')
            db.execute('UPDATE accounts SET salt = ?, password_hash = ? WHERE id = ?',
                       (salt, password_hash, row[0]))
            db.execute('DELETE FROM sessions WHERE account_id = ?', (row[0],))

    def login(self, credentials):
        """核对用户名和密码后签发新会话，其他设备的会话保持独立。"""
        with closing(sqlite3.connect(self.registry)) as db, db:
            row=db.execute('SELECT id, salt, password_hash FROM accounts WHERE username = ?',
                           (credentials.username,)).fetchone()
            candidate=self._password(credentials.password,row[1] if row else '0' * 32)
            if row is None or not compare_digest(candidate,row[2]):
                raise ValueError('用户名或密码不正确')
            db.execute('BEGIN IMMEDIATE')
            current=db.execute('SELECT salt FROM accounts WHERE id = ?', (row[0],)).fetchone()
            if current is None or current[0] != row[1]:
                raise ValueError('用户名或密码不正确')
            return self._session(db,row[0],credentials.username)

    def logout(self, token):
        """撤销当前浏览器的会话，不影响同账号其他设备。"""
        if token:
            with closing(sqlite3.connect(self.registry)) as db, db:
                db.execute('DELETE FROM sessions WHERE token_hash = ?',
                           (sha256(token.encode()).hexdigest(),))

    def resolve(self, token):
        """从有效会话解析稳定的用户 ID。"""
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{64}', token):
            return None
        with closing(sqlite3.connect(self.registry)) as db:
            row = db.execute('''SELECT a.id, a.username, s.expires_at FROM sessions s
                JOIN accounts a ON a.id = s.account_id
                WHERE s.token_hash = ? AND s.expires_at > ?''',
                (sha256(token.encode()).hexdigest(), time())).fetchone()
        if row is None:
            return None
        account_id, username, expires_at = row
        return {'user_id': account_id, 'username': username, 'expires_at': expires_at}
