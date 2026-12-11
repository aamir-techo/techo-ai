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
