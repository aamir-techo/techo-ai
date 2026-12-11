"""Anant tools. They hide themselves when Anant is not installed, and go through Anant's own
services, so Anant's rules (duties, who may inspect, feature switches) apply as on its screens."""

from __future__ import annotations

from typing import Literal

import frappe

from techo_ai.agent.registry import ai_tool


def _anant_installed() -> bool:
	return "anant" in frappe.get_installed_apps()


@ai_tool(
	available=_anant_installed, describe=lambda kind="Quality", **_: f"Listed {kind} inspection templates"
)
def list_inspection_templates(kind: Literal["Quality", "Safety"] = "Quality") -> list[dict]:
	"""List the enabled Anant inspection templates of one kind, to pick one for a task.

	Args:
		kind: Quality (QC) or Safety.
	"""
	rows = frappe.get_list(
		"Anant Inspection Template",
		filters={"enabled": 1, "check_type": kind},
		fields=["name", "check_type", "description"],
		order_by="name asc",
		limit=50,
	)
	return rows or [
		{"note": f"There are no enabled {kind} inspection templates. Someone must make one in Anant first."}
	]


@ai_tool(
	requires_confirmation=True,
	available=_anant_installed,
	describe=lambda task="", template="", **_: f"Plan inspection “{template}” on task {task}",
)
def add_inspection(task: str, template: str) -> dict:
	"""Plan an Anant quality or safety inspection on an existing task, from a template. The task
	then cannot be finished until the inspection passes.

	Args:
		task: The Task ID, for example TASK-2026-00012.
		template: The inspection template name (see list_inspection_templates).
	"""
	from anant.services.checks import add_planned

	from techo_ai.agent.audit import note_change

	check = add_planned(task, template)
	note_change(frappe.get_doc("Task", task), f"Inspection {check.name} planned")
	return {"task": task, "inspection": check.name, "inspection_type": check.doctype, "status": check.status}


@ai_tool(available=_anant_installed, describe=lambda task="", **_: f"Checked the next steps of {task}")
def task_next_steps(task: str) -> dict:
	"""The workflow steps the person may take on an Anant task right now (for example Start,
	Submit for Review, Approve, Send Back, Complete), with its current stage. Use before move_task.

	Args:
		task: The Task ID.
	"""
	from anant.api.task import allowed_steps

	stage, status = frappe.db.get_value("Task", task, ["anant_stage", "status"]) or (None, None)
	return {"task": task, "stage": stage, "status": status, "steps_you_can_take": allowed_steps(task)}


def _describe_move(task="", action="", **_):
	return f"{action} on task {task}"


@ai_tool(requires_confirmation=True, available=_anant_installed, describe=_describe_move)
def move_task(task: str, action: str, notes: str | None = None) -> dict:
	"""Take a workflow step on an Anant task (Start, Submit for Review, Approve, Send Back,
	Complete ...), through Anant's own rules: reviews, inspections that must pass, who may approve.
	Never change a task's status or stage with update_record; use this.

	Args:
		task: The Task ID.
		action: The step, exactly as task_next_steps lists it.
		notes: Submission notes, or the reason when sending work back (required then).
	"""
	from anant.api.task import move

	from techo_ai.agent.audit import note_change

	result = move(task, action, notes)
	note_change(frappe.get_doc("Task", task), f"Step “{action}” taken")
	return {"task": task, "action": action, "stage_now": (result or {}).get("stage")}
