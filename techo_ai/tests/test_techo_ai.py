"""Techo AI tests. A scripted fake model stands in for the real one, so the tests need no API key
and no network: each test lists what the "model" answers, and checks what the site does."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from techo_ai import api
from techo_ai.agent import providers, registry, runner
from techo_ai.agent.providers import Anthropic, OpenAICompatible, Reply

TEMPLATE = "Techo AI test QC"


class FakeModel(providers.Provider):
	"""Answers from a script. Each item is a Reply, or a function of the messages that returns one."""

	def __init__(self, script):
		super().__init__(model="fake")
		self.script = list(script)
		self.seen = []

	def complete(self, system, messages, tools):
		self.seen.append({"system": system, "messages": messages, "tools": tools})
		if not self.script:
			return Reply(text="Done.")
		step = self.script.pop(0)
		return step(messages) if callable(step) else step


def call(_tool, **arguments):
	return {"id": f"c_{_tool}_{frappe.generate_hash(length=6)}", "name": _tool, "arguments": arguments}


def make_user(email, roles=(), first_name=None):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": first_name or email.split("@")[0].title(),
				"send_welcome_email": 0,
				"roles": [{"role": r} for r in roles],
			}
		).insert(ignore_permissions=True)
	return email


class TestTechoAI(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		settings = frappe.get_single("AI Assistant Settings")
		settings.enabled = 1
		settings.provider = "OpenAI compatible"
		settings.base_url = "http://fake.local/v1"
		settings.model = "fake"
		settings.ask_before_changes = 1
		settings.save()
		cls.ravi = make_user("ravi.ai.test@example.com", ["Projects User", "AI Assistant User"], "Ravi")
		cls.priya = make_user("priya.ai.test@example.com", ["Projects User"], "Priya")
		cls.viewer = make_user("viewer.ai.test@example.com", ["AI Assistant User"], "Viewer")
		if "anant" in frappe.get_installed_apps() and not frappe.db.exists(
			"Anant Inspection Template", TEMPLATE
		):
			frappe.get_doc(
				{
					"doctype": "Anant Inspection Template",
					"template_name": TEMPLATE,
					"check_type": "Quality",
					"enabled": 1,
					"items": [
						{
							"check_point": "Earth continuity",
							"answer_type": "Reading",
							"max_value": 1,
							"required": 1,
						}
					],
				}
			).insert()

	def setUp(self):
		frappe.set_user("Administrator")

	def run_chat(self, text, script, decisions=()):
		"""Send a message, then run the loop with the scripted model, applying each decision in turn
		while the chat waits for approval."""
		model = FakeModel(script)
		with patch.object(runner, "enqueue"), patch.object(providers, "from_settings", return_value=model):
			name = api.send_message(text)
			runner.run(name)
			for decision in decisions:
				self.assertEqual(frappe.db.get_value("AI Chat", name, "status"), runner.WAITING)
				api.decide(name, 1 if decision == "approve" else 0)
				runner.run(name, decision=decision)
		return frappe.get_doc("AI Chat", name), model

	# Tools ----------------------------------------------------------------------------------

	def test_tools_are_listed_with_schemas(self):
		tools = registry.get_tools()
		for name in (
			"search_records",
			"describe_doctype",
			"find_people",
			"create_record",
			"create_task",
			"assign_to",
		):
			self.assertIn(name, tools)
		self.assertFalse(tools["search_records"].requires_confirmation)
		self.assertTrue(tools["create_task"].requires_confirmation)
		schema = tools["create_task"].schema()["parameters"]
		self.assertEqual(schema["type"], "object")
		self.assertEqual(set(schema["required"]), {"subject", "assign_to"})
		self.assertEqual(schema["properties"]["due_date"]["type"], "string")
		self.assertIn("YYYY-MM-DD", schema["properties"]["due_date"]["description"])
		self.assertEqual(
			tools["search_records"].schema()["parameters"]["properties"]["fields"]["type"], "array"
		)
		# no parameter is a free-form object (Gemini refuses those)
		for tool in tools.values():
			for prop in tool.parameters["properties"].values():
				self.assertNotEqual(prop.get("type"), "object", tool.name)
		self.assertEqual("anant" in frappe.get_installed_apps(), "add_inspection" in tools)

	def test_docstring_parsing(self):
		desc, args = registry.parse_docstring(
			"""Do a thing.

			More words.

			Args:
				first: The first one,
					over two lines.
				second (int): The second.

			Returns:
				nothing
			"""
		)
		self.assertEqual(desc, "Do a thing.\n\nMore words.")
		self.assertEqual(args, {"first": "The first one, over two lines.", "second": "The second."})

	def test_lookups_respect_permissions(self):
		from techo_ai.tools import lookup, people

		self.assertTrue(any(r["user"] == self.ravi for r in people.find_people("Ravi")))
		self.assertIn("count", lookup.count_records("User", json.dumps({"enabled": 1})))
		grouped = lookup.count_records("User", group_by="user_type")
		self.assertTrue(all("count" in row for row in grouped))
		self.assertEqual(lookup.describe_doctype("Task")["doctype"], "Task")
		frappe.set_user(self.viewer)  # no read on Task
		with self.assertRaises(frappe.PermissionError):
			lookup.search_records("Task")

	def test_blocked_doctypes(self):
		from techo_ai.tools import records

		with self.assertRaises(frappe.PermissionError):
			records.create_record("User", json.dumps({"email": "x@example.com", "first_name": "X"}))

	# The loop -------------------------------------------------------------------------------

	def test_reads_run_and_changes_wait_for_approval(self):
		due = add_days(today(), 7)
		survey, wiring = (
			f"Site survey {frappe.generate_hash(length=5)}",
			f"Pump wiring {frappe.generate_hash(length=5)}",
		)

		def make_tasks(messages):
			# the find_people result is in the chat before the model decides
			self.assertEqual(messages[-1]["role"], "tool")
			self.assertIn(self.ravi, messages[-1]["content"])
			return Reply(
				text="Creating both tasks.",
				tool_calls=[
					call("create_task", subject=survey, assign_to=self.ravi, due_date=due),
					call("create_task", subject=wiring, assign_to=self.priya, due_date=due),
				],
			)

		chat, model = self.run_chat(
			"Make two tasks for Ravi and Priya",
			[
				Reply(tool_calls=[call("find_people", name="Ravi")]),
				make_tasks,
				Reply(text="Done: two tasks."),
			],
			decisions=["approve"],
		)
		self.assertEqual(chat.status, runner.IDLE)
		tasks = frappe.get_all(
			"Task",
			filters={"subject": ["in", [survey, wiring]]},
			fields=["name", "subject", "_assign"],
		)
		self.assertEqual(len(tasks), 2)
		by_subject = {t.subject: t for t in tasks}
		self.assertIn(self.ravi, json.loads(by_subject[survey]._assign))
		self.assertIn(self.priya, json.loads(by_subject[wiring]._assign))
		if "anant" in frappe.get_installed_apps():
			owner = frappe.get_all(
				"Anant Task Member",
				filters={"parent": by_subject[survey].name, "member_role": "Owner"},
				pluck="user",
			)
			self.assertEqual(owner, [self.ravi])
		outcomes = [(m.tool_name, m.outcome) for m in chat.messages if m.role == "tool"]
		self.assertEqual(
			outcomes, [("find_people", "Done"), ("create_task", "Done"), ("create_task", "Done")]
		)
		# the model was told about the approval step
		self.assertIn("approval card", model.seen[0]["system"])

	def test_declined_changes_are_not_made(self):
		chat, _model = self.run_chat(
			"Make a task",
			[
				Reply(tool_calls=[call("create_task", subject="Declined task", assign_to=self.ravi)]),
				Reply(text="OK, not made."),
			],
			decisions=["decline"],
		)
		self.assertFalse(frappe.db.exists("Task", {"subject": "Declined task"}))
		self.assertEqual([m.outcome for m in chat.messages if m.role == "tool"], ["Declined"])
		self.assertEqual(chat.status, runner.IDLE)

	def test_failed_call_is_undone_and_reported(self):
		chat, model = self.run_chat(
			"Two tasks",
			[
				Reply(
					tool_calls=[
						call("create_task", subject="Good task", assign_to=self.ravi),
						call("create_task", subject="Bad task", assign_to="nobody@example.com"),
					]
				),
				Reply(text="One failed."),
			],
			decisions=["approve"],
		)
		self.assertTrue(frappe.db.exists("Task", {"subject": "Good task"}))
		self.assertFalse(frappe.db.exists("Task", {"subject": "Bad task"}))
		results = [m for m in chat.messages if m.role == "tool"]
		self.assertEqual([m.outcome for m in results], ["Done", "Failed"])
		self.assertIn("find_people", results[1].content)
		# the model saw the failure
		self.assertIn("Failed", model.seen[-1]["messages"][-1]["content"])

	def test_tasks_with_quality_inspection(self):
		if "anant" not in frappe.get_installed_apps():
			return
		self.run_chat(
			"Task with QC",
			[
				Reply(
					tool_calls=[
						call(
							"create_task",
							subject="QC task",
							assign_to=self.ravi,
							quality_inspection_template=TEMPLATE,
						)
					]
				)
			],
			decisions=["approve"],
		)
		task = frappe.db.get_value(
			"Task", {"subject": "QC task"}, ["name", "anant_checks_required"], as_dict=True
		)
		self.assertTrue(task.anant_checks_required)
		self.assertTrue(
			frappe.db.exists("Anant Quality Inspection", {"task": task.name, "template": TEMPLATE})
		)

	def test_tools_run_as_the_person(self):
		frappe.set_user(self.viewer)  # can chat, cannot make tasks
		chat, _model = self.run_chat(
			"Make a task",
			[
				Reply(tool_calls=[call("create_task", subject="Viewer task", assign_to=self.viewer)]),
				Reply(text="Not allowed."),
			],
			decisions=["approve"],
		)
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("Task", {"subject": "Viewer task"}))
		self.assertEqual([m.outcome for m in chat.messages if m.role == "tool"], ["Failed"])

	def test_new_message_instead_of_approval(self):
		model = FakeModel(
			[
				Reply(tool_calls=[call("create_task", subject="Skipped task", assign_to=self.ravi)]),
				Reply(text="Fine."),
			]
		)
		with patch.object(runner, "enqueue"), patch.object(providers, "from_settings", return_value=model):
			name = api.send_message("Make a task")
			runner.run(name)
			api.send_message("Actually, never mind", chat=name)
			runner.run(name)
		self.assertFalse(frappe.db.exists("Task", {"subject": "Skipped task"}))
		history = runner.history(frappe.get_doc("AI Chat", name))
		self.assertEqual([m["role"] for m in history], ["user", "assistant", "tool", "user", "assistant"])

	def test_provider_error_marks_chat_failed(self):
		def boom(_messages):
			raise providers.ProviderError("The model provider's limit was reached.")

		chat, _model = self.run_chat("Hello", [boom])
		self.assertEqual(chat.status, runner.FAILED)
		self.assertIn("limit", chat.error)

	def test_only_own_chats(self):
		chat, _model = self.run_chat("Hello", [Reply(text="Hi")])
		frappe.set_user(self.ravi)
		with self.assertRaises(frappe.PermissionError):
			api.get_chat(chat.name)
		with self.assertRaises(frappe.PermissionError):
			api.send_message("hi", chat=chat.name)

	def test_unfinished_calls_get_results(self):
		messages = [
			{"role": "user", "content": "x"},
			{
				"role": "assistant",
				"content": "",
				"tool_calls": [{"id": "a", "name": "t"}, {"id": "b", "name": "t"}],
			},
			{"role": "tool", "tool_call_id": "a", "name": "t", "content": "ok"},
			{"role": "user", "content": "y"},
		]
		fixed = runner.close_open_calls(messages)
		self.assertEqual([m.get("tool_call_id") for m in fixed if m["role"] == "tool"], ["a", "b"])
		self.assertEqual(fixed[-1]["content"], "y")


class TestProviders(IntegrationTestCase):
	CHAT = [
		{"role": "user", "content": "Find Ravi"},
		{
			"role": "assistant",
			"content": "",
			"tool_calls": [
				{
					"id": "c1",
					"name": "find_people",
					"arguments": {"name": "Ravi"},
					"extra": {"google": {"thought_signature": "sig"}},
				}
			],
		},
		{"role": "tool", "tool_call_id": "c1", "name": "find_people", "content": "[...]"},
		{"role": "user", "content": "Thanks"},
	]

	def test_openai_format(self):
		api_msgs = OpenAICompatible.to_api("sys", self.CHAT)
		self.assertEqual(api_msgs[0], {"role": "system", "content": "sys"})
		call = api_msgs[2]["tool_calls"][0]
		self.assertEqual(json.loads(call["function"]["arguments"]), {"name": "Ravi"})
		self.assertEqual(call["extra_content"], {"google": {"thought_signature": "sig"}})
		self.assertEqual(api_msgs[3], {"role": "tool", "tool_call_id": "c1", "content": "[...]"})
		reply = OpenAICompatible.from_api(
			{
				"choices": [
					{
						"message": {
							"content": None,
							"tool_calls": [
								{
									"id": "x",
									"type": "function",
									"function": {"name": "f", "arguments": '{"a": 1}'},
								}
							],
						}
					}
				]
			}
		)
		self.assertEqual(reply.tool_calls[0]["arguments"], {"a": 1})
		bad = OpenAICompatible.from_api(
			{"choices": [{"message": {"tool_calls": [{"function": {"name": "f", "arguments": "{oops"}}]}}]}
		)
		self.assertIn("_unparsed", bad.tool_calls[0]["arguments"])
		self.assertTrue(bad.tool_calls[0]["id"])

	def test_anthropic_format(self):
		api_msgs = Anthropic.to_api(self.CHAT)
		self.assertEqual([m["role"] for m in api_msgs], ["user", "assistant", "user"])
		self.assertEqual(api_msgs[1]["content"][0]["type"], "tool_use")
		# the tool result and the next question share one user turn
		self.assertEqual([b["type"] for b in api_msgs[2]["content"]], ["tool_result", "text"])
		reply = Anthropic.from_api(
			{
				"content": [
					{"type": "text", "text": "Hi"},
					{"type": "tool_use", "id": "t1", "name": "f", "input": {"a": 1}},
				]
			}
		)
		self.assertEqual(reply.text, "Hi")
		self.assertEqual(reply.tool_calls, [{"id": "t1", "name": "f", "arguments": {"a": 1}}])
