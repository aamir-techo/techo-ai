"""Install and migrate: make the AI Assistant User role if it is missing. Nothing else is
changed on an existing site; the assistant stays off until a System Manager switches it on."""

import frappe

ROLE = "AI Assistant User"


def after_install():
	ensure_role()


def after_migrate():
	ensure_role()


def ensure_role():
	if frappe.db.exists("Role", ROLE):
		return
	frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(ignore_permissions=True)
