"""Notifications in Desk (the bell), and on WhatsApp for people who linked it."""

from __future__ import annotations

import frappe


def notify_users(
	users: list[str], subject: str, doctype: str | None, name: str | None, whatsapp: bool = False
):
	meta = frappe.get_meta("Notification Log")
	for user in dict.fromkeys(u for u in users if u):
		values = {
			"doctype": "Notification Log",
			"for_user": user,
			"from_user": frappe.session.user,
			"type": "Alert",
			"subject": subject,
			"title": subject,
			"document_type": doctype,
			"document_name": name,
		}
		doc = frappe.get_doc({k: v for k, v in values.items() if k == "doctype" or meta.has_field(k)})
		doc.insert(ignore_permissions=True)
		if whatsapp:
			from techo_ai.channels import whatsapp as wa

			wa.notify(user, subject)
