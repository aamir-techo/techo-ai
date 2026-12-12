"""Usage: every call to the model is logged (person, company, chat, model, tokens), counted on the
chat, and checked against the optional monthly limit per person in AI Assistant Settings."""

from __future__ import annotations

import frappe
from frappe.utils import get_first_day, now_datetime

from techo_ai.agent.providers import ProviderError


def used_this_month(user: str) -> int:
	start = get_first_day(now_datetime())
	row = frappe.db.sql(
		"""select coalesce(sum(input_tokens + output_tokens), 0)
		from `tabAI Usage Log` where user = %s and creation >= %s""",
		(user, start),
	)
	return int(row[0][0] or 0)


def check_limit(user: str, settings):
	limit = int(settings.get("monthly_token_limit") or 0)
	if limit and used_this_month(user) >= limit:
		raise ProviderError(
			"You have used this month's AI allowance. It starts again on the 1st; a System Manager can raise the limit in AI Assistant Settings."
		)


def record(chat, settings, provider, reply, seconds: float | None = None):
	chat.model_calls = int(chat.get("model_calls") or 0) + 1
	chat.input_tokens = int(chat.get("input_tokens") or 0) + reply.input_tokens
	chat.output_tokens = int(chat.get("output_tokens") or 0) + reply.output_tokens
	frappe.get_doc(
		{
			"doctype": "AI Usage Log",
			"user": chat.user,
			"company": frappe.defaults.get_user_default("Company", chat.user)
			or frappe.defaults.get_global_default("company"),
			"chat": chat.name,
			"channel": chat.get("channel") or "Desk",
			"provider": settings.provider,
			"model": provider.model,
			"input_tokens": reply.input_tokens,
			"output_tokens": reply.output_tokens,
			"seconds": seconds,
			# the queue wait belongs to the first call of a run only
			"wait_seconds": None if chat.flags.wait_logged else chat.get("wait_seconds"),
		}
	).insert(ignore_permissions=True)
	chat.flags.wait_logged = True
