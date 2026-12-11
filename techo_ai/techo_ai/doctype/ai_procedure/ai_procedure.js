// Copyright (c) 2026, Techo ERP and contributors
// For license information, please see license.txt

frappe.ui.form.on("AI Procedure", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.status === "Draft" && frappe.user.has_role("System Manager")) {
			frm.add_custom_button(__("Approve"), () => {
				frm.set_value("status", "Approved");
				frm.save();
			}).addClass("btn-primary");
		}
		if (frm.doc.status === "Draft") {
			frm.set_intro(__("The assistant uses this procedure only after a System Manager approves it. Read the steps, correct them if needed, then Approve."), "orange");
		}
	},
});
