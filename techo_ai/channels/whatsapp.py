"""WhatsApp, through Meta's WhatsApp Cloud API.

People message the company's WhatsApp business number and the assistant answers there, as their own
ERPNext user. Changes come as a message with Approve all and Decline buttons.

- Linking: in ERPNext, AI Assistant > Connect WhatsApp shows a code; the person sends "link <code>"
  to the business number from their phone. Their number is then tied to their user
  (AI WhatsApp Link). Messages from numbers that are not linked get only the linking instructions.
- Webhook: Meta calls /api/method/techo_ai.channels.whatsapp.webhook. The GET handshake checks the
  verify token; every POST is checked against the app secret (X-Hub-Signature-256) before anything
  is read. The work happens in a background job, so Meta gets its answer at once.
- Meta lets a business send free text only within 24 hours of the person's last message. Outside
  that window (a scheduled job's report the next morning), the assistant sends the approved message
  template named in the settings instead, and the person's reply opens the window again.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets

import frappe
import requests
from frappe import _
from frappe.utils import add_to_date, get_datetime, get_fullname, get_url, now_datetime
from werkzeug.wrappers import Response

from techo_ai.agent import chat as chats
from techo_ai.agent import registry, runner

GRAPH = "https://graph.facebook.com"
LINK_CODE_TTL = 15 * 60
LINK_TRIES = 5  # wrong codes a number may send in an hour, so codes cannot be guessed
WINDOW_HOURS = 23.5
BODY_LIMIT = 4000
BUTTON_BODY_LIMIT = 1000


def settings():
	return frappe.get_single("AI Assistant Settings")


def enabled() -> bool:
	s = settings()
	return bool(s.enabled and s.whatsapp_enabled and s.whatsapp_phone_number_id and s.whatsapp_access_token)


def webhook_url() -> str:
	return get_url("/api/method/techo_ai.channels.whatsapp.webhook")


# Webhook --------------------------------------------------------------------------------------


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def webhook():
	s = settings()
	if frappe.request.method == "GET":
		args = frappe.request.args
		token = s.whatsapp_verify_token or ""
		if (
			args.get("hub.mode") == "subscribe"
			and token
			and hmac.compare_digest(args.get("hub.verify_token") or "", token)
		):
			return Response(args.get("hub.challenge") or "", mimetype="text/plain")
		return Response("Forbidden", status=403)

	raw = frappe.request.get_data() or b""
	secret = s.get_password("whatsapp_app_secret", raise_exception=False) if s.whatsapp_app_secret else None
	if not secret or not valid_signature(raw, frappe.request.headers.get("X-Hub-Signature-256"), secret):
		return Response("Forbidden", status=403)
	if not (s.enabled and s.whatsapp_enabled):
		return Response("ok", mimetype="text/plain")
	try:
		payload = json.loads(raw)
	except ValueError:
		return Response("Bad request", status=400)
	for message, contact in incoming_messages(payload):
		# Meta retries deliveries; handle each message once
		key = f"techo_ai:wa:{message.get('id')}"
		if frappe.cache.get_value(key):
			continue
		frappe.cache.set_value(key, 1, expires_in_sec=48 * 3600)
		frappe.enqueue(
			"techo_ai.channels.whatsapp.handle_message",
			queue="long",
			timeout=1800,
			message=message,
			profile_name=(contact or {}).get("profile", {}).get("name"),
		)
	return Response("ok", mimetype="text/plain")


def valid_signature(raw: bytes, header: str | None, secret: str) -> bool:
	if not header or not header.startswith("sha256="):
		return False
	expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
	return hmac.compare_digest(expected, header.split("=", 1)[1])


def incoming_messages(payload: dict):
	for entry in payload.get("entry") or []:
		for change in entry.get("changes") or []:
			value = change.get("value") or {}
			contacts = {c.get("wa_id"): c for c in value.get("contacts") or []}
			for message in value.get("messages") or []:
				yield message, contacts.get(message.get("from"))


# Handling one message (background job) ---------------------------------------------------------


def handle_message(message: dict, profile_name: str | None = None):
	phone = message.get("from")
	kind = message.get("type")
	text = (message.get("text") or {}).get("body") or ""
	button = ((message.get("interactive") or {}).get("button_reply") or {}).get("id")
	if kind in ("image", "document"):
		text = (message.get(kind) or {}).get("caption") or ""

	m = re.match(r"^\s*link\s+(\w+)\s*$", text, flags=re.I)
	if m:
		return link_number(phone, m.group(1), profile_name)

	link = frappe.db.get_value(
		"AI WhatsApp Link", {"phone": phone}, ["name", "user", "current_chat"], as_dict=True
	)
	if not link:
		return send_text(
			phone,
			_(
				"Hello! To use the AI assistant here, link this number to your ERPNext user first: in ERPNext open AI Assistant, choose Connect WhatsApp, and send the code it shows."
			),
		)
	frappe.db.set_value("AI WhatsApp Link", link.name, "last_inbound", now_datetime(), update_modified=False)
	frappe.set_user(link.user)
	from techo_ai.api import can_use

	if not can_use() or not frappe.db.get_single_value("AI Assistant Settings", "enabled"):
		return send_text(phone, _("You do not have access to the AI assistant, or it is switched off."))

	if button:
		return handle_button(phone, link, button)

	if text.strip().lower() in ("new", "/new", "new chat"):
		frappe.db.set_value("AI WhatsApp Link", link.name, "current_chat", None)
		return send_text(phone, _("Starting a new chat. What should I do?"))

	chat = (
		frappe.get_doc("AI Chat", link.current_chat)
		if link.current_chat and frappe.db.exists("AI Chat", link.current_chat)
		else None
	)
	if chat and chat.status == runner.THINKING:
		return send_text(phone, _("I am still working on your last message. One moment."))
	if chat and chat.status == runner.WAITING:
		# on WhatsApp a stray "ok" must not drop the waiting changes: show the buttons again
		send_text(
			phone,
			_('Changes are waiting for you. Tap Approve all or Decline, or send "new" to start a new chat.'),
		)
		return send_approval(phone, chat)

	files = []
	if kind in ("image", "document"):
		files.append(save_media(message[kind], phone))
		text = text or _("Here is a file.")
	if not text.strip():
		return send_text(phone, _("I can read text messages, photos and documents."))

	if chat and chat.get("channel") == "Scheduled":
		# a reply to a scheduled job's report carries on that chat as a live conversation, so
		# "yes, send the reminders" works; from here on its changes wait for approval
		chat.update({"channel": "WhatsApp", "whatsapp_phone": phone, "auto_approve": 0})
	if not chat:
		chat = chats.new_chat(text, channel="WhatsApp", whatsapp_phone=phone)
		frappe.db.set_value("AI WhatsApp Link", link.name, "current_chat", chat.name)
	chats.add_turn(chat, text, files)
	frappe.db.commit()
	runner.run(chat.name)


def handle_button(phone: str, link, button: str):
	action, _sep, chat_name = button.partition(":")
	if action not in ("approve", "decline") or not frappe.db.exists("AI Chat", chat_name):
		return
	chat = frappe.get_doc("AI Chat", chat_name)
	if chat.user != link.user:
		return send_text(phone, _("That chat is not yours."))
	if chat.status != runner.WAITING or not chat.pending_calls:
		return send_text(phone, _("Nothing is waiting for approval in that chat any more."))
	chat.status = runner.THINKING
	chat.flags.ignore_permissions = True
	chat.save()
	# a reply about a scheduled job's run continues in that chat
	frappe.db.set_value("AI WhatsApp Link", link.name, "current_chat", chat.name)
	frappe.db.commit()
	send_text(
		phone, _("Approved. Working on it...") if action == "approve" else _("Declined. Nothing was changed.")
	)
	runner.run(chat.name, decision=action)


def link_number(phone: str, code: str, profile_name: str | None):
	tries_key = f"techo_ai:wa_link_tries:{phone}"
	tries = int(frappe.cache.get_value(tries_key) or 0)
	if tries >= LINK_TRIES:
		return send_text(phone, _("Too many wrong codes. Try again in an hour."))
	user = frappe.cache.get_value(f"techo_ai:wa_link:{code.upper()}")
	if not user:
		frappe.cache.set_value(tries_key, tries + 1, expires_in_sec=3600)
		return send_text(
			phone,
			_(
				"That code is wrong or has expired. Make a new one in ERPNext: AI Assistant > Connect WhatsApp."
			),
		)
	frappe.cache.delete_value(f"techo_ai:wa_link:{code.upper()}")
	for old in frappe.get_all(
		"AI WhatsApp Link", filters={"phone": phone, "user": ["!=", user]}, pluck="name"
	):
		frappe.delete_doc("AI WhatsApp Link", old, ignore_permissions=True)
	name = frappe.db.get_value("AI WhatsApp Link", {"user": user})
	doc = frappe.get_doc("AI WhatsApp Link", name) if name else frappe.new_doc("AI WhatsApp Link")
	doc.update(
		{
			"user": user,
			"phone": phone,
			"profile_name": profile_name,
			"linked_on": now_datetime(),
			"last_inbound": now_datetime(),
		}
	)
	doc.flags.ignore_permissions = True
	doc.save()
	frappe.db.commit()
	send_text(
		phone,
		_(
			'Linked to {0}. Send me what you need, for example "Which of my tasks are overdue?". Send "new" any time to start a new chat.'
		).format(get_fullname(user)),
	)


@frappe.whitelist(methods=["POST"])
def make_link_code() -> dict:
	"""Connect WhatsApp: a one-time code the person sends from their phone."""
	from techo_ai.api import _require_access

	_require_access()
	if not enabled():
		frappe.throw(_("WhatsApp is not set up. A System Manager sets it up in AI Assistant Settings."))
	code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _i in range(6))
	frappe.cache.set_value(f"techo_ai:wa_link:{code}", frappe.session.user, expires_in_sec=LINK_CODE_TTL)
	number = re.sub(r"\D", "", settings().whatsapp_business_number or "")
	return {
		"code": code,
		"number": settings().whatsapp_business_number,
		"url": f"https://wa.me/{number}?text=link%20{code}" if number else None,
		"linked": frappe.db.get_value("AI WhatsApp Link", {"user": frappe.session.user}, "phone"),
	}


# Sending ---------------------------------------------------------------------------------------


def report(chat, intro: str | None = None):
	"""Send what is new in the chat since the last report: the assistant's replies, the approval
	buttons, or the error."""
	phone = chat.get("whatsapp_phone") or frappe.db.get_value(
		"AI WhatsApp Link", {"user": chat.user}, "phone"
	)
	if not phone or not enabled():
		return
	if chat.get("channel") == "Scheduled" and not in_window(chat.user):
		# outside Meta's 24-hour window only a template may be sent; their reply reopens it
		send_template(phone, intro or _("The AI assistant has an update for you."))
		link = frappe.db.get_value("AI WhatsApp Link", {"user": chat.user})
		frappe.db.set_value("AI WhatsApp Link", link, "current_chat", chat.name)
		return
	start = int(chat.get("whatsapp_sent_upto") or 0)
	texts = [m.content for m in chat.messages if m.idx > start and m.role == "assistant" and m.content]
	if intro:
		texts.insert(0, intro)
	for text in texts:
		send_text(phone, to_whatsapp_text(text))
	if chat.status == runner.WAITING:
		send_approval(phone, chat)
	elif chat.status == runner.FAILED:
		send_text(
			phone, _("Something went wrong: {0}\nSend your message again to retry.").format(chat.error or "")
		)
	frappe.db.set_value("AI Chat", chat.name, "whatsapp_sent_upto", len(chat.messages), update_modified=False)
	if chat.get("channel") == "Scheduled":
		link = frappe.db.get_value("AI WhatsApp Link", {"user": chat.user})
		frappe.db.set_value("AI WhatsApp Link", link, "current_chat", chat.name)


def notify(user: str, text: str):
	phone = frappe.db.get_value("AI WhatsApp Link", {"user": user}, "phone")
	if not phone or not enabled():
		return
	if in_window(user):
		send_text(phone, text)
	else:
		send_template(phone, text)


def in_window(user: str) -> bool:
	last = frappe.db.get_value("AI WhatsApp Link", {"user": user}, "last_inbound")
	return bool(last and get_datetime(last) > add_to_date(now_datetime(), hours=-WINDOW_HOURS))


def send_approval(phone: str, chat):
	tools = registry.get_tools()
	pending = json.loads(chat.pending_calls or "[]")
	lines = []
	for i, call in enumerate(pending, 1):
		tool = tools.get(call["name"])
		line = f"{i}. {tool.summary(call.get('arguments') or {}) if tool else call['name']}"
		if call["name"] == "send_email":
			line += "\n" + (call.get("arguments") or {}).get("message", "")[:600]
		lines.append(line)
	body = (_("Approve these changes?") + "\n\n" + "\n".join(lines))[:BUTTON_BODY_LIMIT]
	_post(
		{
			"to": phone,
			"type": "interactive",
			"interactive": {
				"type": "button",
				"body": {"text": body},
				"action": {
					"buttons": [
						{
							"type": "reply",
							"reply": {"id": f"approve:{chat.name}", "title": _("Approve all")[:20]},
						},
						{
							"type": "reply",
							"reply": {"id": f"decline:{chat.name}", "title": _("Decline")[:20]},
						},
					]
				},
			},
		}
	)


def send_text(phone: str, text: str):
	for start in range(0, max(len(text), 1), BODY_LIMIT):
		_post(
			{
				"to": phone,
				"type": "text",
				"text": {"body": text[start : start + BODY_LIMIT], "preview_url": False},
			}
		)


def send_template(phone: str, text: str):
	s = settings()
	if not s.whatsapp_template:
		frappe.log_error(
			title="Techo AI: WhatsApp message not sent",
			message=f"{phone} has not written in the last 24 hours, so WhatsApp only allows a template message, and no template is set in AI Assistant Settings.\n\n{text}",
		)
		return
	_post(
		{
			"to": phone,
			"type": "template",
			"template": {
				"name": s.whatsapp_template,
				"language": {"code": s.whatsapp_template_language or "en"},
				"components": [{"type": "body", "parameters": [{"type": "text", "text": text[:900]}]}],
			},
		}
	)


def _post(body: dict) -> dict:
	s = settings()
	url = f"{GRAPH}/{s.whatsapp_api_version or 'v26.0'}/{s.whatsapp_phone_number_id}/messages"
	resp = requests.post(
		url,
		headers={"Authorization": f"Bearer {s.get_password('whatsapp_access_token')}"},
		json={"messaging_product": "whatsapp", "recipient_type": "individual", **body},
		timeout=20,
	)
	if resp.status_code >= 400:
		frappe.log_error(
			title="Techo AI: WhatsApp send failed", message=f"{resp.status_code}: {resp.text[:2000]}"
		)
		return {}
	return resp.json()


def save_media(media: dict, phone: str) -> str:
	"""Download a photo or document the person sent and keep it as a private file."""
	s = settings()
	headers = {"Authorization": f"Bearer {s.get_password('whatsapp_access_token')}"}
	info = requests.get(
		f"{GRAPH}/{s.whatsapp_api_version or 'v26.0'}/{media['id']}", headers=headers, timeout=20
	).json()
	content = requests.get(info["url"], headers=headers, timeout=60).content
	ext = {
		"image/jpeg": ".jpg",
		"image/png": ".png",
		"image/webp": ".webp",
		"application/pdf": ".pdf",
		"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
		"text/csv": ".csv",
	}.get(info.get("mime_type") or media.get("mime_type"), "")
	name = media.get("filename") or f"whatsapp-{media['id']}{ext}"
	f = frappe.get_doc({"doctype": "File", "file_name": name, "is_private": 1, "content": content})
	f.flags.ignore_permissions = True
	f.insert()
	return f.file_url


def to_whatsapp_text(text: str) -> str:
	"""Markdown to WhatsApp's own formatting: *bold*, and tables kept in monospace."""
	text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
	lines, out, table = text.splitlines(), [], []
	for line in lines + [""]:
		if line.strip().startswith("|"):
			if not re.match(r"^\s*\|[\s:|-]+\|\s*$", line):
				table.append(line.strip())
			continue
		if table:
			out.append("```" + "\n".join(table) + "```")
			table = []
		out.append(line)
	return "\n".join(out).strip()


