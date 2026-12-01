import asyncio
import json
import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Annotated
from uuid import UUID, uuid4

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openai import OpenAIEmbeddings
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field, StringConstraints, model_validator

from agent.graph.todo_confirmation import (
    TODO_ALREADY_HANDLED,
    TodoConfirmation,
    TodoDecision,
    build_todo_workflow,
    pending_todo_confirmation,
    resume_todo_confirmation,
    todo_config,
)
from agent.graph.workflow import build_workflow
from agent.core.llm import FreePoolChatOpenAI, create_model
from agent.free_model_pool import FreeModelPool, FreePoolUnavailable
from agent.memory.memory import Memory, PreferenceKey
from agent.observability import configure_telemetry, observed_span, observed_turn
from agent.RAG.knowledege import KnowledgeBase
from service.assistant_settings import AssistantSettings, account_model, pin_public_request
from service.assistant_settings import router as assistant_settings_router
from service.auth.accounts import Auth
from service.auth.email_send import EmailSend
from service.auth.email_verify import EmailVerify
from service.todo.routes import router as todo_router
from service.auth.routes import UserId
from service.auth.routes import router as auth_router
from service.todo.todos import Todos
from tools.project_search_tool import create_knowledge_search
from tools.web_search_tools import create_web_search


PROJECT_ROOT=Path(__file__).resolve().parents[1]
logger=logging.getLogger(__name__)
ChatModelID=Annotated[str,StringConstraints(strip_whitespace=True,max_length=200)]
MessageText=Annotated[str,StringConstraints(strip_whitespace=True,max_length=4000)]
ChatImage=Annotated[str,StringConstraints(max_length=5_592_431,pattern=r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$")]
PreferenceValue=Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=500)]



class ChatInput(BaseModel):
    """定义一轮对话请求。"""

    message:MessageText=""
    thread_id:UUID|None=None
    model:ChatModelID|None=None
    image:ChatImage|None=None

    todo_decision:TodoDecision|None=None

    @model_validator(mode="after")
    def require_content(self):
        if self.todo_decision is not None:
            if self.thread_id is None or self.message or self.image is not None:
                raise ValueError("待办确认需要会话标识，且不能附带新消息")
            return self
        if "message" not in self.model_fields_set or (not self.message and self.image is None):
            raise ValueError("请输入消息或添加图片")
        return self


class ChatOutput(BaseModel):
    """定义对话答复及其追踪标识。"""

    answer:str
    thread_id:UUID
    trace_id:str
    todo_confirmation:TodoConfirmation|None=None
    todo_created:bool|None=None
    model:ChatModelID|None=None


class ChatThreadUpdate(BaseModel):
    """设置会话的归档状态。"""

    archived:bool|None=None
    model:ChatModelID|None=None


class MemoryInput(BaseModel):
    """定义用户明确设置的一项偏好。"""

    key:PreferenceKey
    value:PreferenceValue


class ObservedSqliteSaver(SqliteSaver):
    """给 SQLite 会话读写添加 DB span。"""

    @contextmanager
    def cursor(self,transaction:bool=True):
        """记录检查点数据库操作及其事务。"""
        with observed_span("db.checkpoint",attributes={"db.system.name":"sqlite"}):
            with super().cursor(transaction=transaction) as cursor:
                yield cursor



def sync_knowledge(knowledge:KnowledgeBase,stop:Event,interval:float)->None:
    """启动后立即扫描资料，随后按间隔自动同步。"""
    while not stop.is_set():
        try:
            knowledge.sync()
        except Exception:
            logger.warning("公开资料同步失败，请查看 rag.sync span")
        stop.wait(interval)


