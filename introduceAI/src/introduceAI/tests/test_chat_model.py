"""Acceptance tests for chat model choice and context compaction."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from agent.memory.memory import Memory
from service import controller
from service.auth.accounts import Registration


class ChatModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "chat-model-acceptance"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        reply = AIMessage(content="使用所选模型回复")
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def with_structured_output(self, schema, *, include_raw=False, **kwargs):
        def respond(messages):
            if schema.__name__ == "Dispatch":
                parsed = schema(executor="simple", todo_list="general")
            else:
                raise AssertionError(f"Unexpected structured model request: {schema.__name__}")
            return {
                "raw": AIMessage(content=""),
                "parsed": parsed,
                "parsing_error": None,
            } if include_raw else parsed

        return RunnableLambda(respond)


class ChatModelTests(TestCase):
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
        for username in ("owner",):
            token, _ = controller.app.state.auth.register(Registration(
                username=username, email=f"{username}@example.com",
                password="password-123", code="unused",
            ))
            cls.accounts[username] = token

    def use_account(self, username):
        self.client.cookies.set(
            controller.app.state.auth.cookie_name, self.accounts[username],
        )

    def setUp(self):
        self.use_account("owner")
        self.pool = Mock()
        self.pool.available_models.return_value = ["model-a", "model-b"]
        self.pool.current_model.return_value = "model-a"
        self.pool.api_key = "pool-key"
        self.pool.base_url = "https://example.com/v1"
        self.pool.timeout = 30
        self.client.app.state.free_pool = self.pool

    def test_model_catalog_shows_pool_and_custom_model(self):
        self.assertEqual(self.client.get("/api/chat/models").json(), {
            "custom_model": "", "pool_current": "model-a", "models": ["model-a", "model-b"],
        })

    def test_new_thread_persists_selected_model(self):
        selected = ChatModel()
        with patch.object(self.pool, "selected_model", return_value=selected):
            response = self.client.post("/api/chat", json={"message": "你好", "model": "model-b"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["model"], "model-b")
        threads = self.client.get("/api/chat").json()
        self.assertEqual(threads[0]["model"], "model-b")

    def test_model_change_compacts_previous_context_before_switch(self):
        selected = ChatModel()
        with patch.object(self.pool, "selected_model", return_value=selected):
            first = self.client.post("/api/chat", json={"message": "第一轮", "model": "model-a"})
        self.assertEqual(first.status_code, 200, first.text)
        thread_id = first.json()["thread_id"]
        selected = ChatModel()
        with patch.object(self.pool, "selected_model", return_value=selected), \
             patch.object(controller.Memory, "compact_thread_summary") as compact:
            changed = self.client.patch(f"/api/chat/{thread_id}", json={"model": "model-b"})
            self.assertEqual(changed.status_code, 204, changed.text)
            self.assertEqual(self.client.get("/api/chat").json()[0]["model"], "model-b")
            second = self.client.post("/api/chat", json={
                "thread_id": thread_id, "message": "第二轮",
            })
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["model"], "model-b")
        compact.assert_called_once()
        self.assertFalse(any("旧计划" in message.text for message in compact.call_args.args[2]))
        self.assertEqual(
            self.client.get("/api/chat").json()[0]["model"], "model-b",
        )

    def test_failed_compaction_keeps_previous_model(self):
        selected = ChatModel()
        with patch.object(self.pool, "selected_model", return_value=selected):
            first = self.client.post("/api/chat", json={"message": "保留旧模型", "model": "model-a"})
        thread_id = first.json()["thread_id"]
        with patch.object(self.pool, "selected_model", return_value=selected), \
             patch.object(
                controller.Memory, "compact_thread_summary",
                side_effect=RuntimeError("compaction failed"),
             ):
            second = self.client.patch(f"/api/chat/{thread_id}", json={"model": "model-b"})
        self.assertEqual(second.status_code, 500, second.text)
        self.assertEqual(self.client.get("/api/chat").json()[0]["model"], "model-a")

    def test_rejects_model_outside_catalog(self):
        self.pool.selected_model.side_effect = controller.FreePoolUnavailable("unavailable")
        response = self.client.post("/api/chat", json={"message": "你好", "model": "unknown"})
        self.assertEqual(response.status_code, 400, response.text)


class MemoryCompactionTests(TestCase):
    def test_compaction_projects_summary_instead_of_previous_messages(self):
        with TemporaryDirectory() as directory:
            memory = Memory(Path(directory) / "memory.sqlite")
            summarizer = Mock()
            summarizer.invoke.return_value = AIMessage(content="旧计划：发布网站。")
            messages = [HumanMessage("旧计划"), AIMessage("好的")]

            memory.compact_thread_summary("alice", "chat", messages, model=summarizer)
            new_message = HumanMessage("现在继续")
            projected = memory.messages_with_memory(
                "alice", "chat", [*messages, new_message], {},
            )
            self.assertIn("旧计划：发布网站。", projected[0].text)
            self.assertEqual(projected[-1], new_message)
            self.assertEqual(projected[-2].text, projected[0].text)

            summarizer.invoke.assert_called_once()
            summarizer.invoke.reset_mock()
            memory.compact_thread_summary("alice", "chat", messages, model=summarizer)
            summarizer.invoke.assert_not_called()
