// Opens the AI Assistant from anywhere in Desk: Ctrl+Shift+K, or "AI Assistant" in the search bar
// (the page is listed there like any other page).
$(document).on("app_ready", function () {
	const roles = (frappe.boot && frappe.boot.user && frappe.boot.user.roles) || [];
	if (!roles.includes("AI Assistant User") && !roles.includes("System Manager")) return;
	frappe.ui.keys.add_shortcut({
		shortcut: "ctrl+shift+k",
		action: () => frappe.set_route("ai-assistant"),
		description: __("Open the AI Assistant"),
		ignore_inputs: false,
	});
});
