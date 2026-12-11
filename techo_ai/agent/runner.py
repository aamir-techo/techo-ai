"""The agent loop.

One message from the person starts a background job that runs as that person:

1. send the chat so far to the model, with the list of tools;
2. the model answers with text, tool calls, or both;
3. tools that only read run straight away; tools that change data wait for approval (when
   "Ask before changing anything" is on), and the job stops until the person decides;
4. tool results go back to the model, and the loop repeats until it answers without tool calls.

Each step is saved and committed, so the chat screen shows progress while the job runs.
"""

from __future__ import annotations

import json

import frappe
from frappe.utils import strip_html

from techo_ai.agent import prompt, providers, registry

IDLE = "Idle"
THINKING = "Thinking"
WAITING = "Waiting for approval"
FAILED = "Failed"

NOT_DONE_TEXT = "This was not done: the person moved on without approving it."
DECLINED_TEXT = "The person declined this change, so it was not made. Do not try it again unless they ask."
REALTIME_EVENT = "techo_ai_chat_update"


def enqueue(chat_name: str, decision: str | None = None):
	"""Run the loop in a background job, as the current user."""
	frappe.enqueue(
		"techo_ai.agent.runner.run",
		queue="long",
		timeout=1800,
		enqueue_after_commit=True,
		chat_name=chat_name,
		decision=decision,
	)


def run(chat_name: str, decision: str | None = None):
	"""decision is "approve" or "decline" when the job resumes after an approval card."""
	chat = frappe.get_doc("AI Chat", chat_name)
	settings = frappe.get_single("AI Assistant Settings")
	try:
		tools = registry.get_tools()
		if decision and chat.get("pending_calls"):
			pending = json.loads(chat.pending_calls)
			chat.pending_calls = None
			if decision == "approve":
				execute_calls(chat, pending, tools)
			else:
				for call in pending:
					add_message(
						chat,
						"tool",
						DECLINED_TEXT,
						tool_call_id=call["id"],
						tool_name=call["name"],
						outcome="Declined",
					)
			set_status(chat, THINKING)
		loop(chat, settings, tools)
	except providers.ProviderError as e:
		fail(chat, str(e))
	except Exception:
		frappe.db.rollback()
		chat.reload()
		fail(chat, "Something went wrong while working on this. The details are in the Error Log.")
		frappe.log_error(title=f"Techo AI chat {chat_name}")


def loop(chat, settings, tools: dict[str, registry.Tool]):
	provider = providers.from_settings(settings)
	system = prompt.system_prompt(settings, set(tools))
	schemas = [t.schema() for t in tools.values()]
	max_steps = int(settings.max_steps or 20)
	for _ in range(max_steps):
		reply = provider.complete(system, history(chat), schemas)
		calls = reply.tool_calls
		add_message(chat, "assistant", reply.text, tool_calls=calls or None)
		if not calls:
			set_status(chat, IDLE)
			return
		if settings.ask_before_changes:
			now = [c for c in calls if not needs_approval(c, tools)]
			later = [c for c in calls if needs_approval(c, tools)]
		else:
			now, later = calls, []
		execute_calls(chat, now, tools)
		if later:
			chat.pending_calls = json.dumps(later)
			set_status(chat, WAITING)
			return
		save(chat)
	add_message(
		chat,
		"assistant",
		f"I stopped after {max_steps} steps without finishing. Tell me to carry on, or split the request into smaller parts.",
	)
	set_status(chat, IDLE)


def needs_approval(call: dict, tools: dict) -> bool:
	tool = tools.get(call["name"])
	return bool(tool and tool.requires_confirmation)


def execute_calls(chat, calls: list[dict], tools: dict[str, registry.Tool]):
	"""Run each call in its own savepoint: a failed call is undone and reported to the model,
	and the calls before it stay done."""
	for call in calls:
		tool = tools.get(call["name"])
		args = call.get("arguments") or {}
		if not tool:
			result, outcome = (
				f"There is no tool called {call['name']}. Use one of the tools you were given.",
				"Failed",
			)
		elif "_unparsed" in args:
			result, outcome = "The arguments were not valid JSON. Send them again as a JSON object.", "Failed"
		else:
			frappe.db.savepoint("techo_ai_tool")
			try:
				result, outcome = registry.run_tool(tool, args), "Done"
			except Exception as e:
				frappe.db.rollback(save_point="techo_ai_tool")
				result, outcome = f"Failed: {error_text(e)}", "Failed"
			finally:
				frappe.local.message_log = []
		add_message(chat, "tool", result, tool_call_id=call["id"], tool_name=call["name"], outcome=outcome)
		save(chat)


def error_text(e: Exception) -> str:
	text = strip_html(str(e) or "").strip()
	if not text and isinstance(e, frappe.PermissionError):
		text = "You do not have permission to do this."
	if not text and isinstance(e, frappe.DoesNotExistError):
		text = "That record was not found."
	return text or e.__class__.__name__


# Chat records ------------------------------------------------------------------------------------


def history(chat) -> list[dict]:
	out = []
	for row in chat.messages:
		if row.role == "user":
			out.append({"role": "user", "content": row.content or ""})
		elif row.role == "assistant":
			msg = {"role": "assistant", "content": row.content or ""}
			if row.tool_calls:
				msg["tool_calls"] = json.loads(row.tool_calls)
			out.append(msg)
		elif row.role == "tool":
			out.append(
				{
					"role": "tool",
					"tool_call_id": row.tool_call_id,
					"name": row.tool_name,
					"content": row.content or "",
				}
			)
	return close_open_calls(out)


def close_open_calls(messages: list[dict]) -> list[dict]:
	"""Every tool call needs a result before the next turn, or providers refuse the chat. A call
	left without one (a job that stopped half way, or a new message sent instead of approving)
	gets a "not done" result right after the calls."""
	answered = {m["tool_call_id"] for m in messages if m["role"] == "tool"}
	out: list[dict] = []
	i = 0
	while i < len(messages):
		m = messages[i]
		out.append(m)
		i += 1
		if m["role"] != "assistant" or not m.get("tool_calls"):
			continue
		# results come straight after their calls; the missing ones go after those
		while i < len(messages) and messages[i]["role"] == "tool":
			out.append(messages[i])
			i += 1
		for call in m["tool_calls"]:
			if call["id"] not in answered:
				out.append(
					{
						"role": "tool",
						"tool_call_id": call["id"],
						"name": call["name"],
						"content": NOT_DONE_TEXT,
					}
				)
	return out


def add_message(chat, role: str, content: str | None = "", **extra):
	tool_calls = extra.pop("tool_calls", None)
	chat.append(
		"messages",
		{
			"role": role,
			"content": content or "",
			"tool_calls": json.dumps(tool_calls) if tool_calls else None,
			**{k: v for k, v in extra.items() if v is not None},
		},
	)


def save(chat):
	chat.flags.ignore_permissions = True
	chat.save()
	if not frappe.flags.in_test:
		frappe.db.commit()  # nosemgrep: the chat screen polls while the job runs
	frappe.publish_realtime(REALTIME_EVENT, {"chat": chat.name, "status": chat.status}, user=chat.user)


def set_status(chat, status: str, error: str | None = None):
	chat.status = status
	chat.error = error
	save(chat)


def fail(chat, message: str):
	set_status(chat, FAILED, message)