@frappe.whitelist(methods=["POST"])
def setup_check() -> dict:
	"""Settings button: check the token and number with Meta, and give the webhook details."""
	frappe.only_for("System Manager")
	s = settings()
	if not s.whatsapp_verify_token:
		s.db_set("whatsapp_verify_token", secrets.token_urlsafe(24))
	url = f"{GRAPH}/{s.whatsapp_api_version or 'v26.0'}/{s.whatsapp_phone_number_id}"
	try:
		resp = requests.get(
			url,
			headers={
				"Authorization": f"Bearer {s.get_password('whatsapp_access_token', raise_exception=False) or ''}"
			},
			params={"fields": "display_phone_number,verified_name"},
			timeout=20,
		)
		data = resp.json()
	except Exception as e:
		return {"ok": False, "message": str(e)}
	if resp.status_code >= 400:
		return {"ok": False, "message": (data.get("error") or {}).get("message") or resp.text[:300]}
	if data.get("display_phone_number") and not s.whatsapp_business_number:
		s.db_set("whatsapp_business_number", data["display_phone_number"])
	return {
		"ok": True,
		"message": _("Connected to {0} ({1}).").format(
			data.get("verified_name"), data.get("display_phone_number")
		),
		"webhook_url": webhook_url(),
		"verify_token": s.whatsapp_verify_token,
	}