@asynccontextmanager
async def lifespan(app:FastAPI):
    """组装后端依赖并在进程关闭时释放资源。"""
    load_dotenv(PROJECT_ROOT/".env")
    
    data_dir=PROJECT_ROOT/os.environ.get("INTRODUCEAI_DATA_DIR","data")
    data_dir.mkdir(parents=True,exist_ok=True)
    app.state.auth=Auth(data_dir/"accounts.sqlite")
    app.state.assistant_settings=AssistantSettings(data_dir/"accounts.sqlite")
    app.state.email_verify=EmailVerify(EmailSend())
    app.state.todos=Todos(data_dir/"todos.sqlite")
    knowledge_dir=PROJECT_ROOT/os.environ.get("INTRODUCEAI_KNOWLEDGE_DIR","knowledge")
    scan_interval=float(os.environ.get("INTRODUCEAI_KNOWLEDGE_SCAN_SECONDS","30"))
    hyde_threshold=float(os.environ.get("INTRODUCEAI_HYDE_THRESHOLD","0.70"))
    if not 0 < scan_interval <= 3600 or not -1 <= hyde_threshold <= 1:
        raise ValueError("请检查扫描间隔和 HyDE 门槛配置")

    tracer_provider,meter_provider=configure_telemetry()
    model=None
    separate_pool=None
    try:
        model=create_model()
        embeddings=OpenAIEmbeddings(
            model=os.environ["OPENAI_EMBEDDING_MODEL"],
            base_url=os.environ["OPENAI_EMBEDDING_BASE_URL"],
            api_key=os.environ["OPENAI_EMBEDDING_API_KEY"],
            request_timeout=20,
            max_retries=1,
            check_embedding_ctx_length=False,
            chunk_size=20,
        )
        knowledge=KnowledgeBase(knowledge_dir,embeddings,model,hyde_threshold)
        memory=Memory(data_dir/"memory.sqlite")
        project_search=create_knowledge_search(knowledge)
        tools=[project_search]
        tavily_key=os.environ.get("TAVILY_API_KEY","").strip()
        app.state.tavily_key=tavily_key
        app.state.default_model_source="free_pool" if isinstance(model,FreePoolChatOpenAI) else "server"
        app.state.default_model=model
        if not isinstance(model,FreePoolChatOpenAI):
            separate_pool=FreeModelPool.from_environment()
        app.state.free_pool=model.pool if isinstance(model,FreePoolChatOpenAI) else separate_pool
        app.state.knowledge=knowledge
        if tavily_key:
            tools.append(create_web_search(tavily_key))

        with ObservedSqliteSaver.from_conn_string(str(data_dir/"checkpoints.sqlite")) as checkpointer:
            checkpointer.setup()
            with checkpointer.cursor() as cursor:
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS chat_threads (
                        thread_id TEXT PRIMARY KEY,
                        title TEXT,
                        archived INTEGER,
                        model TEXT NOT NULL DEFAULT ''
                    )
                """)
                cursor.execute("PRAGMA table_info(chat_threads)")
                if not any(row[1] == "model" for row in cursor.fetchall()):
                    cursor.execute("ALTER TABLE chat_threads ADD COLUMN model TEXT NOT NULL DEFAULT ''")
            app.state.todo_workflow=build_todo_workflow(checkpointer,app.state.todos)
            app.state.workflow=build_workflow(
                tools=tools,
                research_tool_names=[tool.name for tool in tools],
                checkpointer=checkpointer,
                memory=memory,
                model=model,
                todo_workflow=app.state.todo_workflow,
            )
            app.state.memory=memory
            app.state.checkpointer=checkpointer
            app.state.turn_lock=Lock()
            app.state.active_threads=set()
            stop=Event()
            worker=Thread(target=sync_knowledge,args=(knowledge,stop,scan_interval))
            worker.start()
            try:
                yield
            finally:
                stop.set()
                worker.join()
    finally:
        if isinstance(model,FreePoolChatOpenAI):
            await model.aclose()
        if separate_pool is not None:
            separate_pool.close()
        meter_provider.shutdown()
        tracer_provider.shutdown()


app=FastAPI(lifespan=lifespan)
app.include_router(auth_router)
app.include_router(todo_router)
app.include_router(assistant_settings_router)


@app.middleware("http")
async def private_responses(request:Request,call_next):
    """禁止共享缓存保存账号和私有业务响应。"""
    res=await call_next(request)
    if request.url.path.startswith("/api/"):
        res.headers["Cache-Control"]="no-store"
    return res


@app.exception_handler(RequestValidationError)
async def invalid_input(request:Request,error:RequestValidationError):
    """认证和聊天校验失败时只返回字段位置、消息和错误类型。"""
    if request.url.path.startswith("/api/auth/") or request.url.path in {
        "/api/chat","/api/chat/stream","/api/assistant/settings",
    }:
        detail=[{key:item[key] for key in ("loc","msg","type")} for item in error.errors()]
        return JSONResponse(status_code=422,content={"detail":detail})
    return await request_validation_exception_handler(request,error)


@contextmanager
def chat_model(app_state,settings,selected_model=""):
    """为本轮选择会话模型或账号模型并管理它的 HTTP 客户端。"""
    name,base_url,api_key,_=settings
    if not selected_model and not name:
        yield app_state.default_model
        return
    if selected_model:
        if app_state.free_pool is None:
            raise HTTPException(400,"模型不在可用列表中")
        try:
            model=app_state.free_pool.selected_model(selected_model)
        except FreePoolUnavailable:
            raise HTTPException(400,"模型不在可用列表中") from None
        try:
            yield model
        finally:
            if isinstance(model,FreePoolChatOpenAI):
                model.root_client.close()
        return
    with httpx.Client(trust_env=False,event_hooks={"request":[pin_public_request]}) as client:
        yield account_model(name,base_url,api_key,client)


def chat_workflow(app_state,settings,model,selected_model=""):
    """在现有检查点上应用会话或账号的模型和搜索配置。"""
    name,_,_,tavily_key=settings
    if not selected_model and not name and not tavily_key:
        return app_state.workflow
    tools=[create_knowledge_search(app_state.knowledge,model=model)]
    key=tavily_key or app_state.tavily_key
    if key:
        tools.append(create_web_search(key))
    return build_workflow(
        tools=tools,
        research_tool_names=[tool.name for tool in tools],
        checkpointer=app_state.checkpointer,
        memory=app_state.memory,
        model=model,
        todo_workflow=app_state.todo_workflow,
    )


def chat_catalog(app_state,settings):
    """返回账号默认模型和免费池可用模型。"""
    name,_,_,_=settings
    return {
        "custom_model":name or (getattr(app_state.default_model,"model_name","") if app_state.default_model_source == "server" else ""),
        "pool_current":app_state.free_pool.current_model() if app_state.free_pool else "",
        "models":app_state.free_pool.available_models() if app_state.free_pool else [],
    }


def read_chat_model(app_state,thread_key:str)->str:
    """读取当前账号会话已保存的模型。"""
    with app_state.checkpointer.cursor() as cursor:
        row=cursor.execute("SELECT model FROM chat_threads WHERE thread_id=?",(thread_key,)).fetchone()
    return row[0] if row else ""


def save_chat_model(app_state,thread_key:str,model:str)->None:
    """保存当前账号会话的模型选择。"""
    with app_state.checkpointer.cursor() as cursor:
        cursor.execute("""
            INSERT INTO chat_threads(thread_id,model) VALUES(?,?)
            ON CONFLICT(thread_id) DO UPDATE SET model=excluded.model
        """,(thread_key,model))


def compact_for_model_change(app_state,user_id:str,thread_key:str,thread_id:str,model_name:str,settings)->None:
    """用旧模型压缩当前会话。"""
    state=app_state.workflow.get_state({"configurable":{"thread_id":thread_key}})
    messages=state.values.get("messages",[])
    if not messages:
        return
    with chat_model(app_state,settings,model_name) as model:
        app_state.memory.compact_thread_summary(
            user_id,str(thread_id),messages,model=model,
        )


def change_chat_model(app_state,user_id:str,thread_key:str,thread_id:UUID,saved_model:str,selected_model:str,settings)->None:
    if pending_todo_confirmation(app_state.todo_workflow,thread_key) is not None:
        raise HTTPException(409,"请先处理本会话中待确认的待办。")
    try:
        compact_for_model_change(app_state,user_id,thread_key,str(thread_id),saved_model,settings)
    except Exception as error:
        raise HTTPException(500,"压缩上下文失败，已保留原模型。") from error
    save_chat_model(app_state,thread_key,selected_model)


def chat_user_id(user_id:UserId,x_chat_account:Annotated[str|None,Header()]=None)->str:
    """确保浏览器页面使用的账号与当前登录 Cookie 一致。"""
    if x_chat_account is not None and x_chat_account != user_id:
        raise HTTPException(401,"登录账号已切换，请刷新页面。")
    return user_id


ChatUserId=Annotated[str,Depends(chat_user_id)]


@app.get("/api/chat/models")
def list_chat_models(request:Request,user_id:ChatUserId)->dict:
    """读取会话模型选择目录。"""
    return chat_catalog(request.app.state,request.app.state.assistant_settings.read(user_id))


@app.post("/api/chat",response_model=ChatOutput,response_model_exclude_unset=True)
def chat(body:ChatInput,request:Request,user_id:ChatUserId)->ChatOutput:
    """恢复会话，加载用户偏好并执行一轮查询。"""
    thread_id=body.thread_id or uuid4()
    return run_chat(body,request,user_id,thread_id)


@contextmanager
def claim_chat_thread(app_state,thread_key:str):
    """只阻止对同一个会话的并发写入。"""
    with app_state.turn_lock:
        if thread_key in app_state.active_threads:
            raise HTTPException(409,detail={"message":"该会话正在回复，请稍后再试。"})
        app_state.active_threads.add(thread_key)
    try:
        yield
    finally:
        with app_state.turn_lock:
            app_state.active_threads.remove(thread_key)


def todo_thread_config(thread_key: str) -> dict:
    """构造聊天主会话配置，供待办确认流程复用。"""
    return {"configurable": {"thread_id": thread_key}}


def chat_title(messages)->str:
    """从首条用户消息生成会话列表标题。"""
    first=next((item for item in messages if isinstance(item,HumanMessage)),None)
    return " ".join(first.text.split())[:80] if first is not None else "会话"


def save_chat_title(app_state, thread_key: str, messages) -> None:
    with app_state.checkpointer.cursor() as cursor:
        cursor.execute("""
            INSERT INTO chat_threads(thread_id,title) VALUES(?,?)
            ON CONFLICT(thread_id) DO UPDATE SET title=excluded.title
            WHERE chat_threads.title IS NULL
        """, (thread_key, chat_title(messages)))


def save_todo_chat_messages(app_state, config: dict, messages: list) -> None:
    # Append to ordinary conversation history without scheduling any model nodes.
    app_state.workflow.update_state(config, {"messages": messages}, as_node="process_memory")
    if isinstance(messages[0], HumanMessage):
        history = app_state.workflow.get_state(config).values["messages"]
        save_chat_title(app_state, config["configurable"]["thread_id"], history)


def missing_todo_intake(app_state, thread_key: str, history: list) -> list:
    state = app_state.todo_workflow.get_state(todo_config(thread_key))
    message = state.values.get("intake_message")
    if message is not None and not any(entry.id == message.id for entry in history):
        return [message]
    return []


def handle_todo_decision(app_state, user_id: str, config: dict, decision: TodoDecision) -> dict:
    thread_key = config["configurable"]["thread_id"]
    history = app_state.workflow.get_state(config).values.get("messages", [])
    if any(message.id == decision.request_id for message in history):
        raise HTTPException(409, detail={"message": TODO_ALREADY_HANDLED})
    try:
        todo = resume_todo_confirmation(app_state.todo_workflow, thread_key, user_id, decision)
    except ValueError as error:
        raise HTTPException(409, detail={"message": TODO_ALREADY_HANDLED}) from error
    created = decision.decision == "approve"
    answer = f"已创建待办：{todo.title}" if created else "已取消创建待办。"
    messages = missing_todo_intake(app_state, thread_key, history)
    save_todo_chat_messages(app_state, config, [*messages, AIMessage(content=answer, id=decision.request_id)])
    return {"answer": answer, "todo_created": True} if created else {"answer": answer}


def run_chat(body:ChatInput,request:Request,user_id:str,thread_id:UUID,*,stream_chunks:list[str]|None=None,activity:Callable[[dict],None]|None=None,reply_delta:Callable[[str],None]|None=None)->ChatOutput:
    """执行带有会话隔离和追踪的一轮对话。"""
    thread_key=json.dumps([user_id,str(thread_id)],ensure_ascii=False)
    content=body.message
    if body.image:
        content=[
            {"type":"text","text":body.message or "请描述这张图片。"},
            {"type":"image_url","image_url":{"url":body.image}},
        ]
    with observed_turn() as span:
        trace_id=f"{span.get_span_context().trace_id:032x}"
        try:
            app_state=request.app.state
            config={"configurable":{"thread_id":thread_key}}
            with claim_chat_thread(app_state,thread_key):
                if body.todo_decision is not None:
                    result=handle_todo_decision(app_state,user_id,config,body.todo_decision)
                    return ChatOutput(thread_id=thread_id,trace_id=trace_id,**result)

                message=HumanMessage(content=content,id=str(uuid4()))
                settings=app_state.assistant_settings.read(user_id)
                saved_model=read_chat_model(app_state,thread_key)
                selected_model=saved_model if body.model is None else body.model
                with chat_model(app_state,settings,selected_model) as model:
                    if saved_model != selected_model:
                        change_chat_model(app_state,user_id,thread_key,thread_id,saved_model,selected_model,settings)
                    workflow=chat_workflow(app_state,settings,model,selected_model)
                    context={"user_id":user_id,"thread_id":str(thread_id)}
                    if stream_chunks is not None:
                        context["stream_chunks"]=stream_chunks
                    if activity is not None:
                        records={}

                        def record(event:dict)->None:
                            """保存工具的最新状态并转发真实活动。"""
                            records[event["id"]]={**records.get(event["id"],{}),**event}
                            activity(event)

                        context["activity"]=record
                        context["activity_records"]=records
                    if reply_delta is not None:
                        context["reply_delta"]=reply_delta
                    res=workflow.invoke({"messages":[message]},config=config,context=context,durability="sync")
                    if res.get("todo_confirmation_blocked"):
                        raise HTTPException(409,detail={"message":"请先处理本会话中待确认的待办。"})
                    save_chat_title(app_state,thread_key,res["messages"])
            pending=res.get("todo_confirmation")
            return ChatOutput(
                answer="" if pending else res["messages"][-1].text,
                thread_id=thread_id,trace_id=trace_id,todo_confirmation=pending,
                model=selected_model,
            )
        except HTTPException:
            raise
        except FreePoolUnavailable as error:
            raise HTTPException(503,detail={"message":str(error),"trace_id":trace_id}) from None
        except Exception as error:
            raise HTTPException(
                status_code=500,
                detail={"message":"本轮执行失败","trace_id":trace_id},
            ) from error


@app.post("/api/chat/stream")
def stream_chat(body:ChatInput,request:Request,user_id:ChatUserId)->StreamingResponse:
    """通过 NDJSON 实时发送执行活动和经复核的回复。"""
    thread_id=body.thread_id or uuid4()

    # An explicit decision has no model stream. Resolve conflicts before sending HTTP 200.
    decision_result=run_chat(body,request,user_id,thread_id) if body.todo_decision else None

    async def events():
        """从队列发送本轮的执行活动、回复增量和结束事件。"""
        loop=asyncio.get_running_loop()
        queue:asyncio.Queue=asyncio.Queue()
        connected=Event()
        connected.set()

        def publish(event:dict|None)->None:
            """从工作线程将事件送回当前请求的事件循环。"""
            if connected.is_set():
                loop.call_soon_threadsafe(queue.put_nowait,event)

        def run()->None:
            """执行一轮聊天，并在工作流结束后发送最终回复。"""
            chunks:list[str]=[]
            sent_delta=False

            def reply_delta(text:str)->None:
                """在直接回复生成时立即推送正文增量。"""
                nonlocal sent_delta
                sent_delta=True
                publish({"type":"delta","text":text})

            try:
                res=decision_result or run_chat(
                    body,request,user_id,thread_id,stream_chunks=chunks,
                    activity=lambda event: publish({"type":"activity",**event}),
                    reply_delta=reply_delta,
                )
                if res.todo_confirmation is not None:
                    publish({
                        "type":"todo_confirmation",
                        "thread_id":str(res.thread_id),
                        **res.todo_confirmation.model_dump(),
                    })
                    return
                if not sent_delta:
                    for text in chunks if "".join(chunks) == res.answer else [res.answer]:
                        reply_delta(text)
                terminal={"type":"done","trace_id":res.trace_id,"model":res.model or ""}
                if res.todo_created:
                    terminal["todo_created"]=True
                publish(terminal)
            except HTTPException as error:
                publish({"type":"error",**error.detail})
            finally:
                publish(None)

        yield json.dumps({"type":"start","thread_id":str(thread_id)})+"\n"
        worker=loop.run_in_executor(None,run)
        try:
            while True:
                try:
                    event=await asyncio.wait_for(queue.get(),timeout=10)
                except TimeoutError:
                    event={"type":"heartbeat"}
                if event is None:
                    break
                yield json.dumps(event,ensure_ascii=False)+"\n"
            await worker
        finally:
            connected.clear()

    return StreamingResponse(events(),media_type="application/x-ndjson",headers={"X-Accel-Buffering":"no"})


@app.get("/api/chat")
def list_chat_threads(request:Request,user_id:ChatUserId)->list[dict]:
    """列出当前账号的会话，并从旧检查点补齐历史标题。"""
    app_state=request.app.state
    prefix=json.dumps([user_id],ensure_ascii=False)[:-1]+', "'
    with app_state.checkpointer.cursor() as cursor:
        rows=cursor.execute("""
            SELECT checkpoints.thread_id, chat_threads.title, chat_threads.archived, chat_threads.model
            FROM checkpoints LEFT JOIN chat_threads USING(thread_id)
            WHERE checkpoints.thread_id >= ? AND checkpoints.thread_id < ?
              AND checkpoints.checkpoint_ns = ''
            GROUP BY checkpoints.thread_id
            ORDER BY MAX(checkpoints.checkpoint_id) DESC
        """,(prefix,prefix[:-1]+"#")).fetchall()
    threads=[]
    for key,title,archived,model in rows:
        if title is None:
            state=app_state.workflow.get_state({"configurable":{"thread_id":key}})
            messages=state.values.get("messages",[])
            if not messages:
                continue
            title=chat_title(messages)
        threads.append({
            "id":json.loads(key)[1],"title":title,
            "archived":None if archived is None else bool(archived),"model":model,
        })
    return threads


@app.patch("/api/chat/{thread_id}",status_code=204)
def archive_chat_thread(thread_id:UUID,body:ChatThreadUpdate,request:Request,user_id:ChatUserId)->Response:
    """更新当前账号所属会话的归档状态或模型。"""
    if (body.archived is None) == (body.model is None):
        raise HTTPException(422,"请指定归档状态或模型。")
    app_state=request.app.state
    thread_key=json.dumps([user_id,str(thread_id)],ensure_ascii=False)
    if body.model is not None:
        with claim_chat_thread(app_state,thread_key):
            with app_state.checkpointer.cursor() as cursor:
                exists=cursor.execute(
                    "SELECT 1 FROM checkpoints WHERE thread_id=? AND checkpoint_ns='' LIMIT 1",(thread_key,),
                ).fetchone()
            if not exists:
                raise HTTPException(404,"会话不存在")
            saved_model=read_chat_model(app_state,thread_key)
            if saved_model != body.model:
                settings=app_state.assistant_settings.read(user_id)
                with chat_model(app_state,settings,body.model):
                    change_chat_model(app_state,user_id,thread_key,thread_id,saved_model,body.model,settings)
    else:
        with app_state.checkpointer.cursor() as cursor:
            cursor.execute("""
                INSERT INTO chat_threads(thread_id,archived)
                SELECT thread_id, ? FROM checkpoints WHERE thread_id=? AND checkpoint_ns='' LIMIT 1
                ON CONFLICT(thread_id) DO UPDATE SET archived=excluded.archived
            """,(body.archived,thread_key))
            if cursor.rowcount == 0:
                raise HTTPException(404,"会话不存在")
    return Response(status_code=204)


@app.get("/api/chat/{thread_id}/todo-confirmation")
def get_todo_confirmation(thread_id:UUID,request:Request,user_id:ChatUserId)->TodoConfirmation|None:
    thread_key=json.dumps([user_id,str(thread_id)],ensure_ascii=False)
    app_state=request.app.state
    with claim_chat_thread(app_state,thread_key):
        pending=pending_todo_confirmation(app_state.todo_workflow,thread_key)
        if pending is not None:
            config=todo_thread_config(thread_key)
            history=app_state.workflow.get_state(config).values.get("messages",[])
            messages=missing_todo_intake(app_state,thread_key,history)
            if messages:
                save_todo_chat_messages(app_state,config,messages)
        return pending


@app.get("/api/chat/{thread_id}")
def chat_history(thread_id:UUID,request:Request,user_id:ChatUserId)->list[dict]:
    """读取当前用户指定会话中的用户消息和已保存回复。"""
    thread_key=json.dumps([user_id,str(thread_id)],ensure_ascii=False)
    state=request.app.state.workflow.get_state({"configurable":{"thread_id":thread_key}})
    history=[]
    for message in state.values.get("messages",[]):
        if not isinstance(message,(HumanMessage,AIMessage)):
            continue
        item={"role":"user" if isinstance(message,HumanMessage) else "assistant","text":message.text}
        if isinstance(message,AIMessage) and message.additional_kwargs.get("tool_activity"):
            item["activity"]=message.additional_kwargs["tool_activity"]
        if isinstance(message,HumanMessage) and isinstance(message.content,list):
            for block in message.content:
                if isinstance(block,dict) and block.get("type") == "image_url":
                    item["image"]=block["image_url"]["url"]
                    break
        history.append(item)
    return history


@app.delete("/api/chat/{thread_id}",status_code=204)
def delete_chat_thread(thread_id:UUID,request:Request,user_id:ChatUserId)->Response:
    """删除当前用户指定会话的历史记录。"""
    thread_key=json.dumps([user_id,str(thread_id)],ensure_ascii=False)
    with claim_chat_thread(request.app.state,thread_key):
        request.app.state.checkpointer.delete_thread(todo_config(thread_key)["configurable"]["thread_id"])
        request.app.state.checkpointer.delete_thread(thread_key)
        request.app.state.memory.delete_thread_summary(user_id,str(thread_id))
        with request.app.state.checkpointer.cursor() as cursor:
            cursor.execute("DELETE FROM chat_threads WHERE thread_id=?",(thread_key,))
    return Response(status_code=204)


@app.get("/api/memory")
def read_memory(request:Request,user_id:UserId)->dict[str,str]:
    """返回当前用户已保存的偏好。"""
    return request.app.state.memory.read(user_id)


@app.put("/api/memory")
def save_memory(body:MemoryInput,request:Request,user_id:UserId)->dict[str,str]:
    """按用户的明确请求保存一项偏好。"""
    request.app.state.memory.save(user_id,body.key,body.value)
    return {"key":body.key,"status":"saved"}
