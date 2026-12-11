"""Endpoints for the AI Assistant screen. Each one checks access first, and a person only ever
sees and acts on their own chats."""

from __future__ import annotations

import json

import frappe
from frappe import _

from techo_ai.agent import registry, runner
from techo_ai.agent.providers import ProviderError, from_settings

ROLE = "AI Assistant User"


def can_use(user: str | None = None) -> bool:
	roles = set(frappe.get_roles(user))
	return bool(roles & {ROLE, "System Manager"})


def _require_access():
	if not can_use():
		frappe.throw(_("You need the AI Assistant User role to use the assistant."), frappe.PermissionError)
	if not frappe.db.get_single_value("AI Assistant Settings", "enabled"):
		frappe.throw(
			_("The assistant is switched off. A System Manager can switch it on in AI Assistant Settings."),
			title=_("Assistant is off"),
		)


def _own_chat(name: str, for_update: bool = False):
	if not frappe.db.exists("AI Chat", name):
		frappe.throw(_("This chat was not found."), frappe.DoesNotExistError)
	chat = frappe.get_doc("AI Chat", name, for_update=for_update)
	if chat.user != frappe.session.user:
		frappe.throw(_("This is not your chat."), frappe.PermissionError)
	return chat


@frappe.whitelist(methods=["GET"])
def bootinfo() -> dict:
	"""What the screen needs before the first chat."""
	enabled = bool(frappe.db.get_single_value("AI Assistant Settings", "enabled"))
	return {
		"can_use": can_use(),
		"enabled": enabled,
		"is_admin": "System Manager" in frappe.get_roles(),
		"anant": "anant" in frappe.get_installed_apps(),
	}


@frappe.whitelist(methods=["GET"])
def list_chats() -> list[dict]:
	_require_access()
	return frappe.get_all(
		"AI Chat",
		filters={"user": frappe.session.user},
		fields=["name", "title", "status", "modified"],
		order_by="modified desc",
		limit=50,
	)


@frappe.whitelist(methods=["GET"])
def get_chat(chat: str) -> dict:
	_require_access()
	doc = _own_chat(chat)
	tools = registry.get_tools()
	pending = []
	if doc.status == runner.WAITING and doc.pending_calls:
		for call in json.loads(doc.pending_calls):
			tool = tools.get(call["name"])
			pending.append(
				{
					"id": call["id"],
					"tool": call["name"],
					"summary": tool.summary(call.get("arguments") or {}) if tool else call["name"],
					"arguments": call.get("arguments") or {},
				}
			)
	return {
		"name": doc.name,
		"title": doc.title,
		"status": doc.status,
		"error": doc.error,
		"messages": _render(doc, tools),
		"pending": pending,
	}


def _render(doc, tools) -> list[dict]:
	"""Messages for the screen: what the person and the assistant said, and one line per step."""
	calls_by_id = {}
	out = []
	for row in doc.messages:
		if row.role == "user":
			out.append({"kind": "user", "text": row.content})
		elif row.role == "assistant":
			if row.content:
				out.append({"kind": "assistant", "text": row.content})
			for call in json.loads(row.tool_calls or "[]"):
				calls_by_id[call["id"]] = call
		elif row.role == "tool":
			call = calls_by_id.get(row.tool_call_id) or {}
			tool = tools.get(row.tool_name)
			out.append(
				{
					"kind": "step",
					"tool": row.tool_name,
					"changes": bool(tool and tool.requires_confirmation),
					"summary": tool.summary(call.get("arguments") or {}) if tool else row.tool_name,
					"outcome": row.outcome,
					"detail": (row.content or "")[:600],
				}
			)
	return out


@frappe.whitelist(methods=["POST"])
def send_message(text: str, chat: str | None = None) -> str:
	"""Add the person's message and start the assistant. Returns the chat name."""
	_require_access()
	text = (text or "").strip()
	if not text:
		frappe.throw(_("Type a message first."))
	if chat:
		doc = _own_chat(chat, for_update=True)
		if doc.status == runner.THINKING:
			frappe.throw(_("The assistant is still working on your last message. Wait for it to finish."))
		if doc.status == runner.WAITING and doc.pending_calls:
			# a new message instead of a decision: the waiting changes are not made
			for call in json.loads(doc.pending_calls):
				runner.add_message(
					doc,
					"tool",
					runner.NOT_DONE_TEXT,
					tool_call_id=call["id"],
					tool_name=call["name"],
					outcome="Declined",
				)
			doc.pending_calls = None
	else:
		doc = frappe.get_doc({"doctype": "AI Chat", "user": frappe.session.user, "title": _title(text)})
		doc.flags.ignore_permissions = True
		doc.insert()
	runner.add_message(doc, "user", text)
	doc.status = runner.THINKING
	doc.error = None
	doc.flags.ignore_permissions = True
	doc.save()
	runner.enqueue(doc.name)
	return doc.name


@frappe.whitelist(methods=["POST"])
def decide(chat: str, approve: int | str) -> str:
	"""Approve or decline the changes the assistant is waiting on."""
	_require_access()
	doc = _own_chat(chat, for_update=True)
	if doc.status != runner.WAITING or not doc.pending_calls:
		frappe.throw(_("Nothing is waiting for approval in this chat."))
	doc.status = runner.THINKING
	doc.flags.ignore_permissions = True
	doc.save()
	runner.enqueue(doc.name, decision="approve" if frappe.utils.cint(approve) else "decline")
	return doc.name


@frappe.whitelist(methods=["POST"])
def retry(chat: str) -> str:
	"""Try again after the model failed (for example a free tier's rate limit)."""
	_require_access()
	doc = _own_chat(chat, for_update=True)
	if doc.status != runner.FAILED:
		frappe.throw(_("Only a chat that failed can be retried."))
	doc.status = runner.THINKING
	doc.error = None
	doc.flags.ignore_permissions = True
	doc.save()
	runner.enqueue(doc.name)
	return doc.name


@frappe.whitelist(methods=["POST"])
def delete_chat(chat: str):
	_require_access()
	doc = _own_chat(chat)
	if doc.status == runner.THINKING:
		frappe.throw(_("Wait for the assistant to finish before deleting this chat."))
	frappe.delete_doc("AI Chat", doc.name, ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def test_connection() -> dict:
	"""Settings button: ask the model for a one-word reply."""
	frappe.only_for("System Manager")
	settings = frappe.get_single("AI Assistant Settings")
	try:
		reply = from_settings(settings).complete(
			"You are testing a connection. Reply with the single word OK.",
			[{"role": "user", "content": "Are you there?"}],
			[],
		)
	except ProviderError as e:
		return {"ok": False, "message": str(e)}
	return {
		"ok": True,
		"message": _("The model replied: {0}").format((reply.text or "(an empty reply)")[:200]),
	}


def _title(text: str) -> str:
	line = text.splitlines()[0].strip()
	return line if len(line) <= 60 else line[:57].rstrip() + "..."
