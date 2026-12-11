"""Row-level access for the assistant's records: a person sees only their own chats and usage, in
Desk lists, reports and the REST API alike. System Managers see all of them (for audits).

The role permission on AI Chat already limits AI Assistant Users to records they own; these hooks
go by the chat's user instead of its creator, and also cover anyone given access some other way."""

import frappe

ADMIN = "System Manager"


def _own_rows(doctype: str, user: str | None) -> str:
	user = user or frappe.session.user
	if user == "Administrator" or ADMIN in frappe.get_roles(user):
		return ""
	return f"`tab{doctype}`.`user` = {frappe.db.escape(user)}"


def chat_query(user: str | None = None) -> str:
	return _own_rows("AI Chat", user)


def usage_query(user: str | None = None) -> str:
	return _own_rows("AI Usage Log", user)


def own_record(doc, ptype: str | None = None, user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator" or ADMIN in frappe.get_roles(user):
		return True
	return doc.get("user") == user
