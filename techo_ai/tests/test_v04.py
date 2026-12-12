"""Tests for 0.4: thinking level, live activity, timings, shorter history and the field guide."""

import json
from unittest.mock import MagicMock, patch

import frappe

from techo_ai import api
from techo_ai.agent import prompt, providers, runner
from techo_ai.agent.chat import add_turn, new_chat
from techo_ai.agent.providers import OpenAICompatible, ProviderError, Reply
from techo_ai.tests.test_techo_ai import FakeModel, call, make_user
from techo_ai.tests.test_v02 import Base


def ok_response(payload):
	resp = MagicMock(status_code=200, headers={})
	resp.json.return_value = payload
	return resp


def error_response(status, message):
	resp = MagicMock(status_code=status, headers={}, text=message)
	resp.json.return_value = {"error": {"message": message}}
	return resp


ANSWER = {"choices": [{"message": {"content": "ok"}}]}


class TestThinkingLevel(Base):
	def test_effort_is_sent_and_dropped_when_refused(self):
		model = OpenAICompatible(
			model=f"m-{frappe.generate_hash(length=5)}", base_url="http://x/v1", effort="low"
		)
		bodies = []

		def post(url, headers=None, json=None, timeout=None):
			bodies.append(json)
			if "reasoning_effort" in json:
				return error_response(400, "Unrecognized request argument supplied: reasoning_effort")
			return ok_response(ANSWER)

		with patch("techo_ai.agent.providers.requests.post", side_effect=post):
			self.assertEqual(model.complete("s", [{"role": "user", "content": "hi"}], []).text, "ok")
			self.assertEqual(model.complete("s", [{"role": "user", "content": "hi"}], []).text, "ok")
		# asked with it once, then without; the second message goes straight without it
		self.assertEqual(["reasoning_effort" in b for b in bodies], [True, False, False])

	def test_other_errors_are_not_hidden(self):
		model = OpenAICompatible(model="m", base_url="http://x/v1", effort="low")
		with patch("techo_ai.agent.providers.requests.post", return_value=error_response(401, "bad key")):
			with self.assertRaises(ProviderError):
				model.complete("s", [{"role": "user", "content": "hi"}], [])

	def test_settings_map_to_effort(self):
		s = frappe.get_single("AI Assistant Settings")
		for value, effort in (
			("", "low"),
			("Low (fastest)", "low"),
			("High (slowest)", "high"),
			("Provider default", None),
		):
			s.thinking = value
			self.assertEqual(providers.from_settings(s).effort, effort, value)
		s.provider, s.api_key = "Anthropic", "k"
		self.assertIsNone(providers.from_settings(s).effort)  # Claude: thinking stays off, it is fast


class TestLiveProgress(Base):
	def test_activity_timings_and_queue_wait(self):
		chat = new_chat("timing")
		add_turn(chat, "timing")
		self.assertEqual((chat.status, chat.activity), (runner.THINKING, "Starting"))
		self.assertTrue(chat.run_started)
		seen = []

		def remember(chat_doc, text):
			seen.append(text)
			chat_doc.activity = text

		model = FakeModel([Reply(tool_calls=[call("find_people", name="Ravi")]), Reply(text="Done")])
		with (
			patch.object(providers, "from_settings", return_value=model),
			patch.object(runner, "set_activity", side_effect=remember),
		):
			runner.run(chat.name)
		chat.reload()
		self.assertEqual(seen, ["Thinking", "Looking up “Ravi”", "Thinking"])
		self.assertIsNone(chat.activity)  # cleared when done
		self.assertIsNotNone(chat.wait_seconds)
		rows = {m.role: m for m in chat.messages if m.role in ("assistant", "tool")}
		self.assertIsNotNone(rows["assistant"].seconds)
		self.assertIsNotNone(rows["tool"].seconds)
		logs = frappe.get_all(
			"AI Usage Log",
			filters={"chat": chat.name},
			fields=["seconds", "wait_seconds"],
			order_by="creation asc",
		)
		self.assertEqual(len(logs), 2)
		self.assertIsNotNone(logs[0].wait_seconds)
		self.assertFalse(logs[1].wait_seconds)  # the wait belongs to the first call only

	def test_screen_gets_activity_while_thinking(self):
		chat = new_chat("live")
		add_turn(chat, "live")
		data = api.get_chat(chat.name)
		self.assertEqual(data["status"], runner.THINKING)
		self.assertEqual(data["activity"], "Starting")
		self.assertGreaterEqual(data["elapsed"], 0)

	def test_progress_words(self):
		self.assertEqual(runner.progress_text("Looked up “Ravi”"), "Looking up “Ravi”")
		self.assertEqual(runner.progress_text("Create task “X” for Ravi"), "Creating task “X” for Ravi")
		self.assertEqual(runner.progress_text("Something else"), "Something else")

	def test_old_results_are_shortened(self):
		chat = new_chat("long")
		chat.append("messages", {"role": "user", "content": "first"})
		chat.append(
			"messages",
			{
				"role": "assistant",
				"content": "",
				"tool_calls": json.dumps([{"id": "a", "name": "search_records"}]),
			},
		)
		chat.append(
			"messages",
			{"role": "tool", "tool_call_id": "a", "tool_name": "search_records", "content": "x" * 5000},
		)
		chat.append("messages", {"role": "assistant", "content": "done"})
		chat.append("messages", {"role": "user", "content": "second"})
		chat.append(
			"messages",
			{
				"role": "assistant",
				"content": "",
				"tool_calls": json.dumps([{"id": "b", "name": "search_records"}]),
			},
		)
		chat.append(
			"messages",
			{"role": "tool", "tool_call_id": "b", "tool_name": "search_records", "content": "y" * 5000},
		)
		tools = [m for m in runner.history(chat) if m["role"] == "tool"]
		self.assertLess(len(tools[0]["content"]), 1700)  # from before the latest message: shortened
		self.assertEqual(len(tools[1]["content"]), 5000)  # this turn's: whole


class TestFieldGuide(Base):
	def test_guide_lists_real_fields(self):
		for doctype in prompt.COMMON_DOCTYPES:
			frappe.cache.delete_value(f"techo_ai:guide:{doctype}")
		guide = prompt.field_guide()
		self.assertIn("- Task: subject*", guide)
		self.assertIn("customer*→Customer", guide)
		self.assertIn("items* rows[", guide)
		text = prompt.system_prompt(frappe.get_single("AI Assistant Settings"), {})
		self.assertIn("Field guide for common record types", text)

	def test_guide_shows_only_what_the_person_can_read(self):
		frappe.set_user(make_user("guide.ai.test@example.com", ["AI Assistant User"], "Guide"))
		guide = prompt.field_guide()
		self.assertNotIn("- Sales Invoice", guide)
