"""Tests for 0.2: totals, reports, history, email, files, procedures, asking a colleague, scripts,
scheduled jobs and WhatsApp. The fake model from test_techo_ai stands in for the real one, and
WhatsApp's API is replaced by a recorder, so nothing leaves the test site."""

import base64
import hashlib
import hmac
import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime
from werkzeug.test import EnvironBuilder

from techo_ai import api, scheduling
from techo_ai.agent import prompt, providers, registry, runner
from techo_ai.agent.chat import add_turn, new_chat
from techo_ai.agent.providers import Anthropic, OpenAICompatible, Reply
from techo_ai.channels import whatsapp
from techo_ai.tests.test_techo_ai import FakeModel, call, make_user

# a one-pixel PNG
PNG = base64.b64decode(
	"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def make_pdf(text: str) -> bytes:
	"""A minimal one-page PDF with a line of text."""
	stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
	objects = [
		b"<< /Type /Catalog /Pages 2 0 R >>",
		b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
		b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
		b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
		b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
	]
	out = b"%PDF-1.4\n"
	offsets = []
	for i, obj in enumerate(objects, 1):
		offsets.append(len(out))
		out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
	xref = len(out)
	out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
	for off in offsets:
		out += f"{off:010d} 00000 n \n".encode()
	out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
	return out


def make_file(name: str, content: bytes) -> str:
	f = frappe.get_doc({"doctype": "File", "file_name": name, "is_private": 1, "content": content})
	f.insert(ignore_permissions=True)
	return f.file_url


class Base(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		settings = frappe.get_single("AI Assistant Settings")
		settings.update(
			{
				"enabled": 1,
				"provider": "OpenAI compatible",
				"base_url": "http://fake.local/v1",
				"model": "fake",
				"ask_before_changes": 1,
				"assistant_name": "Donna",
				"allow_submit": 0,
			}
		)
		settings.save()
		cls.ravi = make_user("ravi.ai.test@example.com", ["Projects User", "AI Assistant User"], "Ravi")
		cls.priya = make_user("priya.ai.test@example.com", ["Projects User"], "Priya")

	def setUp(self):
		frappe.set_user("Administrator")

	def run_script(self, chat, script, decisions=()):
		model = FakeModel(script)
		with patch.object(providers, "from_settings", return_value=model):
			runner.run(chat.name)
			for decision in decisions:
				self.assertEqual(frappe.db.get_value("AI Chat", chat.name, "status"), runner.WAITING)
				runner.run(chat.name, decision=decision)
		return frappe.get_doc("AI Chat", chat.name), model

	def chat_with(self, text, script, decisions=(), **values):
		chat = new_chat(text, **values)
		add_turn(chat, text)
		return self.run_script(chat, script, decisions)


class TestTotalsReportsHistory(Base):
	def test_totals_by_group(self):
		from techo_ai.tools.lookup import total_records

		tag = frappe.generate_hash(length=6)
		for priority, hours in (("High", 2), ("High", 3), ("Low", 4)):
			frappe.get_doc(
				{
					"doctype": "Task",
					"subject": f"Totals {tag}",
					"priority": priority,
					"expected_time": hours,
					"anant_team": [{"user": self.ravi, "member_role": "Owner", "share": 100}],
				}
			).insert()
		rows = total_records(
			"Task", ["expected_time"], json.dumps({"subject": f"Totals {tag}"}), group_by="priority"
		)
		by = {r["priority"]: r for r in rows}
		self.assertEqual(float(by["High"]["total_expected_time"]), 5)
		self.assertEqual(by["High"]["count"], 2)
		self.assertEqual(float(by["Low"]["total_expected_time"]), 4)
		overall = total_records("Task", ["expected_time"], json.dumps({"subject": f"Totals {tag}"}))
		self.assertEqual(float(overall["total_expected_time"]), 9)
		with self.assertRaises(ValueError):
			total_records("Task", ["subject"])  # not a number field

	def test_reports(self):
		from techo_ai.tools.reports import find_report, run_report

		self.assertTrue(any(r["name"] == "Permitted Documents For User" for r in find_report("Permitted")))
		out = run_report(
			"Permitted Documents For User", json.dumps({"user": "Administrator", "doctype": "Role"})
		)
		self.assertGreater(out["row_count"], 0)
		self.assertLessEqual(len(out["rows"]), 30)

	def test_changes_are_noted_on_the_record(self):
		from techo_ai.tools.history import record_history

		subject = f"Audit {frappe.generate_hash(length=6)}"
		chat, _m = self.chat_with(
			"make it",
			[Reply(tool_calls=[call("create_task", subject=subject, assign_to=self.ravi)]), Reply(text="ok")],
			decisions=["approve"],
		)
		task = frappe.db.get_value("Task", {"subject": subject})
		history = record_history("Task", task)
		notes = [n["text"] for n in history["timeline"] if n["type"] == "Info"]
		self.assertTrue(any("Donna (AI assistant)" in n and chat.title in n for n in notes), notes)

	def test_submit_only_when_allowed(self):
		self.assertNotIn("submit_record", registry.get_tools())
		frappe.db.set_single_value("AI Assistant Settings", "allow_submit", 1)
		try:
			self.assertIn("submit_record", registry.get_tools())
			from techo_ai.tools.records import submit_record

			task = frappe.get_all("Task", limit=1, pluck="name")[0]
			with self.assertRaises(frappe.ValidationError):
				submit_record("Task", task)  # Tasks are not submitted
		finally:
			frappe.db.set_single_value("AI Assistant Settings", "allow_submit", 0)


class TestEmailAndFiles(Base):
	def test_email_always_waits_even_when_changes_are_automatic(self):
		if not frappe.db.exists("Email Account", {"default_outgoing": 1}):
			acc = frappe.get_doc(
				{
					"doctype": "Email Account",
					"email_account_name": "Techo AI test outgoing",
					"email_id": "donna.test@example.com",
					"enable_outgoing": 1,
					"default_outgoing": 1,
					"smtp_server": "localhost",
					"smtp_port": 25,
					"no_smtp_authentication": 1,
				}
			)
			acc.flags.ignore_validate = True
			acc.insert(ignore_permissions=True)
		subject = f"Auto task {frappe.generate_hash(length=6)}"
		chat, _m = self.chat_with(
			"job",
			[
				Reply(
					tool_calls=[
						call("create_task", subject=subject, assign_to=self.ravi),
						call(
							"send_email",
							to=["customer@example.com"],
							subject="Your invoice",
							message="Hello, it is overdue.",
						),
					]
				),
				Reply(text="Done."),
			],
			decisions=["approve"],
			auto_approve=1,
		)
		# the task was made straight away; only the email waited, and went once approved
		outcomes = [(m.tool_name, m.outcome) for m in chat.messages if m.role == "tool"]
		self.assertEqual(outcomes, [("create_task", "Done"), ("send_email", "Done")])
		comm = frappe.get_all(
			"Communication",
			filters={"subject": "Your invoice", "recipients": ["like", "%customer@example.com%"]},
			fields=["content"],
		)
		self.assertTrue(comm)
		self.assertIn("Donna, the AI assistant", comm[0].content)

	def test_inbox(self):
		from techo_ai.tools.email import list_emails, read_email

		comm = frappe.get_doc(
			{
				"doctype": "Communication",
				"communication_type": "Communication",
				"communication_medium": "Email",
				"sent_or_received": "Received",
				"subject": "Zoom invoice INV-77",
				"sender": "billing@zoom.example",
				"content": "<p>Your invoice for <b>December</b>.</p><p>Total 1,499</p>",
			}
		).insert(ignore_permissions=True)
		found = list_emails(text="Zoom")
		self.assertIn(comm.name, [r["name"] for r in found])
		mail = read_email(comm.name)
		self.assertIn("December", mail["text"])
		self.assertNotIn("<b>", mail["text"])

	def test_read_files(self):
		from techo_ai.tools.files import read_file

		self.assertIn("pump,2", read_file(make_file("items.csv", b"item,qty\npump,2\n")))
		self.assertIn(
			"Invoice 4471 total 1499",
			read_file(make_file("bill.pdf", make_pdf("Invoice 4471 total 1499 " * 5))),
		)
		shown = read_file(make_file("photo.png", PNG))
		self.assertEqual(shown["_files"][0].mime, "image/png")

	def test_images_reach_the_model(self):
		url = make_file("receipt.png", PNG)

		def check(messages):
			tool = [m for m in messages if m["role"] == "tool"][-1]
			self.assertEqual(tool["media"][0]["mime"], "image/png")
			self.assertEqual(base64.b64decode(tool["media"][0]["data"]), PNG)
			return Reply(text="It is a receipt.")

		self.chat_with("read it", [Reply(tool_calls=[call("read_file", file=url)]), check])

	def test_file_formats_for_providers(self):
		chat = [
			{"role": "user", "content": "read"},
			{
				"role": "assistant",
				"content": "",
				"tool_calls": [{"id": "a", "name": "read_file"}, {"id": "b", "name": "read_file"}],
			},
			{
				"role": "tool",
				"tool_call_id": "a",
				"name": "read_file",
				"content": "Image x",
				"media": [{"mime": "image/png", "data": "AAA", "name": "x.png"}],
			},
			{
				"role": "tool",
				"tool_call_id": "b",
				"name": "read_file",
				"content": "PDF y",
				"media": [{"mime": "application/pdf", "data": "BBB", "name": "y.pdf"}],
			},
		]
		msgs = OpenAICompatible.to_api("s", chat)
		# both tool results first, then one user message carrying the files
		self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "tool", "tool", "user"])
		parts = msgs[-1]["content"]
		self.assertEqual(parts[1]["image_url"]["url"], "data:image/png;base64,AAA")
		self.assertEqual(parts[2]["file"]["file_data"], "data:application/pdf;base64,BBB")
		msgs = Anthropic.to_api(chat)
		blocks = msgs[-1]["content"]
		self.assertEqual(blocks[0]["content"][1]["type"], "image")
		self.assertEqual(blocks[1]["content"][1]["type"], "document")

	def test_uploaded_files_are_attached_to_the_chat(self):
		url = make_file("upload.csv", b"a,b\n1,2\n")
		model = FakeModel([Reply(text="Got it")])
		with patch.object(runner, "enqueue"), patch.object(providers, "from_settings", return_value=model):
			name = api.send_message("see file", files=json.dumps([url]))
			runner.run(name)
		self.assertEqual(frappe.db.get_value("File", {"file_url": url}, "attached_to_name"), name)
		self.assertIn(url, model.seen[0]["messages"][0]["content"])


