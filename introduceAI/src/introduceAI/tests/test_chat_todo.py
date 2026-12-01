"""Lightweight acceptance tests for creating a Todo from an authenticated chat."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from agent.core.react import React
from service import controller
from service.auth.accounts import Registration


CREATE_MESSAGE = "帮我加个待办，整理周报"
QUESTION = "怎么新增待办？"
PLAN = "我的计划是周五整理周报。"
ADD_PLAN = "把这个加成待办。"
SAVE_NOTE = "把周五整理周报保存到笔记"
EXECUTOR_REQUESTS = {"综合回答": "primary", "查证资料": "research", "并行分析": "parallel"}


class ChatModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "todo-acceptance"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        last = messages[-1]
        if isinstance(last, ToolMessage) and last.name == "notepad_tool":
            reply = AIMessage(content=last.text)
        elif last.text == SAVE_NOTE:
            reply = AIMessage(content="", tool_calls=[{
                "name": "notepad_tool", "id": "save-note",
                "args": {"action": "save", "title": "周报计划", "content": "周五整理周报"},
            }])
        else:
            reply = AIMessage(content="你可以在计划待办页面新增事项。")
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def with_structured_output(self, schema, *, include_raw=False, **kwargs):
        def respond(messages):
            if schema.__name__ == "Dispatch":
                text = messages[-1].text
                if text in (CREATE_MESSAGE, ADD_PLAN):
                    parsed = schema(executor="todo", todo_list="action")
                elif text == SAVE_NOTE:
                    parsed = schema(executor="primary", todo_list="action", allow_notepad_write=True)
                else:
                    parsed = schema(executor=EXECUTOR_REQUESTS.get(text, "simple"), todo_list="general")
            elif schema.__name__ == "TodoIntake":
                if messages[-1].text == CREATE_MESSAGE or (
                    messages[-1].text == ADD_PLAN and any(item.text == PLAN for item in messages[:-1])
                ):
                    parsed = schema(intent="create", title="整理周报")
                else:
                    parsed = schema(intent="clarify", question="要创建哪项待办？")
            elif schema.__name__ == "SubagentPlan":
                parsed = schema(tasks=[
                    {"worker": "jason", "task": "查第一部分"},
                    {"worker": "wage", "task": "查第二部分"},
                ])
            elif schema.__name__ == "Judge":
                parsed = schema(approved=False, feedback="补充证据", revised_answer="复核后的回复")
            else:
                raise AssertionError(f"Unexpected structured model request: {schema.__name__}")
            return {
                "raw": AIMessage(content=""),
                "parsed": parsed,
                "parsing_error": None,
            } if include_raw else parsed

        return RunnableLambda(respond)


class ChatTodoTests(TestCase):
    @classmethod
    def setUpClass(cls):
        directory = Path(cls.enterClassContext(TemporaryDirectory()))
        knowledge = directory / "knowledge"
        knowledge.mkdir()
        cls.enterClassContext(patch.dict(os.environ, {
            "INTRODUCEAI_DATA_DIR": str(directory / "data"),
            "INTRODUCEAI_KNOWLEDGE_DIR": str(knowledge),
            "OPENAI_EMBEDDING_MODEL": "unused",
            "OPENAI_EMBEDDING_BASE_URL": "http://127.0.0.1:1",
            "OPENAI_EMBEDDING_API_KEY": "unused",
            "TAVILY_API_KEY": "",
            "OTEL_SDK_DISABLED": "true",
        }))
        cls.enterClassContext(patch.object(controller, "create_model", return_value=ChatModel()))
        cls.client = cls.enterClassContext(TestClient(controller.app))
        cls.accounts = {}
        for username in ("owner", "other"):
            token, _ = controller.app.state.auth.register(Registration(
                username=username, email=f"{username}@example.com",
                password="local-test-password", code="unused",
            ))
            cls.accounts[username] = token

    def setUp(self):
        self.use_account("owner")

    def use_account(self, username):
        self.client.cookies.set(controller.app.state.auth.cookie_name, self.accounts[username])

    def titles(self):
        response = self.client.get("/api/todos/today")
        self.assertEqual(response.status_code, 200)
        return [todo["title"] for todo in response.json()["unscheduled"]]

    def open_pending(self, *, stream=False):
        if stream:
            response = self.client.post("/api/chat/stream", json={"message": CREATE_MESSAGE})
            self.assertEqual(response.status_code, 200, response.text)
            event = json.loads(response.text.splitlines()[-1])
            self.assertEqual(event["type"], "todo_confirmation", event)
            self.assertEqual(event["todo"]["title"], "整理周报")
            return event["thread_id"], {
                "request_id": event["request_id"], "todo": event["todo"], "approved": event["approved"],
            }
        response = self.client.post("/api/chat", json={"message": CREATE_MESSAGE})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["answer"], "")
        pending = data["todo_confirmation"]
        self.assertEqual(pending["todo"]["title"], "整理周报")
        return data["thread_id"], pending

    @staticmethod
    def decision(thread_id, pending, decision):
        return {
            "thread_id": thread_id,
            "todo_decision": {"request_id": pending["request_id"], "decision": decision},
        }

    def test_approval_saves_once_for_owner(self):
        initial_count = self.titles().count("整理周报")
        thread_id, pending = self.open_pending(stream=True)
        self.assertEqual(self.titles().count("整理周报"), initial_count)
        endpoint = f"/api/chat/{thread_id}/todo-confirmation"
        self.assertEqual(self.client.get(endpoint).json(), pending)
        history_endpoint = f"/api/chat/{thread_id}"
        self.assertEqual(self.client.get(history_endpoint).json(), [
            {"role": "user", "text": CREATE_MESSAGE},
        ])

        body = self.decision(thread_id, pending, "approve")
        with patch.object(controller.app.state.todos, "create", side_effect=OSError("Todo unavailable")):
            failure = self.client.post("/api/chat/stream", json=body)
        self.assertEqual(failure.status_code, 500, failure.text)
        self.assertEqual(self.titles().count("整理周报"), initial_count)
        self.assertEqual(self.client.get(endpoint).json(), {**pending, "approved": True})
        wrong_decision = self.client.post("/api/chat", json=self.decision(thread_id, pending, "reject"))
        self.assertEqual(wrong_decision.status_code, 409, wrong_decision.text)

        with patch.object(controller, "save_todo_chat_messages", side_effect=OSError("transcript unavailable")):
            failure = self.client.post("/api/chat/stream", json=body)
        self.assertEqual(failure.status_code, 500, failure.text)
        self.assertEqual(self.titles().count("整理周报"), initial_count + 1)
        wrong_decision = self.client.post("/api/chat", json=self.decision(thread_id, pending, "reject"))
        self.assertEqual(wrong_decision.status_code, 409, wrong_decision.text)

        response = self.client.post("/api/chat/stream", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[-1]["type"], "done", events)
        self.assertTrue(events[-1]["todo_created"])
        self.assertIsNone(self.client.get(endpoint).json())
        repeated = self.client.post("/api/chat", json=body)
        self.assertEqual(repeated.status_code, 409, repeated.text)
        self.assertEqual(self.client.get(history_endpoint).json(), [
            {"role": "user", "text": CREATE_MESSAGE},
            {"role": "assistant", "text": "已创建待办：整理周报"},
        ])
        self.assertEqual(self.titles().count("整理周报"), initial_count + 1)

        self.use_account("other")
        self.assertNotIn("整理周报", self.titles())

    def test_cancellation_and_cross_account_decision(self):
        before = self.titles()
        thread_id, pending = self.open_pending()
        self.use_account("other")
        response = self.client.post("/api/chat", json=self.decision(thread_id, pending, "approve"))
        self.assertIn(response.status_code, (404, 409), response.text)
        self.assertNotIn("整理周报", self.titles())

        self.use_account("owner")
        response = self.client.post("/api/chat", json=self.decision(thread_id, pending, "reject"))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.titles(), before)
        self.assertIsNone(self.client.get(f"/api/chat/{thread_id}/todo-confirmation").json())

    def test_question_with_keyword_stays_in_chat(self):
        response = self.client.post("/api/chat/stream", json={"message": QUESTION})
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[-1]["type"], "done", events)
        self.assertIn("计划待办页面", "".join(event.get("text", "") for event in events))
        self.assertFalse(any(event["type"] == "todo_confirmation" for event in events))

    def test_creates_todo_using_previous_plan(self):
        response = self.client.post("/api/chat", json={"message": PLAN})
        self.assertEqual(response.status_code, 200, response.text)
        thread_id = response.json()["thread_id"]
        response = self.client.post("/api/chat", json={"thread_id": thread_id, "message": ADD_PLAN})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["todo_confirmation"]["todo"]["title"], "整理周报")
        duplicate = self.client.post("/api/chat", json={"thread_id": thread_id, "message": ADD_PLAN})
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        history = self.client.get(f"/api/chat/{thread_id}").json()
        self.assertEqual([message["text"] for message in history if message["role"] == "user"],
                         [PLAN, ADD_PLAN])

    def test_reviews_research_and_parallel_only(self):
        response = self.client.put("/api/memory", json={"key": "preferred_name", "value": "记忆测试用户"})
        self.assertEqual(response.status_code, 200, response.text)

        def execute(react, messages, tasks, *args, **kwargs):
            self.assertTrue(any("记忆测试用户" in message.text for message in messages))
            return {"reply": AIMessage(content="执行回复"), "tool_results": []}

        with patch.object(React, "run", execute):
            for text, executor in EXECUTOR_REQUESTS.items():
                with self.subTest(executor=executor):
                    response = self.client.post("/api/chat", json={"message": text})
                    self.assertEqual(response.status_code, 200, response.text)
                    answer = "执行回复" if executor == "primary" else "复核后的回复"
                    self.assertEqual(response.json()["answer"], answer)

    def test_primary_can_use_notepad_for_explicit_save(self):
        response = self.client.post("/api/chat", json={"message": SAVE_NOTE})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(json.loads(response.json()["answer"]), {"title": "周报计划", "status": "saved"})

    def test_streams_for_distinct_threads_can_overlap(self):
        messages = ("并行测试 A", "并行测试 B")
        seeds = {message: f"{message} 开场" for message in messages}
        entered = {message: Event() for message in messages}
        release = {message: Event() for message in messages}
        generate = ChatModel._generate

        def controlled_reply(model, prompt, **kwargs):
            message = prompt[-1].text
            if message not in entered:
                return generate(model, prompt, **kwargs)
            entered[message].set()
            if not release[message].wait(15):
                raise AssertionError(f"Test did not release {message}")
            reply = AIMessage(content=f"回复 {message}")
            return ChatResult(generations=[ChatGeneration(message=reply)])

        def post_stream(thread_id, message):
            return self.client.post("/api/chat/stream", json={
                "thread_id": thread_id, "message": message,
            })

        with patch.object(ChatModel, "_generate", controlled_reply), ThreadPoolExecutor() as pool:
            for first in messages:
                with self.subTest(first=first):
                    for message in messages:
                        entered[message].clear()
                        release[message].clear()
                    ids = {}
                    for message, seed in seeds.items():
                        response = self.client.post("/api/chat", json={"message": seed})
                        self.assertEqual(response.status_code, 200, response.text)
                        ids[message] = response.json()["thread_id"]
                    replies = {
                        message: pool.submit(post_stream, ids[message], message) for message in messages
                    }
                    try:
                        for message in messages:
                            self.assertTrue(entered[message].wait(8), f"Did not enter {message}")
                        duplicate = self.client.post("/api/chat", json={
                            "thread_id": ids[first], "message": "重复请求",
                        })
                        self.assertEqual(duplicate.status_code, 409, duplicate.text)
                        release[first].set()
                        self.assertEqual(replies[first].result(timeout=8).status_code, 200)
                        other = next(message for message in messages if message != first)
                        self.assertFalse(replies[other].done())
                    finally:
                        for event in release.values():
                            event.set()

                    for message, future in replies.items():
                        response = future.result(timeout=8)
                        self.assertEqual(response.status_code, 200, response.text)
                        events = [json.loads(line) for line in response.text.splitlines()]
                        self.assertEqual(events[0], {"type": "start", "thread_id": ids[message]})
                        self.assertEqual(events[-1]["type"], "done", events)
                        self.assertEqual("".join(event.get("text", "") for event in events), f"回复 {message}")
                        history = self.client.get(f"/api/chat/{ids[message]}").json()
                        self.assertEqual(history, [
                            {"role": "user", "text": seeds[message]},
                            {"role": "assistant", "text": "你可以在计划待办页面新增事项。"},
                            {"role": "user", "text": message},
                            {"role": "assistant", "text": f"回复 {message}"},
                        ])
