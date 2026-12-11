app_name = "techo_ai"
app_title = "Techo AI"
app_publisher = "Techo ERP"
app_description = "An AI assistant for the whole ERPNext site"
app_email = "info@techo.net.in"
app_license = "mit"

# Needs only Frappe. ERPNext, Anant and other apps add tools when they are installed.
required_apps = ["frappe"]

add_to_apps_screen = [
	{
		"name": "techo_ai",
		"logo": "/assets/techo_ai/images/techo-ai-logo.svg",
		"title": "AI Assistant",
		"route": "/app/ai-assistant",
		"has_permission": "techo_ai.api.can_use",
	}
]

# The "Ask AI" button in the Desk navbar and the Ctrl+Shift+K shortcut.
app_include_js = "/assets/techo_ai/js/techo_ai_launcher.js"

# A person sees only their own chats and usage (System Managers see all).
permission_query_conditions = {
	"AI Chat": "techo_ai.permissions.chat_query",
	"AI Usage Log": "techo_ai.permissions.usage_query",
}
has_permission = {
	"AI Chat": "techo_ai.permissions.own_record",
	"AI Usage Log": "techo_ai.permissions.own_record",
}

after_install = "techo_ai.install.after_install"
after_migrate = "techo_ai.install.after_migrate"

# Tools the assistant can use. Each entry is the dotted path of a function decorated with
# techo_ai.agent.registry.ai_tool. Other apps can add their own tools by listing them under the
# same hook in their hooks.py; tools whose app is not installed hide themselves.
techo_ai_tools = [
	# looking things up (never asks for approval)
	"techo_ai.tools.lookup.find_doctype",
	"techo_ai.tools.lookup.describe_doctype",
	"techo_ai.tools.lookup.search_records",
	"techo_ai.tools.lookup.count_records",
	"techo_ai.tools.lookup.get_record",
	"techo_ai.tools.lookup.total_records",
	"techo_ai.tools.reports.find_report",
	"techo_ai.tools.reports.run_report",
	"techo_ai.tools.history.record_history",
	"techo_ai.tools.people.find_people",
	"techo_ai.tools.files.read_file",
	"techo_ai.tools.files.list_attachments",
	"techo_ai.tools.email.list_emails",
	"techo_ai.tools.email.read_email",
	"techo_ai.tools.procedures.read_procedure",
	# asking a colleague: a notification and a ToDo, never asks for approval
	"techo_ai.tools.people.ask_person",
	# changing data (asks for approval first)
	"techo_ai.tools.records.create_record",
	"techo_ai.tools.records.update_record",
	"techo_ai.tools.records.submit_record",
	"techo_ai.tools.records.add_comment",
	"techo_ai.tools.tasks.create_task",
	"techo_ai.tools.tasks.assign_to",
	"techo_ai.tools.files.attach_file",
	"techo_ai.tools.procedures.save_procedure",
	"techo_ai.tools.scripts.draft_server_script",
	# always asks for approval, even in jobs that make changes without asking
	"techo_ai.tools.email.send_email",
	# Anant (only when Anant is installed)
	"techo_ai.tools.anant.list_inspection_templates",
	"techo_ai.tools.anant.add_inspection",
	"techo_ai.tools.anant.task_next_steps",
	"techo_ai.tools.anant.move_task",
]

# Scheduled jobs: every five minutes, start the AI Scheduled Jobs that are due.
scheduler_events = {
	"cron": {
		"*/5 * * * *": ["techo_ai.scheduling.run_due_jobs"],
	}
}