class TestLearningAndHelp(Base):
	def test_procedures_need_approval(self):
		from techo_ai.tools.procedures import read_procedure, save_procedure

		title = f"Zoom bills {frappe.generate_hash(length=5)}"
		frappe.set_user(self.ravi)
		saved = save_procedure(title, "Bills emailed by Zoom", "1. Read the PDF\n2. Make a Purchase Invoice")
		self.assertIn("Draft", saved["status"])
		name = frappe.db.get_value("AI Procedure", {"title": title})
		doc = frappe.get_doc("AI Procedure", name)
		doc.status = "Approved"
		with self.assertRaises(frappe.PermissionError):
			doc.save(ignore_permissions=True)  # only a System Manager approves
		with self.assertRaises(frappe.DoesNotExistError):
			read_procedure(title)
		frappe.set_user("Administrator")
		doc = frappe.get_doc("AI Procedure", name)
		doc.status = "Approved"
		doc.save()
		self.assertEqual(doc.approved_by, "Administrator")
		self.assertIn("Make a Purchase Invoice", read_procedure(title)["steps"])
		text = prompt.system_prompt(frappe.get_single("AI Assistant Settings"), registry.get_tools())
		self.assertIn(f"- {title}: Bills emailed by Zoom", text)
		self.assertIn("You are Donna", text)

	def test_ask_person(self):
		from techo_ai.tools.people import ask_person

		out = ask_person(self.priya, "Is the Aurora invoice disputed?", "User", self.priya)
		todo = frappe.get_doc("ToDo", out["todo"])
		self.assertEqual(todo.allocated_to, self.priya)
		self.assertIn("Aurora", todo.description)
		self.assertTrue(frappe.db.exists("Notification Log", {"for_user": self.priya}))
		self.assertFalse(registry.get_tools()["ask_person"].changes_data)

	def test_scripts_are_saved_switched_off(self):
		from techo_ai.tools.scripts import draft_server_script

		frappe.db.set_single_value("AI Assistant Settings", "allow_scripts", 1)
		self.addCleanup(frappe.db.set_single_value, "AI Assistant Settings", "allow_scripts", 0)

		title = f"Retainers {frappe.generate_hash(length=5)}"
		draft_server_script(
			title,
			"API",
			"frappe.response['message'] = 'ok'",
			api_method=f"retainers_{frappe.generate_hash(length=5)}",
		)
		self.assertEqual(frappe.db.get_value("Server Script", title, "disabled"), 1)
		frappe.set_user(self.ravi)
		self.assertNotIn("draft_server_script", registry.get_tools())


