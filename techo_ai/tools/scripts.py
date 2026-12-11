"""Scripts for jobs that must come out exactly the same every time (the same invoice lines, the
same email each month). The assistant writes the script as a Frappe Server Script that stays
switched off; a System Manager reads it and switches it on. The assistant never runs code itself."""

from __future__ import annotations

from typing import Literal

import frappe
from frappe.utils import get_url_to_form

from techo_ai.agent.registry import ai_tool


def _is_admin() -> bool:
	"""Offered only to System Managers, and only when "Allow writing scripts" is on."""
	return "System Manager" in frappe.get_roles() and bool(
		frappe.db.get_single_value("AI Assistant Settings", "allow_scripts")
	)


def _describe_script(title="", script_type="", **_):
	return f"Write a {script_type} script “{title}”, switched off until an administrator checks it"


@ai_tool(requires_confirmation=True, available=_is_admin, describe=_describe_script)
def draft_server_script(
	title: str,
	script_type: Literal["Scheduler Event", "API", "DocType Event"],
	script: str,
	reference_doctype: str | None = None,
	doctype_event: str | None = None,
	event_frequency: str | None = None,
	api_method: str | None = None,
) -> dict:
	"""Write a Frappe Server Script for a job that must run exactly the same way every time. It is
	saved switched off: a System Manager reads it, tests it, then switches it on. Server Scripts are
	restricted Python: use frappe.get_doc, frappe.get_all, frappe.db.get_value and doc.insert or
	doc.save; no imports.

	Args:
		title: Name of the script, for example "Monthly retainer invoices".
		script_type: "Scheduler Event" for a timed job, "DocType Event" to react to a record being
			saved, or "API" for a method someone calls.
		script: The Python code.
		reference_doctype: For DocType Event: the DocType it reacts to.
		doctype_event: For DocType Event: for example "After Insert", "Before Save", "On Submit".
		event_frequency: For Scheduler Event: "Daily", "Weekly", "Monthly", "Hourly" or "Cron".
		api_method: For API: the method name.
	"""
	if frappe.db.exists("Server Script", title):
		raise frappe.ValidationError(f"A Server Script called {title} already exists. Pick another title.")
	doc = frappe.get_doc(
		{
			"doctype": "Server Script",
			"name": title,
			"__newname": title,
			"script_type": script_type,
			"script": script,
			"disabled": 1,
			"reference_doctype": reference_doctype,
			"doctype_event": doctype_event,
			"event_frequency": event_frequency,
			"api_method": api_method,
		}
	)
	doc.insert()
	from techo_ai.agent.audit import note_change

	note_change(doc, "Written")
	return {
		"script": doc.name,
		"status": "Saved switched off. A System Manager must read it and switch it on.",
		"link": get_url_to_form("Server Script", doc.name),
	}
