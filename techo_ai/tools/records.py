"""Tools that change records of any DocType. They ask for approval first, and Frappe's own
permission checks and validations apply exactly as they do on the form."""

from __future__ import annotations

import frappe
from frappe.utils import get_url_to_form

from techo_ai.agent.audit import note_change
from techo_ai.agent.registry import ai_tool, parse_json_arg

# Record types the assistant never creates or changes. Whole modules are closed: site set-up and
# people's access (Core), customization and code (Custom), outside connections (Integrations), email
# set-up and alerts (Email), workflows, automation, print formats and the public website. So is every
# settings record (single DocTypes) and the assistant's own records. People change these in Desk.
BLOCKED_MODULES = {
	"Core",
	"Custom",
	"Integrations",
	"Email",
	"Workflow",
	"Automation",
	"Printing",
	"Website",
	"Techo AI",
}
BLOCKED_DOCTYPES = {
	"Workspace",
	"Number Card",
	"Dashboard Chart",
	"Dashboard",
	"Kanban Board",
	"Bulk Update",
	"System Console",
}
NEVER_SET = {"doctype", "name", "docstatus", "owner", "creation", "modified", "modified_by", "idx"}


def is_blocked(doctype: str) -> bool:
	if not frappe.db.exists("DocType", doctype):
		return True
	meta = frappe.get_meta(doctype)
	return bool(
		doctype in BLOCKED_DOCTYPES or meta.module in BLOCKED_MODULES or meta.issingle or meta.istable
	)


def _check_allowed(doctype: str):
	if is_blocked(doctype):
		raise frappe.PermissionError(
			f"The assistant does not create or change {doctype} records. Do this in Desk."
		)


def _result(doc) -> dict:
	return {
		"doctype": doc.doctype,
		"name": doc.name,
		"title": doc.get_title() if hasattr(doc, "get_title") else doc.name,
		"link": get_url_to_form(doc.doctype, doc.name),
	}


def _describe_create(doctype: str, values: str | dict = "") -> str:
	data = parse_json_arg(values, "values")
	shown = ", ".join(f"{k}: {v}" for k, v in list(data.items())[:6] if not isinstance(v, list))
	return f"Create {doctype}" + (f" ({shown})" if shown else "")


@ai_tool(requires_confirmation=True, describe=_describe_create)
def create_record(doctype: str, values: str) -> dict:
	"""Create a new record of any DocType (except site set-up and user access). Check the fields
	with describe_doctype first. The record is saved as a draft; it is never submitted.

	Args:
		doctype: The exact DocType name, for example "ToDo", "Project", "Lead", "Sales Order".
		values: JSON object of field values. Child table rows go in a list under the table's field
			name, for example {"customer": "CUST-0001", "items": [{"item_code": "PUMP-01", "qty": 2}]}.
	"""
	_check_allowed(doctype)
	data = {k: v for k, v in parse_json_arg(values, "values").items() if k not in NEVER_SET}
	doc = frappe.get_doc({"doctype": doctype, **data})
	doc.insert()
	note_change(doc, "Created")
	return _result(doc)


def _describe_update(doctype: str, name: str, values: str | dict = "") -> str:
	data = parse_json_arg(values, "values")
	shown = ", ".join(f"{k} → {v}" for k, v in list(data.items())[:6] if not isinstance(v, list))
	return f"Change {doctype} {name}" + (f": {shown}" if shown else "")


@ai_tool(requires_confirmation=True, describe=_describe_update)
def update_record(doctype: str, name: str, values: str) -> dict:
	"""Change fields on an existing record. Only the fields given change.

	Args:
		doctype: The exact DocType name.
		name: The record ID.
		values: JSON object of the fields to change, for example {"status": "Completed", "priority": "High"}.
	"""
	_check_allowed(doctype)
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("write")
	data = {k: v for k, v in parse_json_arg(values, "values").items() if k not in NEVER_SET}
	if not data:
		raise ValueError("No fields to change were given.")
	doc.update(data)
	doc.save()
	note_change(doc, "Changed")
	return _result(doc)


@ai_tool(
	requires_confirmation=True,
	describe=lambda doctype="", name="", comment="": f"Comment on {doctype} {name}: {comment[:80]}",
)
def add_comment(doctype: str, name: str, comment: str) -> dict:
	"""Add a comment to a record's timeline, as the person chatting.

	Args:
		doctype: The exact DocType name.
		name: The record ID.
		comment: The comment text.
	"""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	doc.add_comment("Comment", frappe.utils.escape_html(comment))
	return _result(doc)


def _submit_allowed() -> bool:
	return bool(frappe.db.get_single_value("AI Assistant Settings", "allow_submit"))


@ai_tool(
	requires_confirmation=True,
	available=_submit_allowed,
	describe=lambda doctype="", name="", **_: f"Submit {doctype} {name}",
)
def submit_record(doctype: str, name: str) -> dict:
	"""Submit a draft document (for example a Sales Invoice, Payment Entry or Journal Entry), which
	posts it to the books. Check the draft first with get_record. Only offered when an
	administrator allows submitting in AI Assistant Settings.

	Args:
		doctype: The exact DocType name.
		name: The draft's ID.
	"""
	_check_allowed(doctype)
	doc = frappe.get_doc(doctype, name)
	if not frappe.get_meta(doctype).is_submittable:
		raise frappe.ValidationError(f"{doctype} records are not submitted; they are saved as they are.")
	if doc.docstatus != 0:
		raise frappe.ValidationError(f"{doctype} {name} is not a draft.")
	doc.check_permission("submit")
	doc.submit()
	note_change(doc, "Submitted")
	return _result(doc)
