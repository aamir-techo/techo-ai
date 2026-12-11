// AI Assistant: chat on the left, the conversation on the right. The assistant works in a
// background job; this screen polls (and listens for realtime updates) while it is thinking, and
// shows an approval card when it wants to change something.

frappe.pages["ai-assistant"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("AI Assistant"), single_column: true });
	wrapper.techo_ai = new TechoAIChat(page);
};

frappe.pages["ai-assistant"].on_page_show = function (wrapper) {
	if (!wrapper.techo_ai) return;
	wrapper.techo_ai.refresh_list();
	// /app/ai-assistant/<chat> opens that chat (links from notifications and jobs)
	const chat = frappe.get_route()[1];
	if (chat && chat !== wrapper.techo_ai.chat) wrapper.techo_ai.load(chat);
};

const API = "techo_ai.api.";
const EXAMPLES = [
	__("Which of my tasks are overdue?"),
	__("Create 5 tasks for the pump installation: site survey, foundation, pump fixing, wiring, testing. Assign one to each of Ravi, Amit, Priya, Suresh and Neha, due next Friday, with QC on the last three."),
	__("How many open tasks does each project have?"),
	__("Show the latest 10 sales orders with customer and grand total."),
];

class TechoAIChat {
	constructor(page) {
		this.page = page;
		this.chat = null;
		this.data = null;
		this.poll = null;
		this.files = [];
		this.make();
		frappe.call({ method: API + "bootinfo", type: "GET" }).then((r) => {
			this.boot = r.message || {};
			if (!this.boot.enabled) return this.show_off();
			this.refresh_list();
			const chat = frappe.get_route()[1];
			if (chat) this.load(chat);
			else this.show_empty();
			this.make_menu();
		});
		frappe.realtime.on("techo_ai_chat_update", (msg) => {
			if (msg && msg.chat === this.chat) this.load(this.chat);
			this.refresh_list();
		});
		this.page.set_primary_action(__("New chat"), () => this.new_chat(), "add");
	}

	make() {
		this.$root = $(`
			<div class="techo-ai">
				<div class="techo-ai-side">
					<div class="techo-ai-side-title">${__("Your chats")}</div>
					<div class="techo-ai-list"></div>
				</div>
				<div class="techo-ai-main">
					<div class="techo-ai-messages"></div>
					<div class="techo-ai-approval"></div>
					<div class="techo-ai-files"></div>
					<div class="techo-ai-composer">
						<button class="btn btn-default btn-sm techo-ai-attach" title="${__("Attach files: bills, photos, spreadsheets")}">${frappe.utils.icon("attachment", "sm")}</button>
						<textarea class="form-control techo-ai-input" rows="2"
							placeholder="${__("Tell the assistant what to look up or do. Enter sends, Shift+Enter adds a line.")}"></textarea>
						<button class="btn btn-primary btn-sm techo-ai-send">${__("Send")}</button>
					</div>
				</div>
			</div>`).appendTo(this.page.body);
		this.$list = this.$root.find(".techo-ai-list");
		this.$messages = this.$root.find(".techo-ai-messages");
		this.$approval = this.$root.find(".techo-ai-approval");
		this.$input = this.$root.find(".techo-ai-input");
		this.$send = this.$root.find(".techo-ai-send");
		this.$files = this.$root.find(".techo-ai-files");
		this.$send.on("click", () => this.send());
		this.$root.find(".techo-ai-attach").on("click", () => this.attach());
		this.$input.on("keydown", (e) => {
			if (e.key === "Enter" && !e.shiftKey) {
				e.preventDefault();
				this.send();
			}
		});
	}

	make_menu() {
		if (this.boot.whatsapp) {
			this.page.add_menu_item(this.boot.whatsapp_linked ? __("WhatsApp is linked") : __("Connect WhatsApp"), () => this.connect_whatsapp());
		}
		this.page.add_menu_item(__("Procedures"), () => frappe.set_route("List", "AI Procedure"));
		if (this.boot.is_admin) {
			this.page.add_menu_item(__("Scheduled jobs"), () => frappe.set_route("List", "AI Scheduled Job"));
			this.page.add_menu_item(__("Settings"), () => frappe.set_route("Form", "AI Assistant Settings"));
		}
	}

	connect_whatsapp() {
		frappe.call({ method: "techo_ai.channels.whatsapp.make_link_code" }).then((r) => {
			const d = r.message || {};
			const esc = frappe.utils.escape_html;
			const linked = d.linked ? `<p class="text-muted">${__("Linked now: {0}. Sending a new code links another number instead.", [esc(d.linked)])}</p>` : "";
			const open = d.url ? `<p><a class="btn btn-primary btn-sm" href="${esc(d.url)}" target="_blank" rel="noopener">${__("Open WhatsApp")}</a></p>` : "";
			frappe.msgprint({
				title: __("Connect WhatsApp"),
				message: `${linked}<p>${__("From your phone, send this message to {0}:", [`<b>${esc(d.number || __("the company's WhatsApp number"))}</b>`])}</p>
					<h3 style="letter-spacing:2px">link ${esc(d.code)}</h3>
					${open}<p class="text-muted small">${__("The code works for 15 minutes. After that, message the same number to talk to the assistant.")}</p>`,
			});
		});
	}

