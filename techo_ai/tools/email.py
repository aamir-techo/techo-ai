"""Email: send from the site's outgoing email account (always after approval, and always signed as
the AI assistant), and read the emails ERPNext has received."""

from __future__ import annotations

import re

import frappe
from frappe.utils import add_days, escape_html, get_fullname, now_datetime, strip_html

from techo_ai.agent.registry import ai_tool


def signature() -> str:
	settings = frappe.get_single("AI Assistant Settings")
	text = (settings.get("email_signature") or "").strip()
	if text:
		return text
	name = settings.get("assistant_name") or "the AI assistant"
	company = (
		frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company") or ""
	)
	who = get_fullname(frappe.session.user)
	return f"Sent by {name}, the AI assistant{' of ' + company if company else ''}, on behalf of {who}."


def _describe_email(to=None, subject="", **_):
	people = ", ".join(to or []) if isinstance(to, list) else str(to or "")
	return f"Send email to {people}: “{subject}”"


@ai_tool(always_confirm=True, describe=_describe_email)
def send_email(
	to: list[str],
	subject: str,
	message: str,
	cc: list[str] | None = None,
	reference_doctype: str | None = None,
	reference_name: str | None = None,
) -> dict:
	"""Send an email from the site's email account. It always waits for the person to approve the
	exact text first, and a line saying it was sent by the AI assistant is added at the end. When
	the email is about a record (an invoice, a customer, a lead), give it as the reference, so the
	email shows on that record's timeline.

	Args:
		to: Email addresses. Look up a customer's or contact's email first; never guess one.
		subject: The subject line.
		message: The body, in plain text (Markdown is fine). Do not add a signature.
		cc: Optional addresses to copy.
		reference_doctype: Optional DocType the email is about, for example "Sales Invoice".
		reference_name: The ID of that record.
	"""
	from frappe.core.doctype.communication.email import make

	to = [_valid(a) for a in (to if isinstance(to, list) else [to])]
	cc = [_valid(a) for a in (cc or [])]
	if reference_doctype and reference_name:
		ref = frappe.get_doc(reference_doctype, reference_name)
		ref.check_permission("read")
	else:
		reference_doctype = reference_name = None
	body = (
		frappe.utils.md_to_html(message)
		+ f"<p style='color:#888;font-size:12px'>{escape_html(signature())}</p>"
	)
	result = make(
		doctype=reference_doctype,
		name=reference_name,
		content=body,
		subject=subject,
		recipients=", ".join(to),
		cc=", ".join(cc) if cc else None,
		send_email=True,
	)
	return {"sent_to": to, "cc": cc, "subject": subject, "communication": result.get("name")}


def _valid(address: str) -> str:
	address = (address or "").strip()
	if not frappe.utils.validate_email_address(address):
		raise frappe.ValidationError(f"{address or 'An address'} is not a valid email address.")
	return address


@ai_tool(describe=lambda text=None, **_: "Checked the inbox" + (f" for “{text}”" if text else ""))
def list_emails(
	text: str | None = None,
	days: int = 7,
	unread_only: bool = False,
	email_account: str | None = None,
	limit: int = 20,
) -> list[dict]:
	"""List emails the site has received (ERPNext's inbox), newest first, that the person can see.

	Args:
		text: Optional words to match in the subject or sender.
		days: How many days back to look.
		unread_only: Only emails nobody has opened in ERPNext yet.
		email_account: Optional Email Account name, to look at one inbox only.
		limit: How many at most (up to 50).
	"""
	filters = {
		"communication_type": "Communication",
		"communication_medium": "Email",
		"sent_or_received": "Received",
		"creation": [">=", add_days(now_datetime(), -max(1, int(days or 7)))],
	}
	if unread_only:
		filters["seen"] = 0
	if email_account:
		filters["email_account"] = email_account
	or_filters = None
	if text:
		or_filters = {
			"subject": ["like", f"%{text}%"],
			"sender": ["like", f"%{text}%"],
			"sender_full_name": ["like", f"%{text}%"],
		}
	return frappe.get_list(
		"Communication",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"subject",
			"sender",
			"sender_full_name",
			"creation",
			"reference_doctype",
			"reference_name",
			"seen",
			"has_attachment",
			"email_account",
		],
		order_by="creation desc",
		limit=max(1, min(int(limit or 20), 50)),
	)


@ai_tool(describe=lambda name="", **_: f"Read email {name}")
def read_email(name: str) -> dict:
	"""Read one email in full, with the list of its attached files (read those with read_file).

	Args:
		name: The email's ID from list_emails (a Communication).
	"""
	doc = frappe.get_doc("Communication", name)
	doc.check_permission("read")
	text = strip_html(re.sub(r"<(br|/p|/div)[^>]*>", "\n", doc.content or "", flags=re.I))
	text = re.sub(r"\n{3,}", "\n\n", text).strip()
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Communication", "attached_to_name": name},
		fields=["file_name", "file_url"],
	)
	return {
		"subject": doc.subject,
		"from": f"{doc.sender_full_name or ''} <{doc.sender}>".strip(),
		"to": doc.recipients,
		"cc": doc.cc,
		"date": str(doc.communication_date or doc.creation),
		"about": f"{doc.reference_doctype} {doc.reference_name}" if doc.reference_doctype else None,
		"text": text[:8000],
		"attachments": files,
	}
