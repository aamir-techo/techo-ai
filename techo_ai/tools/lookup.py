"""Tools that only read. They never ask for approval and only see what the person can see."""

from __future__ import annotations

import frappe

from techo_ai.agent.registry import ai_tool, parse_json_arg

LAYOUT_TYPES = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading", "Image"}
HIDDEN_KEYS = {
	"_user_tags",
	"_comments",
	"_assign",
	"_liked_by",
	"_seen",
	"doctype",
	"idx",
	"parentfield",
	"parenttype",
	"parent",
}
MAX_ROWS = 100


def _require_read(doctype: str):
	if not frappe.db.exists("DocType", doctype):
		raise frappe.DoesNotExistError(
			f"There is no DocType called {doctype}. Use find_doctype to look it up."
		)
	if not frappe.has_permission(doctype, "read"):
		raise frappe.PermissionError(f"You cannot read {doctype} records.")


@ai_tool(describe=lambda text="", **_: f"Looked for record types matching \u201c{text}\u201d")
def find_doctype(text: str) -> list[dict]:
	"""Find the DocType (record type) to use, by part of its name. For example "sales order",
	"task", "leave", "purchase". Returns only types the person can read.

	Args:
		text: Part of the DocType name, in any case.
	"""
	rows = frappe.get_all(
		"DocType",
		filters={"istable": 0, "name": ["like", f"%{text.strip()}%"]},
		fields=["name", "module", "issingle", "is_submittable"],
		order_by="name asc",
		limit=40,
	)
	found = [r for r in rows if frappe.has_permission(r.name, "read")]
	return found[:15] or [
		{"note": f"No DocType you can read matches {text!r}. Try a shorter or different word."}
	]


@ai_tool(describe=lambda doctype="", **_: f"Read the fields of {doctype}")
def describe_doctype(doctype: str) -> dict:
	"""List the fields of a DocType: field name, label, type, options and whether it is required.
	Child tables are listed with their own fields. Use this before creating or searching records of
	a DocType you have not used yet.

	Args:
		doctype: The exact DocType name, for example "Task" or "Sales Order".
	"""
	_require_read(doctype)
	meta = frappe.get_meta(doctype)
	out = {
		"doctype": doctype,
		"title_field": meta.title_field or "name",
		"is_submittable": bool(meta.is_submittable),
		"fields": _fields(meta),
	}
	tables = {}
	for f in meta.fields:
		if f.fieldtype in ("Table", "Table MultiSelect") and f.options:
			tables[f.fieldname] = {"child_doctype": f.options, "fields": _fields(frappe.get_meta(f.options))}
	if tables:
		out["child_tables"] = tables
	return out


def _fields(meta) -> list[dict]:
	fields = []
	for f in meta.fields:
		if f.fieldtype in LAYOUT_TYPES or f.hidden:
			continue
		row = {"fieldname": f.fieldname, "label": f.label, "type": f.fieldtype}
		if f.options and f.fieldtype in ("Link", "Select", "Table", "Table MultiSelect", "Dynamic Link"):
			row["options"] = f.options if f.fieldtype != "Select" else [o for o in f.options.split("\n") if o]
		if f.reqd:
			row["required"] = True
		if f.read_only:
			row["read_only"] = True
		if f.default:
			row["default"] = f.default
		fields.append(row)
	return fields


@ai_tool(
	describe=lambda doctype="", text=None, **_: (
		f"Searched {doctype}" + (f" for \u201c{text}\u201d" if text else "")
	)
)
def search_records(
	doctype: str,
	filters: str | None = None,
	fields: list[str] | None = None,
	text: str | None = None,
	order_by: str | None = None,
	limit: int = 20,
) -> list[dict]:
	"""Find records of a DocType. Returns only records the person can see.

	Args:
		doctype: The exact DocType name, for example "Task", "Project", "Customer".
		filters: Optional JSON object of field conditions. A plain value means equals; a pair means
			[operator, value], with operators like "=", "!=", ">", "<", ">=", "<=", "like", "in",
			"not in", "between", "is" ("set" / "not set"). Example:
			{"status": "Open", "exp_end_date": ["<", "2026-12-31"], "subject": ["like", "%pump%"]}
		fields: Field names to return. Leave empty for the ID and the title.
		text: Optional words to match in the record ID, title and search fields.
		order_by: For example "modified desc" or "exp_end_date asc".
		limit: How many rows at most (up to 100).
	"""
	_require_read(doctype)
	meta = frappe.get_meta(doctype)
	if not fields:
		fields = ["name"]
		if meta.title_field and meta.title_field != "name":
			fields.append(meta.title_field)
	or_filters = None
	if text:
		search_on = {"name", meta.title_field or "name", *(meta.get_search_fields() or [])}
		or_filters = {f: ["like", f"%{text}%"] for f in search_on if f == "name" or meta.has_field(f)}
	return frappe.get_list(
		doctype,
		filters=_filters(filters),
		or_filters=or_filters,
		fields=fields,
		order_by=order_by or "modified desc",
		limit=max(1, min(int(limit or 20), MAX_ROWS)),
	)


