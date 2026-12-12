"""The agent loop.

One message starts a background job that runs as the person (or, for a scheduled job, as the
job's user):

1. send the chat so far to the model, with the list of tools;
2. the model answers with text, tool calls, or both;
3. tools that only read run straight away; tools that change data wait for approval, and the job
   stops until someone decides. A chat set to make changes without asking (a scheduled job an
   administrator set up that way) runs them straight away, except tools that always ask, such as
   sending email;
4. tool results go back to the model, and the loop repeats until it answers without tool calls.

Each step is saved and committed, so the chat screen shows progress while the job runs. When a run
stops, the chat's channel (the screen, Telegram, a scheduled job's notification) is told.
"""

from __future__ import annotations

import base64
import json
import time

import frappe
from frappe.utils import get_datetime, now_datetime, strip_html

from techo_ai.agent import prompt, providers, registry, usage

IDLE = "Idle"
THINKING = "Thinking"
WAITING = "Waiting for approval"
FAILED = "Failed"

NOT_DONE_TEXT = "This was not done: the person moved on without approving it."
DECLINED_TEXT = "The person declined this change, so it was not made. Do not try it again unless they ask."
REALTIME_EVENT = "techo_ai_chat_update"
FILES_KEPT = 3  # files are sent to the model again only for the last few tool results that had them
OLD_RESULT_CHARS = 1500  # results from earlier turns are sent again shortened, to keep each step quick
MAX_FILE_BYTES = 8 * 1024 * 1024


def enqueue(chat_name: str, decision: str | None = None):
	"""Run the loop in a background job, as the current user."""
	frappe.enqueue(
		"techo_ai.agent.runner.run",
		queue="long",
		timeout=1800,
		# ahead of backups and reposts waiting on the same queue: a person is waiting for this
		at_front=True,
		enqueue_after_commit=True,
		chat_name=chat_name,
		decision=decision,
	)


def run(chat_name: str, decision: str | None = None):
	"""decision is "approve" or "decline" when the job resumes after an approval card."""
	chat = frappe.get_doc("AI Chat", chat_name)
	settings = frappe.get_single("AI Assistant Settings")
	if chat.get("run_started"):
		chat.wait_seconds = max(0, (now_datetime() - get_datetime(chat.run_started)).total_seconds())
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
	finally:
		after_run(chat)


def loop(chat, settings, tools: dict[str, registry.Tool]):
	provider = providers.from_settings(settings, model=chat.get("model"))
	provider.on_wait = lambda secs: set_activity(
		chat, f"Waiting for the model ({int(secs)}s, its rate limit)"
	)
	system = prompt.system_prompt(settings, tools, chat)
	schemas = [t.schema() for t in tools.values()]
	max_steps = int(settings.max_steps or 20)
	auto = makes_changes_without_asking(chat, settings)
	for _ in range(max_steps):
		usage.check_limit(chat.user, settings)
		set_activity(chat, "Thinking")
		started = time.monotonic()
		reply = provider.complete(system, history(chat), schemas)
		seconds = round(time.monotonic() - started, 2)
		usage.record(chat, settings, provider, reply, seconds)
		calls = reply.tool_calls
		add_message(chat, "assistant", reply.text, tool_calls=calls or None, seconds=seconds)
		if not calls:
			set_status(chat, IDLE)
			return
		now = [c for c in calls if not needs_approval(c, tools, auto)]
		later = [c for c in calls if needs_approval(c, tools, auto)]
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


def makes_changes_without_asking(chat, settings) -> bool:
	return bool(chat.get("auto_approve")) or not settings.ask_before_changes


def needs_approval(call: dict, tools: dict, auto: bool = False) -> bool:
	tool = tools.get(call["name"])
	if not tool:
		return False
	return tool.always_confirm or (tool.requires_confirmation and not auto)


