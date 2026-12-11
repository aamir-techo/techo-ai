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
	whatsapp_check(frm) {
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save the settings first, then check."));
			return;
		}
		frappe.call({
			method: "techo_ai.channels.whatsapp.setup_check",
			freeze: true,
			callback: (r) => {
				const res = r.message || {};
				const esc = frappe.utils.escape_html;
				let html = `<p>${esc(res.message || "")}</p>`;
				if (res.ok) {
					html += `<p>${__("In Meta, under WhatsApp > Configuration > Webhook, enter:")}</p>
						<p><b>${__("Callback URL")}</b><br><code>${esc(res.webhook_url)}</code></p>
						<p><b>${__("Verify token")}</b><br><code>${esc(res.verify_token)}</code></p>
						<p>${__("Then subscribe to the messages field.")}</p>`;
				}
				frappe.msgprint({ title: res.ok ? __("WhatsApp is connected") : __("WhatsApp check failed"), indicator: res.ok ? "green" : "red", message: html });
				frm.reload_doc();
			},
		});
	},
});
