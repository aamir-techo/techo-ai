"""Finding the right person before assigning work to them."""

from __future__ import annotations

import frappe

from techo_ai.agent.registry import ai_tool


@ai_tool(describe=lambda name="", **_: f"Looked up \u201c{name}\u201d")
def find_people(name: str) -> list[dict]:
	"""Find site users and employees by part of their name or email. Use it to turn a name like
	"Ravi" into the exact user ID before assigning anyone. If several people match, ask which one.

	Args:
		name: Part of the person's name or email.
	"""
	text = f"%{name.strip()}%"
	people: dict[str, dict] = {}
	# the same fields the Assign To pop-up shows every desk user
	for u in frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest"]]},
		or_filters={"full_name": ["like", text], "name": ["like", text], "first_name": ["like", text]},
		fields=["name", "full_name"],
		limit=25,
	):
		people[u.name] = {"user": u.name, "full_name": u.full_name}
	if frappe.db.exists("DocType", "Employee") and frappe.has_permission("Employee", "read"):
		for e in frappe.get_list(
			"Employee",
			filters={"status": "Active"},
			or_filters={"employee_name": ["like", text], "user_id": ["like", text], "name": ["like", text]},
			fields=["name", "employee_name", "user_id", "designation", "department", "company"],
			limit=25,
		):
			row = people.setdefault(
				e.user_id or f"employee:{e.name}", {"user": e.user_id, "full_name": e.employee_name}
			)
			row.update({k: e.get(k) for k in ("designation", "department", "company") if e.get(k)})
			row["employee"] = e.name
	found = list(people.values())
	for row in found:
		if not row.get("user"):
			row["note"] = "This employee has no user login, so tasks cannot be assigned to them."
	return found or [{"note": f"Nobody matches {name!r}. Try part of the first or last name."}]


def _describe_ask(user="", question="", **_):
	return f"Ask {frappe.utils.get_fullname(user) or user}: {question[:80]}"


@ai_tool(describe=_describe_ask)
def ask_person(
	user: str, question: str, about_doctype: str | None = None, about_name: str | None = None
) -> dict:
	"""Ask a colleague for help when you are unsure how to handle something (an odd invoice, a rule
	you do not know). They get a notification and a ToDo with your question, and on WhatsApp if they
	have linked it. Their answer comes back through the person you work for, or they fix it
	themselves; do not wait for it in this chat.

	Args:
		user: The colleague's user ID. Look it up with find_people.
		question: The question, with the details they need to answer without opening the chat.
		about_doctype: Optional DocType of the record it is about.
		about_name: Optional ID of that record.
	"""
	from techo_ai.channels.notify import notify_users

	if not frappe.db.get_value("User", {"name": user, "enabled": 1}):
		raise frappe.ValidationError(f"{user} is not an active user. Use find_people to get the user ID.")
	asker = frappe.utils.get_fullname(frappe.session.user)
	text = f"Question from the AI assistant, working for {asker}: {question}"
	todo = frappe.get_doc(
		{
			"doctype": "ToDo",
			"allocated_to": user,
			"description": frappe.utils.escape_html(text),
			"reference_type": about_doctype or None,
			"reference_name": about_name or None,
			"assigned_by": frappe.session.user,
			"priority": "Medium",
		}
	)
	todo.insert(ignore_permissions=True)
	notify_users([user], text, about_doctype or "ToDo", about_name or todo.name, whatsapp=True)
	return {"asked": user, "todo": todo.name}
