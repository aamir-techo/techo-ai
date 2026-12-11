"""Saved procedures: how this company wants a kind of job done, in plain steps. The assistant reads
the approved ones when a request matches, and offers to save a new one after a job goes well. A
saved procedure starts as a draft and is used only after a System Manager approves it, so what the
assistant "learns" is always reviewed and kept in ERPNext."""

from __future__ import annotations

import frappe
from frappe.utils import get_url_to_form

from techo_ai.agent.registry import ai_tool


@ai_tool(describe=lambda title="", **_: f"Read procedure “{title}”")
def read_procedure(title: str) -> dict:
	"""Read an approved procedure in full before doing a job it covers. The list of approved
	procedures is in your instructions.

	Args:
		title: The procedure's title.
	"""
	name = frappe.db.get_value(
		"AI Procedure", {"title": title, "status": "Approved"}, "name"
	) or frappe.db.get_value("AI Procedure", {"title": ["like", f"%{title}%"], "status": "Approved"}, "name")
	if not name:
		raise frappe.DoesNotExistError(f"There is no approved procedure called {title}.")
	doc = frappe.get_doc("AI Procedure", name)
	return {"title": doc.title, "when_to_use": doc.when_to_use, "steps": doc.steps}


def _describe_save(title="", **_):
	return f"Save procedure “{title}” for an administrator to approve"


@ai_tool(requires_confirmation=True, describe=_describe_save)
def save_procedure(title: str, when_to_use: str, steps: str) -> dict:
	"""Save how a job was done as a procedure, for next time. It is saved as a draft and used only
	after a System Manager approves it. Write steps someone else could follow exactly: which
	records to look up, which fields to fill and with what, the checks to make, and the rules that
	came up in the chat. Use the record types and field names you actually used.

	Args:
		title: Short name, for example "Purchase invoice from an emailed bill".
		when_to_use: One sentence on which requests it covers.
		steps: Numbered steps, in Markdown.
	"""
	existing = frappe.db.get_value("AI Procedure", {"title": title}, ["name", "status"], as_dict=True)
	if existing and existing.status == "Approved":
		doc = frappe.get_doc(
			{
				"doctype": "AI Procedure",
				"title": f"{title} (new version)",
				"when_to_use": when_to_use,
				"steps": steps,
			}
		)
	elif existing:
		doc = frappe.get_doc("AI Procedure", existing.name)
		doc.update({"when_to_use": when_to_use, "steps": steps})
	else:
		doc = frappe.get_doc(
			{"doctype": "AI Procedure", "title": title, "when_to_use": when_to_use, "steps": steps}
		)
	doc.status = "Draft"
	doc.source_chat = getattr(frappe.local, "techo_ai_chat", None)
	doc.flags.ignore_permissions = True  # anyone using the assistant may propose; only admins approve
	doc.save()
	from techo_ai.channels.notify import notify_users

	notify_users(
		_system_managers(),
		f"New AI procedure to review: {doc.title}",
		"AI Procedure",
		doc.name,
	)
	return {
		"procedure": doc.title,
		"status": "Draft, waiting for a System Manager to approve",
		"link": get_url_to_form("AI Procedure", doc.name),
	}


def _system_managers() -> list[str]:
	users = frappe.get_all(
		"Has Role", filters={"role": "System Manager", "parenttype": "User"}, pluck="parent", distinct=True
	)
	return [
		u for u in users if u not in ("Administrator", "Guest") and frappe.db.get_value("User", u, "enabled")
	][:10]
