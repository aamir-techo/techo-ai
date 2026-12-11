# Copyright (c) 2026, Techo ERP and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from techo_ai import scheduling


class AIScheduledJob(Document):
	def validate(self):
		self.cron = scheduling.cron_for(self)
		if not frappe.db.get_value("User", {"name": self.run_as, "enabled": 1}):
			frappe.throw(_("{0} is not an active user.").format(self.run_as))
		from techo_ai.api import can_use

		if not can_use(self.run_as):
			frappe.throw(_("{0} needs the AI Assistant User role to run jobs.").format(self.run_as))
		before = self.get_doc_before_save()
		timing_changed = before is None or before.cron != self.cron or (self.enabled and not before.enabled)
		if self.enabled and (timing_changed or not self.next_run):
			self.next_run = scheduling.next_run(self.cron)
		if not self.enabled:
			self.next_run = None