class TestScheduledJobs(Base):
	def make_job(self, **values):
		job = frappe.get_doc(
			{
				"doctype": "AI Scheduled Job",
				"title": f"Overdue check {frappe.generate_hash(length=5)}",
				"instructions": "Check overdue tasks.",
				"frequency": "Every day",
				"at_time": "09:30:00",
				"run_as": self.ravi,
				**values,
			}
		)
		return job.insert()

	def test_timetables(self):
		job = frappe._dict(frequency="Every week", at_time="08:15:00", weekday="Sunday")
		self.assertEqual(scheduling.cron_for(job), "15 8 * * 0")
		job.update(frequency="Every weekday")
		self.assertEqual(scheduling.cron_for(job), "15 8 * * 1-5")
		job.update(frequency="Every month", day_of_month=31)
		self.assertEqual(scheduling.cron_for(job), "15 8 28 * *")
		saved = self.make_job()
		self.assertEqual(saved.cron, "30 9 * * *")
		self.assertGreater(saved.next_run, now_datetime())

	def test_due_jobs_start_once(self):
		job = self.make_job()
		frappe.db.set_value("AI Scheduled Job", job.name, "next_run", add_to_date(now_datetime(), minutes=-1))
		with patch("frappe.enqueue") as enqueue:
			scheduling.run_due_jobs()
			scheduling.run_due_jobs()
		started = [c for c in enqueue.call_args_list if c.kwargs.get("name") == job.name]
		self.assertEqual(len(started), 1)
		self.assertGreater(frappe.db.get_value("AI Scheduled Job", job.name, "next_run"), now_datetime())

	def test_run_waits_for_approval_and_tells_the_user(self):
		job = self.make_job(model="cheap-model")
		subject = f"From job {frappe.generate_hash(length=5)}"
		model = FakeModel([Reply(tool_calls=[call("create_task", subject=subject, assign_to=self.ravi)])])
		with patch.object(providers, "from_settings", return_value=model) as made:
			scheduling.run_job(job.name)
		self.assertEqual(made.call_args.kwargs.get("model"), "cheap-model")
		job.reload()
		chat = frappe.get_doc("AI Chat", job.last_chat)
		self.assertEqual((chat.channel, chat.user, chat.status), ("Scheduled", self.ravi, runner.WAITING))
		self.assertEqual(job.last_result, "Waiting for approval")
		self.assertFalse(frappe.db.exists("Task", {"subject": subject}))
		self.assertTrue(
			frappe.db.exists("Notification Log", {"for_user": self.ravi, "document_name": chat.name})
		)
		self.assertIn("nobody is reading", model.seen[0]["system"])

	def test_run_without_asking(self):
		job = self.make_job(changes="Make changes without asking")
		subject = f"Auto job {frappe.generate_hash(length=5)}"
		model = FakeModel(
			[
				Reply(tool_calls=[call("create_task", subject=subject, assign_to=self.ravi)]),
				Reply(text="Made one task."),
			]
		)
		with patch.object(providers, "from_settings", return_value=model):
			scheduling.run_job(job.name)
		self.assertTrue(frappe.db.exists("Task", {"subject": subject}))
		self.assertEqual(frappe.db.get_value("AI Scheduled Job", job.name, "last_result"), "Made one task.")