@ai_tool(
	describe=lambda doctype="", group_by=None, **_: (
		f"Counted {doctype}" + (f" by {group_by}" if group_by else "")
	)
)
def count_records(doctype: str, filters: str | None = None, group_by: str | None = None) -> dict | list[dict]:
	"""Count records of a DocType the person can see, optionally grouped by one field (for example
	tasks by status, or orders by customer).

	Args:
		doctype: The exact DocType name.
		filters: Optional JSON object of field conditions, the same as in search_records.
		group_by: Optional field name to count by.
	"""
	_require_read(doctype)
	flt = _filters(filters)
	if group_by:
		if group_by != "name" and not frappe.get_meta(doctype).has_field(group_by):
			raise ValueError(f"{doctype} has no field called {group_by}.")
		return _counted(doctype, flt, [group_by], group_by=group_by, order_by="count desc", limit=MAX_ROWS)
	rows = _counted(doctype, flt, [])
	return {"count": rows[0].count if rows else 0}


NUMBER_TYPES = {"Currency", "Float", "Int", "Percent"}


def _counted(doctype, filters, fields, **kwargs):
	return _aggregated(doctype, filters, fields, [("COUNT", "*", "count")], **kwargs)


def _aggregated(doctype, filters, fields, aggregates: list[tuple[str, str, str]], **kwargs):
	"""get_list with aggregate columns, as (function, field, alias). Newer Frappe 16 releases take
	{"SUM": "field"}; older ones take the SQL text."""
	try:
		return frappe.get_list(
			doctype,
			filters=filters,
			fields=[*fields, *({fn: f, "as": alias} for fn, f, alias in aggregates)],
			**kwargs,
		)
	except Exception:
		text = [f"{fn.lower()}({f}) as {alias}" for fn, f, alias in aggregates]
		return frappe.get_list(doctype, filters=filters, fields=[*fields, *text], **kwargs)


def _describe_total(doctype="", sum_fields=None, group_by=None, **_):
	what = ", ".join(sum_fields or [])
	return f"Added up {what} of {doctype}" + (f" by {group_by}" if group_by else "")


@ai_tool(describe=_describe_total)
def total_records(
	doctype: str,
	sum_fields: list[str],
	filters: str | None = None,
	group_by: str | None = None,
	order_by: str | None = None,
	limit: int = 20,
) -> dict | list[dict]:
	"""Add up number fields (amounts, quantities) of the records of a DocType the person can see,
	in total or per group. Each row also has the number of records. Examples: grand_total of
	submitted Sales Orders; outstanding_amount of unpaid Sales Invoices per customer, highest first.

	Args:
		doctype: The exact DocType name, for example "Sales Invoice".
		sum_fields: Number fields to add up, for example ["grand_total", "outstanding_amount"].
		filters: Optional JSON object of field conditions, the same as in search_records. Remember
			{"docstatus": 1} to count only submitted documents.
		group_by: Optional field to total by, for example "customer" or "status".
		order_by: Optional, for example "total_grand_total desc". Totals are named total_<field>.
		limit: How many groups at most (up to 100).
	"""
	_require_read(doctype)
	meta = frappe.get_meta(doctype)
	if not sum_fields:
		raise ValueError("Give at least one number field to add up.")
	for f in sum_fields:
		df = meta.get_field(f)
		if not df or df.fieldtype not in NUMBER_TYPES:
			raise ValueError(
				f"{f} is not a number field of {doctype}. Use describe_doctype to see its fields."
			)
	aggregates = [("SUM", f, f"total_{f}") for f in sum_fields] + [("COUNT", "*", "count")]
	flt = _filters(filters)
	if not group_by:
		rows = _aggregated(doctype, flt, [], aggregates)
		return dict(rows[0]) if rows else {}
	if group_by != "name" and not meta.has_field(group_by):
		raise ValueError(f"{doctype} has no field called {group_by}.")
	return _aggregated(
		doctype,
		flt,
		[group_by],
		aggregates,
		group_by=group_by,
		order_by=order_by or f"total_{sum_fields[0]} desc",
		limit=max(1, min(int(limit or 20), MAX_ROWS)),
	)


@ai_tool(describe=lambda doctype="", name="", **_: f"Opened {doctype} {name}")
def get_record(doctype: str, name: str, fields: list[str] | None = None) -> dict:
	"""Read one record in full, including its child table rows.

	Args:
		doctype: The exact DocType name.
		name: The record ID, for example "TASK-2026-00012".
		fields: Optional field names to return, to keep the answer short.
	"""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	data = _clean(doc.as_dict(convert_dates_to_str=True))
	if fields:
		keep = set(fields) | {"name"}
		data = {k: v for k, v in data.items() if k in keep}
	return data


def _clean(value):
	if isinstance(value, dict):
		return {
			k: _clean(v)
			for k, v in value.items()
			if k not in HIDDEN_KEYS and v not in (None, "", [], 0.0) and not (k.startswith("_"))
		}
	if isinstance(value, list):
		return [_clean(v) for v in value]
	return value


def _filters(filters):
	if filters in (None, "", {}, []):
		return None
	if isinstance(filters, list):
		return filters
	if isinstance(filters, str) and filters.strip().startswith("["):
		return frappe.parse_json(filters)
	return parse_json_arg(filters, "filters")
