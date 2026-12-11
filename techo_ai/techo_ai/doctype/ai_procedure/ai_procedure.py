# Copyright (c) 2026, Techo ERP and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class AIProcedure(Document):
	def validate(self):
		before = self.get_doc_before_save()
		becoming_approved = self.status == "Approved" and (before is None or before.status != "Approved")
		if becoming_approved:
			if "System Manager" not in frappe.get_roles():
				frappe.throw(_("Only a System Manager can approve a procedure."), frappe.PermissionError)
			self.approved_by = frappe.session.user
			self.approved_on = now_datetime()
		elif before is not None and before.status == "Approved" and self.status == "Approved":
			changed = any(before.get(f) != self.get(f) for f in ("title", "when_to_use", "steps"))
			if changed and "System Manager" not in frappe.get_roles():
				frappe.throw(
					_("Only a System Manager can change an approved procedure."), frappe.PermissionError
				)