	attach() {
		new frappe.ui.FileUploader({
			allow_multiple: true,
			make_attachments_public: false,
			restrictions: { allowed_file_types: [".pdf", ".png", ".jpg", ".jpeg", ".webp", ".xlsx", ".csv", ".txt"] },
			on_success: (file) => {
				this.files.push({ url: file.file_url, name: file.file_name });
				this.render_files();
			},
		});
	}

	render_files() {
		this.$files.html(
			this.files
				.map((f, i) => `<span class="techo-ai-file">${frappe.utils.escape_html(f.name)} <a data-i="${i}">×</a></span>`)
				.join("")
		);
		this.$files.find("a").on("click", (e) => {
			this.files.splice(+$(e.currentTarget).data("i"), 1);
			this.render_files();
		});
	}

	show_off() {
		const admin = this.boot.is_admin
			? `<p><a class="btn btn-default btn-sm" href="/app/ai-assistant-settings">${__("Open AI Assistant Settings")}</a></p>`
			: `<p>${__("Ask your System Manager to switch it on.")}</p>`;
		this.$messages.html(`<div class="techo-ai-empty"><h4>${__("The assistant is switched off")}</h4>${admin}</div>`);
		this.$root.find(".techo-ai-composer").hide();
	}

	show_empty() {
		const examples = EXAMPLES.map((t) => `<button class="btn btn-default btn-xs techo-ai-example">${frappe.utils.escape_html(t)}</button>`).join("");
		this.$messages.html(`
			<div class="techo-ai-empty">
				<h4>${__("What should I do?")}</h4>
				<p class="text-muted">${__("I can look things up anywhere on the site and create or change records for you. You approve every change before it happens.")}</p>
				<div class="techo-ai-examples">${examples}</div>
			</div>`);
		this.$messages.find(".techo-ai-example").on("click", (e) => {
			this.$input.val($(e.currentTarget).text()).trigger("focus");
		});
		this.$approval.empty();
	}

	new_chat() {
		this.chat = null;
		this.data = null;
		this.stop_poll();
		frappe.set_route("ai-assistant");
		this.show_empty();
		this.set_busy(false);
		this.$list.find(".active").removeClass("active");
		this.$input.trigger("focus");
	}

	refresh_list() {
		if (!this.boot || !this.boot.enabled) return;
		frappe.call({ method: API + "list_chats", type: "GET" }).then((r) => {
			const rows = r.message || [];
			this.$list.html(
				rows.length
					? rows
							.map(
								(c) => `
						<div class="techo-ai-chat ${c.name === this.chat ? "active" : ""}" data-name="${c.name}">
							<div class="ellipsis">${frappe.utils.escape_html(c.title || __("Chat"))}</div>
							<div class="techo-ai-chat-meta">${this.status_badge(c.status)} ${this.channel_badge(c.channel)} ${frappe.datetime.prettyDate(c.modified)}</div>
						</div>`
							)
							.join("")
					: `<div class="text-muted small">${__("No chats yet.")}</div>`
			);
			this.$list.find(".techo-ai-chat").on("click", (e) => this.load($(e.currentTarget).data("name")));
		});
	}

	channel_badge(channel) {
		const labels = { WhatsApp: __("WhatsApp"), Scheduled: __("Scheduled") };
		return labels[channel] ? `<span class="indicator-pill gray">${labels[channel]}</span>` : "";
	}

	status_badge(status) {
		const colors = { Thinking: "blue", "Waiting for approval": "orange", Failed: "red" };
		return colors[status] ? `<span class="indicator-pill ${colors[status]}">${__(status)}</span>` : "";
	}

	load(name) {
		return frappe.call({ method: API + "get_chat", type: "GET", args: { chat: name } }).then((r) => {
			const before = this.chat === name && this.data ? this.data.status : null;
			if (this.chat !== name && frappe.get_route()[1] !== name) frappe.set_route("ai-assistant", name);
			this.chat = name;
			this.data = r.message;
			if (before && before !== this.data.status) this.refresh_list();
			this.render();
			this.$list.find(".techo-ai-chat").removeClass("active");
			this.$list.find(`[data-name="${name}"]`).addClass("active");
			if (this.data.status === "Thinking") this.start_poll();
			else this.stop_poll();
		});
	}

	render() {
		const d = this.data;
		const html = d.messages.map((m) => this.render_message(m)).join("");
		let tail = "";
		if (d.status === "Thinking") {
			tail = `<div class="techo-ai-thinking"><span class="techo-ai-dot"></span><span class="techo-ai-dot"></span><span class="techo-ai-dot"></span> ${__("Working...")}</div>`;
		} else if (d.status === "Failed") {
			tail = `<div class="techo-ai-error">
				<div>${frappe.utils.escape_html(d.error || __("Something went wrong."))}</div>
				<button class="btn btn-default btn-xs techo-ai-retry">${__("Try again")}</button>
			</div>`;
		}
		this.$messages.html(html + tail);
		this.$messages.find(".techo-ai-retry").on("click", () => this.call("retry", { chat: this.chat }));
		this.$messages.find(".techo-ai-step-toggle").on("click", (e) => $(e.currentTarget).next().toggle());
		this.render_approval();
		this.set_busy(d.status === "Thinking");
		this.$messages.scrollTop(this.$messages[0].scrollHeight);
	}

