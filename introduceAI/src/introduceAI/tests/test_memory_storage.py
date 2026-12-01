import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from langchain_core.messages import AIMessage, HumanMessage

from agent.memory.memory import Memory
from tools.notepad_tool import create_notepad


class MemoryStorageTest(unittest.TestCase):
    def test_summary_persists_and_preserves_recent_multimodal_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite"
            memory = Memory(path)
            memory.save("alice", "timezone", "Asia/Shanghai")
            model = Mock()
            model.invoke.return_value = AIMessage(content="Alice planned a hike.")
            messages = [HumanMessage(content="Old hiking plan " * 450)]
            messages += [HumanMessage(content=f"Recent {i}") for i in range(23)]
            messages += [HumanMessage(content=[{"type": "text", "text": "Add this"}])]

            memory.update_thread_summary("alice", "chat", messages, model=model)
            memory = Memory(path)
            projected = memory.messages_with_memory("alice", "chat", messages, {})
            self.assertEqual(projected[-24:], messages[-24:])
            self.assertIs(projected[-1], messages[-1])
            self.assertIn("Alice planned a hike.", projected[0].text)
            self.assertIn("Asia/Shanghai", projected[0].text)
            self.assertEqual(memory.read("bob"), {})
            memory.update_thread_summary("alice", "chat", messages, model=model)
            model.invoke.assert_called_once()

            memory.delete_thread_summary("alice", "chat")
            projected = memory.messages_with_memory("alice", "chat", messages, {})
            self.assertIn(messages[0], projected)

    def test_notepad_reads_and_overwrites_only_the_authenticated_users_notes(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = Memory(Path(directory) / "memory.sqlite")
            notepad = create_notepad(memory)
            context = {"user_id": "alice", "allow_notepad_write": True}
            with patch("tools.notepad_tool.get_runtime", return_value=SimpleNamespace(context=context)):
                self.assertEqual(notepad.invoke({"action": "save", "title": " Plan ", "content": "old"}),
                                 {"title": "Plan", "status": "saved"})
                notepad.invoke({"action": "save", "title": "Plan", "content": "private body"})
                self.assertEqual(notepad.invoke({"action": "read", "title": "Plan"}),
                                 {"title": "Plan", "content": "private body", "status": "found"})
                self.assertEqual(notepad.invoke({"action": "list"}),
                                 {"titles": ["Plan"], "truncated": False})
                projected = memory.messages_with_memory("alice", "chat", [HumanMessage("Hi")], {})
                self.assertIn("Plan", projected[0].text)
                self.assertNotIn("private body", projected[0].text)
                context["allow_notepad_write"] = False
                self.assertEqual(
                    notepad.invoke({"action": "save", "title": "Plan", "content": "overwrite"}),
                    {"title": "Plan", "status": "write_not_allowed"},
                )
                self.assertEqual(memory.read_notepad("alice", "Plan"), "private body")
                context["user_id"] = "bob"
                self.assertEqual(notepad.invoke({"action": "read", "title": "Plan"}),
                                 {"title": "Plan", "status": "not_found"})
                self.assertEqual(notepad.invoke({"action": "list"}),
                                 {"titles": [], "truncated": False})

    def test_nonempty_legacy_table_requires_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "memory.sqlite"
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("CREATE TABLE notes (title TEXT PRIMARY KEY, content TEXT NOT NULL)")
                conn.execute("INSERT INTO notes VALUES ('Plan', 'old data')")
            with self.assertRaisesRegex(RuntimeError, "notes"):
                Memory(path)
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute("DELETE FROM notes")
            self.assertEqual(Memory(path).list_notepads("alice"), [])
