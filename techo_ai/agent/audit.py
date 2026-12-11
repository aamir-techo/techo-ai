"""A line in a record's timeline whenever the assistant creates or changes it, so anyone looking at
the record later sees that the AI did it, for whom, and in which chat."""

import frappe
from frappe import _
from frappe.utils import escape_html, get_fullname


def note_change(doc, action: str):
	chat = getattr(frappe.local, "techo_ai_chat", None)
	if not chat:
		return
	title = frappe.db.get_value("AI Chat", chat, "title") or chat
	name = frappe.db.get_single_value("AI Assistant Settings", "assistant_name") or _("AI assistant")
	doc.add_comment(
		"Info",
		_("{0} by {1} (AI assistant) for {2}, in chat {3}").format(
			action,
			escape_html(name),
			escape_html(get_fullname(frappe.session.user)),
			f'<a href="/app/ai-assistant/{chat}">{escape_html(title)}</a>',
		),
	)
