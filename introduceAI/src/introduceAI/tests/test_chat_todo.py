"""Lightweight acceptance tests for creating a Todo from an authenticated chat."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from service import controller
from service.auth.accounts import Registration


CREATE_MESSAGE = "帮我加个待办，整理周报"
QUESTION = "怎么新增待办？"


class ChatModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "todo-acceptance"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        reply = AIMessage(content="你可以在计划待办页面新增事项。")
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def with_structured_output(self, schema, *, include_raw=False, **kwargs):
        def respond(messages):
            if schema.__name__ == "Dispatch":
                parsed = schema(executor="simple", todo_list="general")
            elif schema.__name__ == "Memory_Eligibility":
                parsed = schema(eligible=False)
            elif schema.__name__ == "TodoIntake":
                parsed = (schema(intent="create", title="整理周报")
                          if messages[-1].text == CREATE_MESSAGE else schema(intent="ordinary"))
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
