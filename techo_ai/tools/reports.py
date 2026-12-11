"""ERPNext's own reports (Accounts Receivable, General Ledger, Stock Balance ...), run with the
person's permissions. Reports already know the business rules (ageing, balances), so the assistant
uses them instead of rebuilding the numbers from raw records."""

from __future__ import annotations

import frappe

from techo_ai.agent.registry import ai_tool, parse_json_arg

MAX_REPORT_ROWS = 60


@ai_tool(describe=lambda text="", **_: f"Looked for reports matching “{text}”")
def find_report(text: str) -> list[dict]:
	"""Find reports the person can run, by part of their name. For example "receivable", "ledger",
	"stock balance", "sales analytics", "trial balance".

	Args:
		text: Part of the report name.
	"""
	rows = frappe.get_all(
		"Report",
		filters={
			"disabled": 0,
			"name": ["like", f"%{text.strip()}%"],
			"report_type": ["in", ["Script Report", "Query Report", "Report Builder"]],
		},
		fields=["name", "report_type", "ref_doctype", "module"],
		order_by="name asc",
		limit=40,
	)
	found = []
	for r in rows:
		try:
			if frappe.get_doc("Report", r.name).is_permitted() and frappe.has_permission(
				r.ref_doctype, "report"
			):
				found.append(r)
		except Exception:
			continue
	return found[:15] or [{"note": f"No report you can run matches {text!r}."}]


def _describe_report(report_name="", filters=None, **_):
	return f"Ran report {report_name}"


@ai_tool(describe=_describe_report)
def run_report(report_name: str, filters: str | None = None, limit: int = 30) -> dict:
	"""Run an ERPNext report and return its rows. Most finance reports need "company", and many
	need "from_date" and "to_date" (YYYY-MM-DD); if a filter is missing, the error says which.
	Examples: "Accounts Receivable" with {"company": "...", "report_date": "2026-12-12"} for unpaid
	invoices with ageing; "General Ledger" with {"company": "...", "from_date": ..., "to_date": ...,
	"account": ["..."]} to check an account's balance.

	Args:
		report_name: The exact report name, from find_report.
		filters: JSON object of the report's filters.
		limit: How many rows to return at most (up to 60). The total row count is always given.
	"""
	from frappe.desk.query_report import run

	flt = parse_json_arg(filters, "filters")
	if "company" not in flt:
		company = frappe.defaults.get_user_default("Company")
		if company:
			flt["company"] = company
	data = run(report_name, filters=flt, ignore_prepared_report=True)
	columns = [_column(c) for c in data.get("columns") or []]
	rows = []
	for row in data.get("result") or []:
		if isinstance(row, dict):
			rows.append(
				{
					c["label"]: row.get(c["fieldname"])
					for c in columns
					if row.get(c["fieldname"]) not in (None, "")
				}
			)
		elif isinstance(row, list | tuple):
			rows.append({c["label"]: v for c, v in zip(columns, row, strict=False) if v not in (None, "")})
	limit = max(1, min(int(limit or 30), MAX_REPORT_ROWS))
	out = {"report": report_name, "filters": flt, "row_count": len(rows), "rows": rows[:limit]}
	if len(rows) > limit:
		out["note"] = f"Showing {limit} of {len(rows)} rows. Narrow the filters to see others."
	if data.get("message"):
		out["message"] = frappe.utils.strip_html(str(data["message"]))
	return out


def _column(c) -> dict:
	if isinstance(c, dict):
		name = c.get("fieldname") or c.get("label")
		return {"fieldname": name, "label": c.get("label") or name}
	# old style "Label:Type/Options:Width"
	label = str(c).split(":")[0]
	return {"fieldname": frappe.scrub(label), "label": label}
