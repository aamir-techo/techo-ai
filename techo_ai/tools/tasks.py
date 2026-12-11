"""Tasks and assignments. Works on plain ERPNext, and uses Anant's task team when Anant is installed."""

from __future__ import annotations

import frappe
from frappe.utils import get_fullname, getdate

from techo_ai.agent.audit import note_change
from techo_ai.agent.registry import ai_tool
from techo_ai.tools.records import _result


def _has_tasks() -> bool:
	return bool(frappe.db.exists("DocType", "Task"))


def _anant_on() -> bool:
	return "anant" in frappe.get_installed_apps() and frappe.get_meta("Task").has_field("anant_team")


def _describe_task(subject="", assign_to="", due_date=None, quality_inspection_template=None, **_):
	text = f"Create task “{subject}” for {get_fullname(assign_to) or assign_to}"
	if due_date:
		text += f", due {due_date}"
	if quality_inspection_template:
		text += f", with inspection “{quality_inspection_template}”"
	return text


@ai_tool(requires_confirmation=True, available=_has_tasks, describe=_describe_task)
def create_task(
	subject: str,
	assign_to: str,
	project: str | None = None,
	due_date: str | None = None,
	start_date: str | None = None,
	description: str | None = None,
	priority: str | None = None,
	quality_inspection_template: str | None = None,
) -> dict:
	"""Create one ERPNext Task and assign it to one person. For several tasks, call this once per
	task in the same reply. With Anant installed the person becomes the task's Task Owner.

	Args:
		subject: Short title of the task.
		assign_to: The user ID (email) of the person doing it. Look it up with find_people first.
		project: Optional Project ID (not its title). Look it up with search_records on Project.
		due_date: Optional expected end date, YYYY-MM-DD.
		start_date: Optional expected start date, YYYY-MM-DD.
		description: Optional details of the work.
		priority: Optional: Low, Medium, High or Urgent.
		quality_inspection_template: Optional, Anant only: the inspection template to plan on this
			task, when the person asks for QC / a quality inspection.
	"""
	user = _active_user(assign_to)
	values = {
		"doctype": "Task",
		"subject": subject.strip(),
		"project": project or None,
		"exp_end_date": getdate(due_date) if due_date else None,
		"exp_start_date": getdate(start_date) if start_date else None,
		"description": description or None,
		"priority": priority or None,
	}
	task = frappe.get_doc({k: v for k, v in values.items() if v is not None})
	if _anant_on():
		task.append(
			"anant_team",
			{
				"user": user,
				"full_name": get_fullname(user),
				"member_role": "Owner",
				"share": 100,
				"joined_via": "Assigned",
			},
		)
	task.insert()
	note_change(task, "Created")
	_assign(task, [user], subject)
	result = _result(task)
	result["assigned_to"] = user
	if quality_inspection_template:
		from techo_ai.tools.anant import add_inspection

		result["inspection"] = add_inspection(task.name, quality_inspection_template)["inspection"]
	return result


def _describe_assign(doctype="", name="", users=None, **_):
	names = ", ".join(get_fullname(u) or u for u in (users or []))
	return f"Assign {doctype} {name} to {names}"


@ai_tool(requires_confirmation=True, describe=_describe_assign)
def assign_to(doctype: str, name: str, users: list[str], note: str | None = None) -> dict:
	"""Assign any record to one or more people (ERPNext's Assigned To). They get a ToDo and a
	notification.

	Args:
		doctype: The exact DocType name, for example "Task", "Issue", "Lead".
		name: The record ID.
		users: User IDs (emails) to assign. Look them up with find_people first.
		note: Optional note shown on their ToDo.
	"""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	users = [_active_user(u) for u in users]
	_assign(doc, users, note or doc.get_title())
	return {**_result(doc), "assigned_to": users}


def _assign(doc, users: list[str], note: str | None):
	from frappe.desk.form.assign_to import add

	current = set(frappe.parse_json(frappe.db.get_value(doc.doctype, doc.name, "_assign") or "[]"))
	new = [u for u in users if u not in current]
	if new:
		add({"doctype": doc.doctype, "name": doc.name, "assign_to": new, "description": note or ""})


def _active_user(user: str) -> str:
	user = (user or "").strip()
	if not user or not frappe.db.get_value("User", {"name": user, "enabled": 1}):
		raise frappe.ValidationError(
			f"{user or 'The person'} is not an active user ID. Use find_people to get the exact user ID (their email)."
		)
	return user