def execute_calls(chat, calls: list[dict], tools: dict[str, registry.Tool]):
	"""Run each call in its own savepoint: a failed call is undone and reported to the model,
	and the calls before it stay done. While a call runs, frappe.local.techo_ai_chat names the
	chat, so records it changes can say so in their timeline."""
	for call in calls:
		tool = tools.get(call["name"])
		args = call.get("arguments") or {}
		files: list[registry.FileForModel] = []
		if not tool:
			result, outcome = (
				f"There is no tool called {call['name']}. Use one of the tools you were given.",
				"Failed",
			)
		elif "_unparsed" in args:
			result, outcome = "The arguments were not valid JSON. Send them again as a JSON object.", "Failed"
		else:
			set_activity(chat, progress_text(tool.summary(args)))
			frappe.db.savepoint("techo_ai_tool")
			frappe.local.techo_ai_chat = chat.name
			started = time.monotonic()
			try:
				out = registry.run_tool(tool, args)
				result, files, outcome = out.text, out.files, "Done"
			except Exception as e:
				frappe.db.rollback(save_point="techo_ai_tool")
				result, outcome = f"Failed: {error_text(e)}", "Failed"
			finally:
				frappe.local.techo_ai_chat = None
				frappe.local.message_log = []
				seconds = round(time.monotonic() - started, 2)
		add_message(
			chat,
			"tool",
			result,
			tool_call_id=call["id"],
			tool_name=call["name"],
			outcome=outcome,
			attachments=json.dumps([f.__dict__ for f in files]) if files else None,
			seconds=seconds if tool and "_unparsed" not in args else None,
		)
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
	rows = list(chat.messages)
	with_files = [r.idx for r in rows if r.role == "tool" and r.get("attachments")]
	recent_files = set(with_files[-FILES_KEPT:])
	# results from before the person's latest message are shortened: the model already used them
	last_user = max((r.idx for r in rows if r.role == "user"), default=0)
	for row in rows:
		if row.role == "user":
			out.append({"role": "user", "content": row.content or ""})
		elif row.role == "assistant":
			msg = {"role": "assistant", "content": row.content or ""}
			if row.tool_calls:
				msg["tool_calls"] = json.loads(row.tool_calls)
			out.append(msg)
		elif row.role == "tool":
			content = row.content or ""
			if row.idx < last_user and len(content) > OLD_RESULT_CHARS:
				content = (
					content[:OLD_RESULT_CHARS] + " ... (shortened; run the tool again if you need all of it)"
				)
			msg = {
				"role": "tool",
				"tool_call_id": row.tool_call_id,
				"name": row.tool_name,
				"content": content,
			}
			if row.get("attachments"):
				if row.idx in recent_files:
					msg["media"] = load_media(json.loads(row.attachments))
				else:
					msg["content"] += "\n(The file was shown earlier in this chat.)"
			out.append(msg)
	return close_open_calls(out)


def load_media(files: list[dict]) -> list[dict]:
	media = []
	for f in files:
		try:
			from techo_ai.tools.files import file_bytes

			content = file_bytes(frappe.get_doc("File", {"file_url": f["file_url"]}))
		except Exception:
			continue
		if content and len(content) <= MAX_FILE_BYTES:
			media.append(
				{"mime": f["mime"], "name": f.get("name"), "data": base64.b64encode(content).decode()}
			)
	return media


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
	if status != THINKING:
		chat.activity = None
	save(chat)


def set_activity(chat, text: str):
	"""What the assistant is doing right now, for the loader ("Looking up “Ravi”")."""
	chat.activity = (text or "")[:140]
	save(chat)


def mark_thinking(chat):
	"""A run is about to start: the loader shows from now, and the queue wait is measured."""
	chat.status = THINKING
	chat.error = None
	chat.activity = "Starting"
	chat.run_started = now_datetime()


# "Looked up X" (as shown on finished steps) becomes "Looking up X" while it happens
_PROGRESS = {
	"Looked": "Looking",
	"Searched": "Searching",
	"Read": "Reading",
	"Counted": "Counting",
	"Added": "Adding",
	"Opened": "Opening",
	"Listed": "Listing",
	"Checked": "Checking",
	"Ran": "Running",
	"Create": "Creating",
	"Change": "Changing",
	"Send": "Sending",
	"Assign": "Assigning",
	"Attach": "Attaching",
	"Submit": "Submitting",
	"Save": "Saving",
	"Plan": "Planning",
	"Comment": "Commenting",
	"Ask": "Asking",
	"Write": "Writing",
}


def progress_text(summary: str) -> str:
	first, _sep, rest = (summary or "").partition(" ")
	return f"{_PROGRESS.get(first, first)} {rest}".strip()


def fail(chat, message: str):
	set_status(chat, FAILED, message)


def after_run(chat):
	"""Tell the chat's channel the run stopped: Telegram gets the new messages and the approval
	buttons; a scheduled job records its result and notifies its people."""
	if chat.status == THINKING:
		return
	try:
		from techo_ai import channels

		channels.after_run(chat)
	except Exception:
		frappe.log_error(title=f"Techo AI: could not report chat {chat.name}")