	render_message(m) {
		if (m.kind === "user") {
			return `<div class="techo-ai-msg user"><div class="techo-ai-bubble">${frappe.utils.escape_html(m.text).replace(/\n/g, "<br>")}</div></div>`;
		}
		if (m.kind === "assistant") {
			return `<div class="techo-ai-msg assistant"><div class="techo-ai-bubble">${this.markdown(m.text)}</div></div>`;
		}
		const icon = { Done: "✓", Failed: "✗", Declined: "–" }[m.outcome] || "•";
		const cls = (m.outcome || "").toLowerCase();
		return `<div class="techo-ai-step ${cls} ${m.changes ? "changes" : ""}">
			<a class="techo-ai-step-toggle">${icon} ${frappe.utils.escape_html(m.summary)}</a>
			<pre class="techo-ai-step-detail" style="display:none">${frappe.utils.escape_html(m.detail || "")}</pre>
		</div>`;
	}

	render_approval() {
		const pending = (this.data && this.data.pending) || [];
		if (this.data.status !== "Waiting for approval" || !pending.length) {
			this.$approval.empty().hide();
			return;
		}
		const rows = pending
			.map(
				(p) => `<li>
					<div>${frappe.utils.escape_html(p.summary)}</div>
					${p.arguments && p.arguments.message ? `<div class="techo-ai-email-preview">${frappe.utils.escape_html(p.arguments.message).replace(/\n/g, "<br>")}</div>` : ""}
					<a class="small text-muted techo-ai-args-toggle">${__("Details")}</a>
					<pre class="techo-ai-args" style="display:none">${frappe.utils.escape_html(JSON.stringify(p.arguments, null, 2))}</pre>
				</li>`
			)
			.join("");
		const title = pending.length === 1 ? __("The assistant wants to make this change") : __("The assistant wants to make these {0} changes", [pending.length]);
		this.$approval
			.html(`
				<div class="techo-ai-approval-card">
					<div class="techo-ai-approval-title">${title}</div>
					<ol>${rows}</ol>
					<div class="techo-ai-approval-actions">
						<button class="btn btn-primary btn-sm techo-ai-approve">${pending.length === 1 ? __("Approve") : __("Approve all")}</button>
						<button class="btn btn-default btn-sm techo-ai-decline">${__("Decline")}</button>
						<span class="text-muted small">${__("Or type a message to change the plan.")}</span>
					</div>
				</div>`)
			.show();
		this.$approval.find(".techo-ai-args-toggle").on("click", (e) => $(e.currentTarget).next().toggle());
		this.$approval.find(".techo-ai-approve").on("click", () => this.call("decide", { chat: this.chat, approve: 1 }));
		this.$approval.find(".techo-ai-decline").on("click", () => this.call("decide", { chat: this.chat, approve: 0 }));
	}

	markdown(text) {
		// escape first: the model's text can quote record content, which must never run as HTML
		const html = frappe.markdown(frappe.utils.escape_html(text || ""));
		const $tmp = $("<div>").html(html);
		$tmp.find("a").each(function () {
			const href = ($(this).attr("href") || "").trim().toLowerCase();
			if (!(href.startsWith("/") || href.startsWith("http://") || href.startsWith("https://"))) $(this).removeAttr("href");
		});
		$tmp.find("table").addClass("table table-bordered table-sm");
		return $tmp.html();
	}

	send() {
		const text = (this.$input.val() || "").trim();
		if ((!text && !this.files.length) || this.busy) return;
		this.set_busy(true);
		const files = this.files.map((f) => f.url);
		frappe
			.call({ method: API + "send_message", args: { text, chat: this.chat, files: JSON.stringify(files) } })
			.then((r) => {
				this.$input.val("");
				this.files = [];
				this.render_files();
				this.chat = r.message;
				this.load(this.chat);
				this.refresh_list();
			})
			.catch(() => this.set_busy(false));
	}

	call(method, args) {
		this.$approval.find("button").prop("disabled", true);
		return frappe.call({ method: API + method, args }).then(() => this.load(this.chat)).catch(() => this.load(this.chat));
	}

	set_busy(busy) {
		this.busy = busy;
		this.$send.prop("disabled", busy);
	}

	start_poll() {
		if (this.poll) return;
		this.poll = setInterval(() => {
			if (!this.chat || !document.body.contains(this.$root[0])) return this.stop_poll();
			this.load(this.chat);
		}, 2500);
	}

	stop_poll() {
		clearInterval(this.poll);
		this.poll = null;
	}
}
