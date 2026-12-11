# Copyright (c) 2026, Techo ERP and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class AIAssistantSettings(Document):
	def validate(self):
		self.base_url = (self.base_url or "").strip().rstrip("/")
		self.model = (self.model or "").strip()
		if not self.max_steps or self.max_steps < 1:
			self.max_steps = 20
		if not self.timeout or self.timeout < 10:
			self.timeout = 90
