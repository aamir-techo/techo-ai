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
