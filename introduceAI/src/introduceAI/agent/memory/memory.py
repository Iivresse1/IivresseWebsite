import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agent.observability import observed_span, record_llm_usage


PreferenceKey=Literal["language","answer_style","preferred_name"]


class Memory_Eligibility(BaseModel):

    """判断用户的原话中的明确长期偏好或约定"""

    eligible:bool


class Candidate_Memory(BaseModel):

    """候选记忆"""

    key:PreferenceKey
    value:str=Field(min_length=1,max_length=200)
    source_index:int = Field(ge=1)


class Memory_Batch(BaseModel):

    """返回批量的候选记忆目录"""

    items:list[Candidate_Memory]


class Memory:

    """主类：管理生效的偏好和提炼的候选记忆"""

    def __init__(self,db_path:Path,model,eligible_turns:int)->None:
        """创建记忆表，配置合格轮次的阈值"""

        self._db_path=db_path
        self._eligible_turns=eligible_turns
        self._model=model
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS preferences (
                    user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                    PRIMARY KEY(user_id,key)
                );
                CREATE TABLE IF NOT EXISTS memory_turn (
                    user_id TEXT NOT NULL, thread_id TEXT NOT NULL, turn_id TEXT NOT NULL,
                    text TEXT NOT NULL, processed INTEGER NOT NULL,
                    PRIMARY KEY(user_id,thread_id,turn_id)
                );
                CREATE TABLE IF NOT EXISTS candidate_memory (
                    user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                    thread_id TEXT NOT NULL, turn_id TEXT NOT NULL,
                    PRIMARY KEY(user_id,key,value)
                );
            """)

    def read(self,user_id:str)->dict[str,str]:
        """读取已生效的偏好"""

        with observed_span("db.memory_read"),closing(sqlite3.connect(self._db_path)) as conn:
            rows=conn.execute(
                "SELECT key,value FROM preferences WHERE user_id=? ORDER BY key",
                (user_id,),
            ).fetchall()

            return dict(rows)

    def save(self,user_id:str,key:PreferenceKey,value:str)->None:
        """保存用户明确设置的单项偏好。"""

        with observed_span("db.memory_write"), closing(sqlite3.connect(self._db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO preferences(user_id,key,value) VALUES(?,?,?) "
                "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value",
                (user_id,key,value),
            )

    def process_turn(self,user_id:str,thread_id:str,turn_id:str,text:str,*,model=None)->None:
        """登记通过复核的轮次，达阈值后批量提炼并保存候选。"""

        model=self._model if model is None else model
        with observed_span("memory.process") as span, closing(sqlite3.connect(self._db_path)) as conn:
            with observed_span("db.memory_read"):
                recorded=conn.execute(
                    "SELECT 1 FROM memory_turn WHERE user_id=? AND thread_id=? AND turn_id=?",
                    (user_id,thread_id,turn_id),
                ).fetchone()
            if recorded is None:
                decision=self._ask(
                    "memory.eligibility",
                    model.with_structured_output(Memory_Eligibility,method="function_calling",include_raw=True),
                    "判断原话是否明确表达跨会话的称呼、语言或回复风格偏好。"
                    "当前任务的临时指令、资料问答、测试词和模型推测都不合格。",
                    text,
                )
                if decision.eligible:
                    with observed_span("db.memory_write"), conn:
                        conn.execute(
                            "INSERT OR IGNORE INTO memory_turn VALUES (?,?,?,?,0)",
                            (user_id,thread_id,turn_id,text),
                        )
            with observed_span("db.memory_read"):
                pending=conn.execute(
                    "SELECT thread_id,turn_id,text FROM memory_turn "
                    "WHERE user_id=? AND processed=0 ORDER BY rowid LIMIT ?",
                    (user_id,self._eligible_turns),
                ).fetchall()
            span.set_attribute("memory.pending_count",len(pending))
            if len(pending) < self._eligible_turns:
                return

            res=self._ask(
                "memory.extract",
                model.with_structured_output(Memory_Batch,method="function_calling",include_raw=True),
                "从用户原话提炼跨会话的偏好。只输出明确表达的条目。"
                "键使用 language、answer_style 或 preferred_name，source_index 从 1 开始。"
                "同一键被明确更正时，保留批次中最新的偏好。",
                {index:row[2] for index,row in enumerate(pending,start=1)},
            )
            if any(item.source_index > len(pending) for item in res.items):
                raise ValueError("候选记忆的原话编号超出本批范围")
            with observed_span("db.memory_write"), conn:
                for item in res.items:
                    source_thread,source_turn,_=pending[item.source_index-1]
                    conn.execute(
                        "INSERT INTO candidate_memory VALUES (?,?,?,?,?) "
                        "ON CONFLICT(user_id,key,value) DO NOTHING",
                        (user_id,item.key,item.value,source_thread,source_turn),
                    )
                conn.executemany(
                    "UPDATE memory_turn SET text='', processed=1 WHERE user_id=? AND thread_id=? AND turn_id=?",
                    [(user_id,source_thread,source_turn) for source_thread,source_turn,_ in pending],
                )
            span.set_attribute("memory.candidate_count",len(res.items))

    def _ask(self,role:str,chain,instructions:str,payload):
        """调用结构化输出模型并记录实际的 token 用量。"""

        with observed_span("llm.call",attributes={"role":role}) as span:
            res=chain.invoke([
                SystemMessage(content=instructions),
                HumanMessage(content=json.dumps(payload,ensure_ascii=False)),
            ])
            record_llm_usage(span,role,res["raw"])
            if res["parsing_error"] is not None:
                raise res["parsing_error"]
            return res["parsed"]