class TestWhatsApp(Base):
	PHONE = "919800000001"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		s = frappe.get_single("AI Assistant Settings")
		s.update(
			{
				"whatsapp_enabled": 1,
				"whatsapp_phone_number_id": "1234",
				"whatsapp_business_number": "+91 98000 00000",
				"whatsapp_access_token": "token",
				"whatsapp_app_secret": "secret",
				"whatsapp_verify_token": "verify-me",
			}
		)
		s.save()

	def setUp(self):
		super().setUp()
		self.sent = []
		patcher = patch.object(whatsapp, "_post", side_effect=lambda body: self.sent.append(body) or {})
		patcher.start()
		self.addCleanup(patcher.stop)

	def message(self, text=None, button=None):
		msg = {"from": self.PHONE, "id": frappe.generate_hash(), "type": "text", "text": {"body": text}}
		if button:
			msg = {
				"from": self.PHONE,
				"id": frappe.generate_hash(),
				"type": "interactive",
				"interactive": {"type": "button_reply", "button_reply": {"id": button}},
			}
		return msg

	def link(self):
		frappe.set_user(self.ravi)
		code = whatsapp.make_link_code()["code"]
		frappe.set_user("Guest")
		whatsapp.handle_message(self.message(f"link {code}"), "Ravi K")
		frappe.set_user("Administrator")

	def test_webhook_checks_meta(self):
		def call_webhook(method, **kw):
			frappe.local.request = EnvironBuilder(method=method, **kw).get_request()
			return whatsapp.webhook()

		ok = call_webhook(
			"GET",
			query_string={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"},
		)
		self.assertEqual(ok.get_data(as_text=True), "42")
		self.assertEqual(
			call_webhook(
				"GET", query_string={"hub.mode": "subscribe", "hub.verify_token": "no", "hub.challenge": "42"}
			).status_code,
			403,
		)
		body = json.dumps({"entry": [{"changes": [{"value": {"messages": [self.message("hi")]}}]}]}).encode()
		self.assertEqual(
			call_webhook("POST", data=body, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code, 403
		)
		sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
		with patch("frappe.enqueue") as enqueue:
			self.assertEqual(
				call_webhook("POST", data=body, headers={"X-Hub-Signature-256": sig}).status_code, 200
			)
			call_webhook("POST", data=body, headers={"X-Hub-Signature-256": sig})  # Meta retrying
		self.assertEqual(enqueue.call_count, 1)

	def test_unlinked_numbers_only_get_instructions(self):
		frappe.set_user("Guest")
		whatsapp.handle_message(
			{"from": "919811111111", "id": "x1", "type": "text", "text": {"body": "show invoices"}}
		)
		self.assertIn("Connect WhatsApp", self.sent[-1]["text"]["body"])

	def test_chat_and_approval_on_whatsapp(self):
		self.link()
		self.assertEqual(frappe.db.get_value("AI WhatsApp Link", {"phone": self.PHONE}, "user"), self.ravi)
		self.assertIn("Linked to Ravi", self.sent[-1]["text"]["body"])
		subject = f"WA task {frappe.generate_hash(length=5)}"
		model = FakeModel(
			[
				Reply(
					text="I will make it.",
					tool_calls=[call("create_task", subject=subject, assign_to=self.ravi)],
				),
				Reply(text="Made **one** task."),
			]
		)
		with patch.object(providers, "from_settings", return_value=model):
			frappe.set_user("Guest")
			whatsapp.handle_message(self.message("make a task"))
			buttons = self.sent[-1]
			self.assertEqual(buttons["type"], "interactive")
			approve = buttons["interactive"]["action"]["buttons"][0]["reply"]["id"]
			self.assertTrue(approve.startswith("approve:"))
			self.assertIn(subject, buttons["interactive"]["body"]["text"])
			# a stray message does not drop the waiting change
			frappe.set_user("Guest")
			whatsapp.handle_message(self.message("ok"))
			self.assertEqual(self.sent[-1]["type"], "interactive")
			frappe.set_user("Guest")
			whatsapp.handle_message(self.message(button=approve))
		self.assertTrue(frappe.db.exists("Task", {"subject": subject}))
		self.assertEqual(self.sent[-1]["text"]["body"], "Made *one* task.")
		chat = frappe.db.get_value("AI WhatsApp Link", {"phone": self.PHONE}, "current_chat")
		self.assertEqual(frappe.db.get_value("AI Chat", chat, "user"), self.ravi)

	def test_outside_the_24_hour_window_a_template_is_used(self):
		self.link()
		frappe.db.set_value(
			"AI WhatsApp Link", {"phone": self.PHONE}, "last_inbound", add_to_date(now_datetime(), days=-2)
		)
		frappe.db.set_single_value("AI Assistant Settings", "whatsapp_template", "ai_update")
		whatsapp.notify(self.ravi, "Your job needs approval")
		self.assertEqual(self.sent[-1]["type"], "template")
		self.assertEqual(
			self.sent[-1]["template"]["components"][0]["parameters"][0]["text"], "Your job needs approval"
		)

	def test_whatsapp_text(self):
		text = whatsapp.to_whatsapp_text(
			"**Overdue**\n\n| Invoice | Due |\n|---|---|\n| SI-1 | 3 Dec |\n\nThanks"
		)
		self.assertIn("*Overdue*", text)
		self.assertIn("```| Invoice | Due |\n| SI-1 | 3 Dec |```", text)
