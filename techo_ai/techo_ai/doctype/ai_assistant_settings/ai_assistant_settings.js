// Copyright (c) 2026, Techo ERP and contributors
// For license information, please see license.txt

frappe.ui.form.on("AI Assistant Settings", {
	test_connection(frm) {
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save the settings first, then test."));
			return;
		}
		frappe.call({
			method: "techo_ai.api.test_connection",
			freeze: true,
			freeze_message: __("Asking the model to reply..."),
			callback: (r) => {
				const res = r.message || {};
				frappe.msgprint({
					title: res.ok ? __("Connected") : __("Could not connect"),
					indicator: res.ok ? "green" : "red",
					message: frappe.utils.escape_html(res.message || ""),
				});
			},
		});
	},
});
