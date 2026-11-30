import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, StringConstraints

from agent.observability import observed_span


TIMEZONE=ZoneInfo("Asia/Shanghai")



Title=Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=400)]
DateText=Annotated[str,StringConstraints(min_length=1,max_length=40)]


class TodoFields(BaseModel):
    """定义待办接口和聊天共用的可选日期、计划时段和截止时间。"""

    model_config=ConfigDict(extra="forbid")
    date:DateText|None=None
    start:DateText|None=None
    end:DateText|None=None
    deadline:DateText|None=None


class TodoPreview(TodoFields):
    """定义待确认的待办标题和时间安排。"""
    title:Title


class TodoCreate(TodoPreview):
    """定义新增待办的输入，默认标记为未完成。"""
    done:bool=False


def parse_time(value:str)->datetime:
    """将计划钟点和截止钟点统一转换为北京时间。"""
    if "T" not in value and " " not in value:
        raise ValueError("钟点需要完整日期时间")
    res=datetime.fromisoformat(value)
    return res.replace(tzinfo=TIMEZONE) if res.tzinfo is None else res.astimezone(TIMEZONE)


def validate_date(value:str)->str:
    """校验日期为 YYYY-MM-DD。"""
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期必须为 YYYY-MM-DD")
    return value


def validate_todo(todo:dict)->None:
    """沿用 planApp 的待办日期、计划时段和截止时间约束。"""
    if todo["date"] is not None:
        validate_date(todo["date"])
    for key in ("start","end"):
        if todo[key] is not None:
            todo[key]=parse_time(todo[key]).isoformat()
    if todo["end"] and not todo["start"]:
        raise ValueError("结束时间需要同时指定开始时间")
    if todo["end"] and parse_time(todo["end"]) <= parse_time(todo["start"]):
        raise ValueError("结束时间必须晚于开始时间")
    if todo["start"]:
        planned_day=parse_time(todo["start"]).date().isoformat()
        if todo["date"] and todo["date"] != planned_day:
            raise ValueError("待办日期必须与计划开始日期一致")
        todo["date"]=planned_day
    deadline=todo["deadline"]
    if deadline is not None:
        todo["deadline"]=validate_date(deadline) if len(deadline) == 10 else parse_time(deadline).isoformat()


def last_day(todo:dict)->str|None:
    """获取事项覆盖的最后一天，午夜结束时不占用次日。"""
    if not todo["end"]:
        return todo["date"]
    end=parse_time(todo["end"])
    day=end.date()-timedelta(days=1) if end.time() == time() else end.date()
    return day.isoformat()


def overdue(todo:dict,at:datetime)->bool:
    """按 planApp 的截止时间和最后安排日期判断逾期。"""
    if todo["done"]:
        return False
    deadline=todo["deadline"]
    if deadline and len(deadline) > 10:
        return parse_time(deadline) < at
    day=deadline or last_day(todo)
    return day is not None and day < at.date().isoformat()


class Todos:
    """保存用户待办并生成今日视图。"""

    def __init__(self,db_path:Path)->None:
        """创建按用户隔离的待办表。"""
        self._db_path=db_path
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS todos ("
                "user_id TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(user_id,id))"
            )

            db.execute(
                "CREATE TABLE IF NOT EXISTS todo_creation_receipts ("
                "user_id TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(user_id,id))"
            )

    def today(self,user_id:str,at:datetime|None=None)->dict:
        """返回今日、未定日期和逾期三个列表。"""
        at=at.astimezone(TIMEZONE) if at is not None else datetime.now(TIMEZONE)
        day=at.date().isoformat()
        with observed_span("db.todo_list"), closing(sqlite3.connect(self._db_path)) as db:
            rows=db.execute("SELECT body FROM todos WHERE user_id=? ORDER BY rowid",(user_id,)).fetchall()
        todos=[json.loads(row[0]) for row in rows]
        return {
            "date":day,
            "todos":[todo for todo in todos if todo["date"] and todo["date"] <= day <= last_day(todo)],
            "unscheduled":[todo for todo in todos if todo["date"] is None],
            "overdue":[todo for todo in todos if overdue(todo,at)],
        }

    def create(self,user_id:str,fields:dict,*,operation_id:str|None=None)->dict:
        """校验待办，并在同一事务中保存待办及可选的操作回执。"""
        todo={**fields,"id":uuid4().hex}
        validate_todo(todo)
        body=json.dumps(todo)
        with observed_span("db.todo_write"), closing(sqlite3.connect(self._db_path)) as db, db:
            if operation_id is not None:
                claimed=db.execute(
                    "INSERT INTO todo_creation_receipts VALUES (?,?,?) ON CONFLICT(user_id,id) DO NOTHING",
                    (user_id,operation_id,body),
                )
                if claimed.rowcount == 0:
                    receipt=db.execute(
                        "SELECT body FROM todo_creation_receipts WHERE user_id=? AND id=?",
                        (user_id,operation_id),
                    ).fetchone()
                    return json.loads(receipt[0])
            db.execute("INSERT INTO todos VALUES (?,?,?)",(user_id,todo["id"],body))
        return todo

    def update(self,user_id:str,todo_id:str,fields:dict)->dict:
        """在同一事务中读取、校验并更新当前用户的待办。"""
        with observed_span("db.todo_write"), closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT body FROM todos WHERE user_id=? AND id=?",(user_id,todo_id)).fetchone()
            if row is None:
                raise KeyError(todo_id)
            todo=json.loads(row[0])
            if fields.get("start") and "date" not in fields:
                todo["date"]=None
            todo.update(fields)
            validate_todo(todo)
            db.execute("UPDATE todos SET body=? WHERE user_id=? AND id=?",(json.dumps(todo),user_id,todo_id))
            return todo

    def delete(self,user_id:str,todo_id:str)->None:
        """删除当前用户的待办并报告不存在的 ID。"""
        with observed_span("db.todo_write"), closing(sqlite3.connect(self._db_path)) as db, db:
            res=db.execute("DELETE FROM todos WHERE user_id=? AND id=?",(user_id,todo_id))
            if res.rowcount == 0:
                raise KeyError(todo_id)
