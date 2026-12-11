// Copyright (c) 2026, Techo ERP and contributors
// For license information, please see license.txt

// A chat reads best on the AI Assistant screen; its owner is taken there.
frappe.ui.form.on("AI Chat", {
	refresh(frm) {
		if (frm.doc.user === frappe.session.user) {
			frappe.set_route("ai-assistant", frm.doc.name);
		}
	},
});
