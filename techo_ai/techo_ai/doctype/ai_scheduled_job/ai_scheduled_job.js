// Copyright (c) 2026, Techo ERP and contributors
// For license information, please see license.txt

frappe.ui.form.on("AI Scheduled Job", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Run now"), () => {
			frappe.call({ method: "techo_ai.scheduling.run_now", args: { name: frm.doc.name } }).then((r) => {
				frappe.show_alert({ message: r.message, indicator: "green" });
			});
		});
		if (frm.doc.last_chat) {
			frm.add_custom_button(__("Open last run"), () => frappe.set_route("ai-assistant", frm.doc.last_chat));
		}
	},
});
