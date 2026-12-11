"""Starting a turn in a chat: the same for the chat screen, WhatsApp and scheduled jobs."""

from __future__ import annotations

import json

import frappe
from frappe import _

from techo_ai.agent import runner


def new_chat(title: str, channel: str = "Desk", **values):
	doc = frappe.get_doc(
		{
			"doctype": "AI Chat",
			"user": frappe.session.user,
			"title": make_title(title),
			"channel": channel,
			**values,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc


def add_turn(doc, text: str, files: list[str] | None = None):
	"""Add the person's message (and any files they attached) and mark the chat as thinking. The
	caller then runs the loop, in a job (runner.enqueue) or straight away if it already is one."""
	if doc.status == runner.THINKING:
		frappe.throw(_("The assistant is still working on your last message. Wait for it to finish."))
	if doc.status == runner.WAITING and doc.pending_calls:
		# a new message instead of a decision: the waiting changes are not made
		for call in json.loads(doc.pending_calls):
			runner.add_message(
				doc,
				"tool",
				runner.NOT_DONE_TEXT,
				tool_call_id=call["id"],
				tool_name=call["name"],
				outcome="Declined",
			)
		doc.pending_calls = None
	attached = attach_files(doc, files or [])
	if attached:
		text += "\n\n" + "\n".join(f"[Attached file: {f['file_name']} ({f['file_url']})]" for f in attached)
	runner.add_message(doc, "user", text)
	doc.status = runner.THINKING
	doc.error = None
	doc.flags.ignore_permissions = True
	doc.save()


def attach_files(doc, files: list[str]) -> list[dict]:
	"""Files the person uploaded for this message become attachments of the chat. Only their own
	uploads, or files they may read, can be attached."""
	out = []
	for url in files:
		name = frappe.db.get_value("File", {"file_url": url}, "name")
		if not name:
			continue
		f = frappe.get_doc("File", name)
		if f.owner != frappe.session.user and not frappe.has_permission("File", "read", doc=f):
			continue
		if not f.attached_to_doctype:
			f.attached_to_doctype, f.attached_to_name = "AI Chat", doc.name
			f.flags.ignore_permissions = True
			f.save()
		out.append({"file_name": f.file_name, "file_url": f.file_url})
	return out


def make_title(text: str) -> str:
	line = (text or "").strip().splitlines()[0] if (text or "").strip() else _("Chat")
	return line if len(line) <= 60 else line[:57].rstrip() + "..."
