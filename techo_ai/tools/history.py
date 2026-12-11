"""Who changed a record and how: for questions like "why is this invoice like this?" or an
auditor asking what the assistant did."""

from __future__ import annotations

import json

import frappe
from frappe.utils import strip_html

from techo_ai.agent.registry import ai_tool


@ai_tool(describe=lambda doctype="", name="", **_: f"Read the history of {doctype} {name}")
def record_history(doctype: str, name: str, limit: int = 20) -> dict:
	"""The change history of one record: who changed which fields and when, plus timeline notes
	(including the ones the assistant leaves when it creates or changes a record, which name the
	chat it was done in).

	Args:
		doctype: The exact DocType name.
		name: The record ID.
		limit: How many changes at most, newest first.
	"""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	limit = max(1, min(int(limit or 20), 50))
	changes = []
	for v in frappe.get_all(
		"Version",
		filters={"ref_doctype": doctype, "docname": name},
		fields=["owner", "creation", "data"],
		order_by="creation desc",
		limit=limit,
	):
		data = json.loads(v.data or "{}")
		entry = {"when": str(v.creation), "by": v.owner}
		if data.get("changed"):
			entry["changed"] = [{"field": c[0], "from": c[1], "to": c[2]} for c in data["changed"][:20]]
		if data.get("added"):
			entry["rows_added"] = [r[0] for r in data["added"]][:10]
		if data.get("removed"):
			entry["rows_removed"] = [r[0] for r in data["removed"]][:10]
		changes.append(entry)
	notes = [
		{
			"when": str(c.creation),
			"by": c.owner,
			"type": c.comment_type,
			"text": strip_html(c.content or "")[:300],
		}
		for c in frappe.get_all(
			"Comment",
			filters={
				"reference_doctype": doctype,
				"reference_name": name,
				"comment_type": ["in", ["Info", "Comment", "Edit", "Created", "Submitted", "Cancelled"]],
			},
			fields=["owner", "creation", "comment_type", "content"],
			order_by="creation desc",
			limit=limit,
		)
	]
	return {
		"record": f"{doctype} {name}",
		"created": {"by": doc.owner, "when": str(doc.creation)},
		"last_changed": {"by": doc.modified_by, "when": str(doc.modified)},
		"changes": changes,
		"timeline": notes,
	}
