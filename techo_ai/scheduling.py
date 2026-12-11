"""Scheduled jobs: the assistant does a job on a timetable (every morning, every Monday ...) from
written instructions, as the job's user, like Donna's cron jobs.

Every few minutes the scheduler starts the jobs that are due. Each run is a new AI Chat (channel
"Scheduled") so it can be read later. What the job wants to change waits for its user's approval,
unless a System Manager set the job to make changes without asking; emails always wait. The job's
user is told on the bell, and on WhatsApp when they have linked it, whenever a run needs them."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime

from techo_ai.agent import chat as chats
from techo_ai.agent import runner

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def cron_for(job) -> str:
	"""The cron line for the job's timetable."""
	if job.frequency == "Custom":
		return (job.cron or "").strip()
	hh, mm = _time(job.at_time)
	if job.frequency == "Every hour":
		return f"{mm} * * * *"
	if job.frequency == "Every day":
		return f"{mm} {hh} * * *"
	if job.frequency == "Every weekday":
		return f"{mm} {hh} * * 1-5"
	if job.frequency == "Every week":
		day = (WEEKDAYS.index(job.weekday) + 1) % 7 if job.weekday in WEEKDAYS else 1
		return f"{mm} {hh} * * {day}"
	if job.frequency == "Every month":
		return f"{mm} {hh} {min(max(int(job.day_of_month or 1), 1), 28)} * *"
	frappe.throw(_("Pick how often the job runs."))


def _time(value) -> tuple[int, int]:
	parts = str(value or "09:00:00").split(":")
	return int(parts[0]) % 24, int(parts[1]) % 60 if len(parts) > 1 else 0


def next_run(cron: str, after=None):
	from croniter import croniter

	if not croniter.is_valid(cron):
		frappe.throw(_("{0} is not a valid cron line.").format(cron))
	return croniter(cron, get_datetime(after or now_datetime())).get_next(type(now_datetime()))


def run_due_jobs():
	"""Scheduler (every few minutes): start the jobs that are due."""
	if not frappe.db.get_single_value("AI Assistant Settings", "enabled"):
		return
	now = now_datetime()
	for job in frappe.get_all(
		"AI Scheduled Job", filters={"enabled": 1, "next_run": ["<=", now]}, fields=["name", "cron"]
	):
		# move next_run first, so a slow job is never started twice
		frappe.db.set_value(
			"AI Scheduled Job", job.name, "next_run", next_run(job.cron, now), update_modified=False
		)
		frappe.enqueue(
			"techo_ai.scheduling.run_job",
			queue="long",
			timeout=1800,
			job_name=f"techo_ai_job_{job.name}",
			name=job.name,
		)
	frappe.db.commit()


def run_job(name: str):
	job = frappe.get_doc("AI Scheduled Job", name)
	if not frappe.db.get_value("User", {"name": job.run_as, "enabled": 1}):
		_record(job, None, _("Not run: {0} is not an active user.").format(job.run_as))
		return
	frappe.set_user(job.run_as)
	chat = chats.new_chat(
		f"{job.title} ({now_datetime().strftime('%d %b, %H:%M')})",
		channel="Scheduled",
		scheduled_job=job.name,
		auto_approve=1 if job.changes == "Make changes without asking" else 0,
		model=(job.model or "").strip() or None,
	)
	chats.add_turn(chat, job.instructions)
	frappe.db.commit()
	runner.run(chat.name)


@frappe.whitelist(methods=["POST"])
def run_now(name: str):
	"""The Run now button on a scheduled job."""
	frappe.only_for("System Manager")
	frappe.get_doc("AI Scheduled Job", name)
	frappe.enqueue("techo_ai.scheduling.run_job", queue="long", timeout=1800, name=name)
	return _("Started. The result shows on the job in a minute or two.")


def report(chat):
	"""After a scheduled run stops: note the result on the job and tell its user when needed."""
	if not chat.get("scheduled_job"):
		return
	job = frappe.get_doc("AI Scheduled Job", chat.scheduled_job)
	last_text = next((m.content for m in reversed(chat.messages) if m.role == "assistant" and m.content), "")
	if chat.status == runner.WAITING:
		result = _("Waiting for approval")
		subject = _("Scheduled job {0} needs your approval").format(job.title)
	elif chat.status == runner.FAILED:
		result = _("Failed: {0}").format(chat.error or "")
		subject = _("Scheduled job {0} failed: {1}").format(job.title, chat.error or "")
	else:
		result = last_text[:500] or _("Done")
		subject = (
			_("Scheduled job {0} finished: {1}").format(job.title, last_text[:200])
			if job.notify_every_run
			else None
		)
	_record(job, chat.name, result)
	if subject:
		from techo_ai.channels.notify import notify_users

		notify_users([chat.user], subject, "AI Chat", chat.name)
		from techo_ai.channels import whatsapp

		whatsapp.report(chat, intro=subject)


def _record(job, chat_name, result):
	frappe.db.set_value(
		"AI Scheduled Job",
		job.name,
		{"last_run": now_datetime(), "last_chat": chat_name, "last_result": (result or "")[:1000]},
		update_modified=False,
	)
