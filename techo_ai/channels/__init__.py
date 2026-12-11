"""Where a chat's results go when a run stops: the chat screen updates by itself; WhatsApp chats
and scheduled jobs are told here."""

import frappe


def after_run(chat):
	channel = chat.get("channel") or "Desk"
	if channel == "WhatsApp":
		from techo_ai.channels import whatsapp

		whatsapp.report(chat)
	elif channel == "Scheduled":
		from techo_ai import scheduling

		scheduling.report(chat)
	if not frappe.flags.in_test:
		frappe.db.commit()
