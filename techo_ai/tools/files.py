"""Reading files: invoices and bills as PDF or photos, spreadsheets, text. Files come from email
attachments, from the chat (uploaded on the screen or sent on WhatsApp), or from any record the
person can see."""

from __future__ import annotations

import csv
import io
import os

import frappe

from techo_ai.agent.registry import FileForModel, ai_tool, show_files

IMAGE_TYPES = {
	".png": "image/png",
	".jpg": "image/jpeg",
	".jpeg": "image/jpeg",
	".webp": "image/webp",
	".gif": "image/gif",
}
TEXT_TYPES = {".txt", ".csv", ".md", ".json", ".xml", ".html", ".htm", ".tsv"}
MAX_TEXT = 15000
MAX_PDF_PAGES = 20
MAX_BYTES = 8 * 1024 * 1024


def get_file(file: str):
	"""A File the person may read, by its URL (/private/files/bill.pdf) or its ID."""
	name = frappe.db.get_value("File", {"file_url": file}, "name") or (
		file if frappe.db.exists("File", file) else None
	)
	if not name:
		raise frappe.DoesNotExistError(f"There is no file {file}.")
	doc = frappe.get_doc("File", name)
	if not frappe.has_permission("File", "read", doc=doc):
		raise frappe.PermissionError("You cannot open this file.")
	if doc.is_folder:
		raise frappe.ValidationError("That is a folder, not a file.")
	return doc


def file_bytes(doc) -> bytes:
	"""The file exactly as stored. File.get_content() can return text: on some Frappe 16 releases it
	decodes any file that happens to decode (a PNG decodes as Windows-1252), which corrupts images."""
	path = doc.get_full_path()
	if not path or not os.path.exists(path):
		raise frappe.DoesNotExistError(f"The file {doc.file_name} is not on this server.")
	if os.path.getsize(path) > MAX_BYTES:
		raise frappe.ValidationError("The file is larger than 8 MB, too large to read here.")
	with open(path, "rb") as f:
		return f.read()


@ai_tool(describe=lambda file="", **_: f"Read file {os.path.basename(str(file))}")
def read_file(file: str) -> dict | str:
	"""Read a file: a PDF (an invoice, a bill, a statement), a photo or screenshot, a spreadsheet
	(.xlsx or .csv) or a text file. Text is returned as text; photos and scanned PDFs are shown to
	you to read directly.

	Args:
		file: The file's URL, for example /private/files/zoom-invoice.pdf, or its File ID.
	"""
	doc = get_file(file)
	ext = os.path.splitext(doc.file_name or doc.file_url or "")[1].lower()
	content = file_bytes(doc)
	if ext in IMAGE_TYPES:
		return show_files(
			f"Image {doc.file_name}:", [FileForModel(doc.file_url, IMAGE_TYPES[ext], doc.file_name)]
		)
	if ext == ".pdf":
		text, pages = _pdf_text(content)
		if len(text.strip()) >= 80:
			return f"PDF {doc.file_name}, {pages} page(s):\n\n{text[:MAX_TEXT]}"
		# a scan with no text layer: let the model read the pages itself
		return show_files(
			f"PDF {doc.file_name} has no text layer (a scan), so it is shown as a file:",
			[FileForModel(doc.file_url, "application/pdf", doc.file_name)],
		)
	if ext in (".xlsx", ".xlsm"):
		return f"Spreadsheet {doc.file_name}:\n\n{_xlsx_text(content)[:MAX_TEXT]}"
	if ext in TEXT_TYPES:
		return f"{doc.file_name}:\n\n{content.decode('utf-8', errors='replace')[:MAX_TEXT]}"
	raise frappe.ValidationError(
		f"Files of type {ext or 'unknown'} cannot be read. PDF, images, .xlsx, .csv and text work."
	)


def _pdf_text(content: bytes) -> tuple[str, int]:
	from pypdf import PdfReader

	reader = PdfReader(io.BytesIO(content))
	parts = []
	for i, page in enumerate(reader.pages[:MAX_PDF_PAGES]):
		parts.append(f"--- page {i + 1} ---\n{page.extract_text() or ''}")
	return "\n".join(parts), len(reader.pages)


def _xlsx_text(content: bytes) -> str:
	from openpyxl import load_workbook

	wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
	out = io.StringIO()
	writer = csv.writer(out)
	for ws in wb.worksheets[:3]:
		out.write(f"--- sheet {ws.title} ---\n")
		for i, row in enumerate(ws.iter_rows(values_only=True)):
			if i >= 200:
				out.write("... more rows not shown\n")
				break
			writer.writerow(["" if v is None else v for v in row])
	return out.getvalue()


@ai_tool(describe=lambda doctype="", name="", **_: f"Listed files on {doctype} {name}")
def list_attachments(doctype: str, name: str) -> list[dict]:
	"""List the files attached to a record (read them with read_file).

	Args:
		doctype: The exact DocType name.
		name: The record ID.
	"""
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": doctype, "attached_to_name": name, "is_folder": 0},
		fields=["file_name", "file_url", "creation"],
		order_by="creation desc",
		limit=50,
	) or [{"note": "No files are attached."}]


def _describe_attach(file="", doctype="", name="", **_):
	return f"Attach {os.path.basename(str(file))} to {doctype} {name}"


@ai_tool(requires_confirmation=True, describe=_describe_attach)
def attach_file(file: str, doctype: str, name: str) -> dict:
	"""Attach a file (for example the supplier's PDF bill) to a record (for example the Purchase
	Invoice made from it), so the original stays with the record.

	Args:
		file: The file's URL or File ID.
		doctype: The record's DocType.
		name: The record ID.
	"""
	from techo_ai.tools.records import _check_allowed

	_check_allowed(doctype)
	src = get_file(file)
	target = frappe.get_doc(doctype, name)
	target.check_permission("write")
	copy = frappe.get_doc(
		{
			"doctype": "File",
			"file_url": src.file_url,
			"file_name": src.file_name,
			"is_private": src.is_private,
			"attached_to_doctype": doctype,
			"attached_to_name": name,
		}
	)
	copy.insert(ignore_permissions=True)
	from techo_ai.agent.audit import note_change

	note_change(target, f"File {src.file_name} attached")
	return {"attached": src.file_name, "to": f"{doctype} {name}"}
