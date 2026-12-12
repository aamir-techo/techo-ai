// AI Assistant: chats on the left, the conversation in a centred column on the right. The
// assistant works in a background job; this screen polls (and listens for realtime updates) while
// it is thinking, and shows a review card when it wants to change something.
// Styling uses Frappe's own design tokens and icons, so it follows the desk theme, light or dark.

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
const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const icon = (name, size = "sm") => frappe.utils.icon(name, size);
// Lucide's "sparkles" (ISC licence), drawn inline so it shows on every Frappe 16 build
const SPARKLES = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4"/><path d="M22 5h-4"/><path d="M4 17v2"/><path d="M5 18H3"/></svg>`;

const SUGGESTIONS = [
	{ icon: "es-line-time", title: __("What's overdue?"), text: __("Which of my tasks are overdue?") },
	{
		icon: "es-line-add-people",
		title: __("Hand out work"),
		text: __("Create 3 tasks for the pump installation: site survey, wiring and testing. Assign them to Ravi, Amit and Priya, due next Friday, with QC on testing."),
	},
	{ icon: "es-line-chart", title: __("Who owes us?"), text: __("Top 5 customers by outstanding amount, and how long their invoices are overdue.") },
	{ icon: "es-line-email", title: __("Check the inbox"), text: __("Did any supplier bills come in by email this week?") },
];

class TechoAIChat {
	constructor(page) {
		this.page = page;
		this.chat = null;
		this.data = null;
		this.poll = null;
		this.files = [];
		this.chats = [];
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
	}

	// Layout -------------------------------------------------------------------------------------

	make() {
		this.page.main.addClass("techo-ai-page");
		this.$root = $(`
			<div class="techo-ai">
				<aside class="tai-side">
					<button class="btn btn-default btn-sm tai-new">${icon("es-line-add")}<span>${__("New chat")}</span></button>
					<div class="tai-search">${icon("es-line-search")}<input type="text" placeholder="${__("Search chats")}"></div>
					<div class="tai-list"></div>
				</aside>
				<section class="tai-main">
					<div class="tai-scroll"><div class="tai-thread"></div></div>
					<div class="tai-dock">
						<div class="tai-review"></div>
						<div class="tai-composer">
							<div class="tai-files"></div>
							<textarea class="tai-input" rows="1" placeholder="${__("Ask anything, or tell me what to do")}"></textarea>
							<div class="tai-composer-bar">
								<button class="btn btn-xs tai-icon-btn tai-attach" title="${__("Attach bills, photos or spreadsheets")}">${icon("es-line-attachment")}</button>
								<span class="tai-hint">${__("Enter to send · Shift + Enter for a new line")}</span>
								<button class="btn btn-primary btn-xs tai-send" title="${__("Send")}">${icon("es-line-up")}</button>
							</div>
						</div>
					</div>
				</section>
			</div>`).appendTo(this.page.body);
		this.$list = this.$root.find(".tai-list");
		this.$scroll = this.$root.find(".tai-scroll");
		this.$thread = this.$root.find(".tai-thread");
		this.$review = this.$root.find(".tai-review");
		this.$input = this.$root.find(".tai-input");
		this.$send = this.$root.find(".tai-send");
		this.$files = this.$root.find(".tai-files");

		this.$root.find(".tai-new").on("click", () => this.new_chat());
		this.$root.find(".tai-attach").on("click", () => this.attach());
		this.$root.find(".tai-search input").on("input", (e) => this.render_list($(e.target).val()));
		this.$send.on("click", () => this.send());
		this.$input.on("input", () => this.autosize());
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
		this.page.add_menu_item(__("Usage"), () => frappe.set_route("List", "AI Usage Log", "Report"));
		if (this.boot.is_admin) {
			this.page.add_menu_item(__("Scheduled jobs"), () => frappe.set_route("List", "AI Scheduled Job"));
			this.page.add_menu_item(__("Settings"), () => frappe.set_route("Form", "AI Assistant Settings"));
		}
	}

	autosize() {
		const el = this.$input[0];
		el.style.height = "auto";
		el.style.height = Math.min(el.scrollHeight, 220) + "px";
	}

	assistant_name() {
		return (this.boot && this.boot.assistant_name) || __("Assistant");
	}

	avatar() {
		return `<span class="tai-avatar">${SPARKLES}</span>`;
	}

	// States -------------------------------------------------------------------------------------

	show_off() {
		const action = this.boot.is_admin
			? `<a class="btn btn-default btn-sm" href="/app/ai-assistant-settings">${__("Open AI Assistant Settings")}</a>`
			: `<p class="tai-muted">${__("Ask your System Manager to switch it on.")}</p>`;
		this.$thread.html(`<div class="tai-empty">${this.avatar()}<h3>${__("The assistant is switched off")}</h3>${action}</div>`);
		this.$root.find(".tai-dock, .tai-side").hide();
	}

	show_empty() {
		const hour = new Date().getHours();
		const hello = hour < 12 ? __("Good morning") : hour < 17 ? __("Good afternoon") : __("Good evening");
		const first = ((frappe.user_info(frappe.session.user) || {}).fullname || "").split(" ")[0];
		const cards = SUGGESTIONS.map(
			(s) => `<button class="tai-suggestion" data-text="${esc(s.text)}">
				<span class="tai-suggestion-icon">${icon(s.icon)}</span>
				<span class="tai-suggestion-title">${esc(s.title)}</span>
				<span class="tai-suggestion-text">${esc(s.text)}</span>
			</button>`
		).join("");
		this.$thread.html(`
			<div class="tai-empty">
				${this.avatar()}
				<h3>${esc(hello)}${first ? ", " + esc(first) : ""}</h3>
				<p class="tai-muted">${__("I'm {0}. I can look anything up on the site, read bills and emails, and create or change records. You review every change before it happens.", [esc(this.assistant_name())])}</p>
				<div class="tai-suggestions">${cards}</div>
			</div>`);
		this.$thread.find(".tai-suggestion").on("click", (e) => {
			this.$input.val($(e.currentTarget).data("text")).trigger("focus");
			this.autosize();
		});
		this.$review.empty();
		this.set_title(null);
	}

	set_title(text) {
		this.page.set_title(text || __("AI Assistant"));
	}

	new_chat() {
		this.chat = null;
		this.data = null;
		this.sig = null;
		this.live_since(null);
		this.stop_poll();
		frappe.set_route("ai-assistant");
		this.show_empty();
		this.set_busy(false);
		this.render_list();
		this.$input.trigger("focus");
	}

	// Chat list ----------------------------------------------------------------------------------

	refresh_list() {
		if (!this.boot || !this.boot.enabled) return;
		frappe.call({ method: API + "list_chats", type: "GET" }).then((r) => {
			this.chats = r.message || [];
			this.render_list(this.$root.find(".tai-search input").val());
		});
	}

	render_list(filter = "") {
		const q = (filter || "").toLowerCase();
		const rows = this.chats.filter((c) => !q || (c.title || "").toLowerCase().includes(q));
		if (!rows.length) {
			this.$list.html(`<div class="tai-list-empty">${q ? __("No chats match.") : __("Your chats will show here.")}</div>`);
			return;
		}
		const today = frappe.datetime.get_today();
		const week = frappe.datetime.add_days(today, -7);
		const groups = { [__("Today")]: [], [__("Previous 7 days")]: [], [__("Older")]: [] };
		rows.forEach((c) => {
			const day = c.modified.slice(0, 10);
			const key = day >= today ? __("Today") : day >= week ? __("Previous 7 days") : __("Older");
			groups[key].push(c);
		});
		const channel_icon = { WhatsApp: "es-line-chat", Scheduled: "es-line-time" };
		const dot = { Thinking: "blue", "Waiting for approval": "orange", Failed: "red" };
		this.$list.html(
			Object.entries(groups)
				.filter(([, items]) => items.length)
				.map(
					([label, items]) =>
						`<div class="tai-group">${esc(label)}</div>` +
						items
							.map(
								(c) => `<div class="tai-item ${c.name === this.chat ? "active" : ""}" data-name="${esc(c.name)}" title="${esc(c.title)}">
									${channel_icon[c.channel] ? `<span class="tai-item-icon" title="${esc(__(c.channel))}">${icon(channel_icon[c.channel])}</span>` : ""}
									<span class="tai-item-title">${esc(c.title || __("Chat"))}</span>
									${dot[c.status] ? `<span class="tai-dot ${dot[c.status]}" title="${esc(__(c.status))}"></span>` : ""}
									<button class="tai-item-delete" title="${__("Delete chat")}">${icon("es-line-delete")}</button>
								</div>`
							)
							.join("")
				)
				.join("")
		);
		this.$list.find(".tai-item").on("click", (e) => this.load($(e.currentTarget).data("name")));
		this.$list.find(".tai-item-delete").on("click", (e) => {
			e.stopPropagation();
			this.delete_chat($(e.currentTarget).closest(".tai-item").data("name"));
		});
	}

	delete_chat(name) {
		frappe.confirm(__("Delete this chat? The records it created or changed stay as they are."), () => {
			frappe.call({ method: API + "delete_chat", args: { chat: name } }).then(() => {
				if (name === this.chat) this.new_chat();
				this.refresh_list();
			});
		});
	}

	// Conversation -------------------------------------------------------------------------------

	load(name) {
		return frappe.call({ method: API + "get_chat", type: "GET", args: { chat: name } }).then((r) => {
			const before = this.chat === name && this.data ? this.data.status : null;
			if (this.chat !== name && frappe.get_route()[1] !== name) frappe.set_route("ai-assistant", name);
			const fresh = this.chat !== name;
			this.chat = name;
			this.data = r.message;
			if (before && before !== this.data.status) this.refresh_list();
			this.render(fresh);
			this.render_list(this.$root.find(".tai-search input").val());
			if (this.data.status === "Thinking") this.start_poll();
			else this.stop_poll();
		});
	}

	render(fresh) {
		const d = this.data;
		// redraw the conversation only when something new arrived; the loader updates by itself, so
		// its animation runs smoothly between checks
		const sig = [d.name, d.status, d.messages.length, (d.pending || []).length, d.error].join("|");
		const thinking = d.status === "Thinking";
		this.live_since(thinking ? d.elapsed : null);
		if (!fresh && sig === this.sig) {
			this.update_live(d.activity);
			return;
		}
		this.sig = sig;
		const near_bottom = this.$scroll[0].scrollHeight - this.$scroll.scrollTop() - this.$scroll.innerHeight() < 160;
		const open = new Set(this.$thread.find(".tai-steps.open").map((_i, el) => $(el).data("key")).get());
		this.set_title(d.title);
		this.$thread.html(this.turns(d.messages, thinking).join("") + this.tail(d));
		this.$thread.find(".tai-steps").each((_i, el) => {
			if (open.has($(el).data("key"))) $(el).addClass("open");
		});
		this.$thread.find(".tai-steps-toggle").on("click", (e) => $(e.currentTarget).closest(".tai-steps").toggleClass("open"));
		this.$thread.find(".tai-step-row").on("click", (e) => $(e.currentTarget).next(".tai-step-detail").toggle());
		this.$thread.find(".tai-retry").on("click", () => this.call("retry", { chat: this.chat }));
		this.update_live(d.activity);
		this.render_review();
		this.set_busy(thinking);
		if (fresh || near_bottom) this.$scroll.scrollTop(this.$scroll[0].scrollHeight);
	}

	// Loader ---------------------------------------------------------------------------------------

	live_since(elapsed) {
		if (elapsed == null) {
			this.live_started = null;
			clearInterval(this.live_timer);
			this.live_timer = null;
			return;
		}
		// the server says how long the run has been going; the clock then ticks here
		const started = Date.now() - elapsed * 1000;
		if (!this.live_started || Math.abs(this.live_started - started) > 3000) this.live_started = started;
		if (!this.live_timer) this.live_timer = setInterval(() => this.tick(), 500);
	}

	tick() {
		if (!this.live_started) return;
		const s = Math.max(0, Math.floor((Date.now() - this.live_started) / 1000));
		const text = s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
		this.$thread.find(".tai-live-time").text(text);
		// "Thinking" alone says little: rotate a few honest phrases while the model works
		if (this.live_activity === "Thinking") {
			const phrases = [__("Thinking"), __("Working it out"), __("Checking the details"), __("Putting it together")];
			const phrase = phrases[Math.floor(s / 3) % phrases.length];
			const $t = this.$thread.find(".tai-live-text");
			if ($t.text() !== phrase + "\u2026") $t.text(phrase + "\u2026");
		}
	}

	update_live(activity) {
		const labels = { Starting: __("Getting started"), Thinking: __("Thinking") };
		this.live_activity = activity || "Thinking";
		const text = (labels[this.live_activity] || this.live_activity) + "\u2026";
		const $t = this.$thread.find(".tai-live-text");
		if ($t.length && this.live_activity !== "Thinking" && $t.text() !== text) {
			$t.text(text).removeClass("tai-fade-in");
			void $t[0].offsetWidth; // restart the fade for the new step
			$t.addClass("tai-fade-in");
		}
		this.tick();
	}

	live_html(with_skeleton) {
		return `<div class="tai-live">
			<div class="tai-live-line"><span class="tai-spark-sm">${SPARKLES}</span><span class="tai-live-text">${__("Thinking")}\u2026</span><span class="tai-live-time"></span></div>
			${with_skeleton ? '<div class="tai-skeleton"><i></i><i></i><i></i></div>' : ""}
		</div>`;
	}

	loader_message() {
		return `<div class="tai-msg tai-bot tai-pending">
			<span class="tai-avatar tai-avatar-live">${SPARKLES}</span>
			<div class="tai-bot-body"><div class="tai-name">${esc(this.assistant_name())}</div>${this.live_html(true)}</div>
		</div>`;
	}

	turns(messages, thinking = false) {
		// group the assistant's text and steps between two user messages into one turn
		const out = [];
		let turn = null;
		let n = 0;
		const flush = (live = false) => {
			if (turn) out.push(this.render_turn(turn, n++, live));
			turn = null;
		};
		messages.forEach((m) => {
			if (m.kind === "user") {
				flush();
				out.push(this.render_user(m.text));
				return;
			}
			turn = turn || [];
			const last = turn[turn.length - 1];
			if (m.kind === "assistant") turn.push({ text: m.text });
			else if (last && last.steps) last.steps.push(m);
			else turn.push({ steps: [m] });
		});
		// while working, the loader sits inside the reply being built
		flush(thinking);
		this.loader_in_turn = thinking && messages.length && messages[messages.length - 1].kind !== "user";
		return out;
	}

	render_user(text) {
		const files = [];
		const body = (text || "").replace(/\n*\[Attached file: (.+?) \((.+?)\)\]/g, (_m, name) => {
			files.push(name);
			return "";
		});
		const chips = files.map((f) => `<span class="tai-file-chip">${icon("es-line-attachment")}${esc(f)}</span>`).join("");
		return `<div class="tai-msg tai-user">
			<div class="tai-bubble">${esc(body.trim()).replace(/\n/g, "<br>")}${chips ? `<div class="tai-bubble-files">${chips}</div>` : ""}</div>
		</div>`;
	}

	render_turn(turn, n, live = false) {
		// in the order they happened: words, the steps taken, more words
		const body =
			turn.map((item, i) => (item.steps ? this.render_steps(item.steps, `${n}-${i}`) : `<div class="tai-md">${this.markdown(item.text)}</div>`)).join("") +
			(live ? this.live_html(false) : "");
		return `<div class="tai-msg tai-bot ${live ? "tai-pending" : ""}">
			${live ? `<span class="tai-avatar tai-avatar-live">${SPARKLES}</span>` : this.avatar()}
			<div class="tai-bot-body">
				<div class="tai-name">${esc(this.assistant_name())}</div>
				${body}
			</div>
		</div>`;
	}

	render_steps(steps, key = "") {
		const failed = steps.filter((s) => s.outcome === "Failed").length;
		const changes = steps.filter((s) => s.changes && s.outcome === "Done").length;
		let label = steps.length === 1 ? __("1 step") : __("{0} steps", [steps.length]);
		if (changes) label += " · " + (changes === 1 ? __("1 change made") : __("{0} changes made", [changes]));
		if (failed) label += " · " + __("{0} failed", [failed]);
		const icons = { Done: "es-line-check", Failed: "es-line-close-circle", Declined: "es-line-close" };
		const rows = steps
			.map(
				(s) => `<div class="tai-step ${(s.outcome || "").toLowerCase()} ${s.changes ? "change" : ""}">
					<div class="tai-step-row">${icon(icons[s.outcome] || "es-line-dot")}<span>${esc(s.summary)}</span></div>
					<pre class="tai-step-detail">${esc(s.detail || "")}</pre>
				</div>`
			)
			.join("");
		return `<div class="tai-steps ${failed ? "has-failed" : ""}" data-key="${key}">
			<button class="tai-steps-toggle">${icon(failed ? "es-line-alert-circle" : "es-line-double-check")}<span>${esc(label)}</span><span class="tai-chevron">${icon("es-line-down", "xs")}</span></button>
			<div class="tai-steps-list">${rows}</div>
		</div>`;
	}

	tail(d) {
		if (d.status === "Thinking") {
			return this.loader_in_turn ? "" : this.loader_message();
		}
		if (d.status === "Failed") {
			return `<div class="tai-error">
				${icon("es-line-alert-triangle")}
				<div><div>${esc(d.error || __("Something went wrong."))}</div>
				<button class="btn btn-default btn-xs tai-retry">${icon("es-line-reload")}<span>${__("Try again")}</span></button></div>
			</div>`;
		}
		return "";
	}

	render_review() {
		const pending = (this.data && this.data.pending) || [];
		if (this.data.status !== "Waiting for approval" || !pending.length) {
			this.$review.empty().hide();
			return;
		}
		const rows = pending
			.map((p, i) => {
				const a = p.arguments || {};
				const email = a.message
					? `<div class="tai-email">
						${a.to ? `<div class="tai-email-head"><span>${__("To")}</span>${esc([].concat(a.to).join(", "))}</div>` : ""}
						${a.subject ? `<div class="tai-email-head"><span>${__("Subject")}</span>${esc(a.subject)}</div>` : ""}
						<div class="tai-email-body">${esc(a.message).replace(/\n/g, "<br>")}</div>
					</div>`
					: "";
				return `<li class="tai-change">
					<span class="tai-change-n">${i + 1}</span>
					<div class="tai-change-body">
						<div class="tai-change-title">${esc(p.summary)}</div>
						${email}
						<a class="tai-change-more">${__("Details")}</a>
						<pre class="tai-change-args">${esc(JSON.stringify(a, null, 2))}</pre>
					</div>
				</li>`;
			})
			.join("");
		const title = pending.length === 1 ? __("Review 1 change") : __("Review {0} changes", [pending.length]);
		this.$review
			.html(`
				<div class="tai-review-card">
					<div class="tai-review-head">${icon("es-line-alert-circle")}<span>${title}</span></div>
					<ol class="tai-changes">${rows}</ol>
					<div class="tai-review-foot">
						<span class="tai-muted">${__("Nothing changes until you approve. Or type a message to change the plan.")}</span>
						<div class="tai-review-actions">
							<button class="btn btn-default btn-sm tai-decline">${__("Decline")}</button>
							<button class="btn btn-primary btn-sm tai-approve">${pending.length === 1 ? __("Approve") : __("Approve all")}</button>
						</div>
					</div>
				</div>`)
			.show();
		this.$review.find(".tai-change-more").on("click", (e) => $(e.currentTarget).next().toggle());
		this.$review.find(".tai-approve").on("click", () => this.call("decide", { chat: this.chat, approve: 1 }));
		this.$review.find(".tai-decline").on("click", () => this.call("decide", { chat: this.chat, approve: 0 }));
	}

	markdown(text) {
		// escape first: the model's text can quote record content, which must never run as HTML
		const html = frappe.markdown(esc(text || ""));
		const $tmp = $("<div>").html(html);
		$tmp.find("a").each(function () {
			const href = ($(this).attr("href") || "").trim().toLowerCase();
			if (!(href.startsWith("/") || href.startsWith("http://") || href.startsWith("https://"))) $(this).removeAttr("href");
		});
		$tmp.find("table").wrap('<div class="tai-table"></div>');
		return $tmp.html();
	}

	// Sending ------------------------------------------------------------------------------------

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
				.map((f, i) => `<span class="tai-file-chip">${icon("es-line-attachment")}${esc(f.name)}<button data-i="${i}" title="${__("Remove")}">${icon("es-line-close", "xs")}</button></span>`)
				.join("")
		);
		this.$files.toggle(this.files.length > 0);
		this.$files.find("button").on("click", (e) => {
			this.files.splice(+$(e.currentTarget).data("i"), 1);
			this.render_files();
		});
	}

	send() {
		const text = (this.$input.val() || "").trim();
		if ((!text && !this.files.length) || this.busy) return;
		this.set_busy(true);
		const files = this.files.map((f) => f.url);
		// show the message and the loader at once, before the server answers
		if (!this.chat) this.$thread.empty();
		this.$review.empty().hide();
		this.$thread.find(".tai-error").remove();
		const names = this.files.map((f) => `\n[Attached file: ${f.name} (${f.url})]`).join("");
		this.$thread.append(this.render_user(text + names) + this.loader_message());
		this.sig = null;
		this.live_since(0);
		this.update_live("Starting");
		this.$scroll.scrollTop(this.$scroll[0].scrollHeight);
		frappe
			.call({ method: API + "send_message", args: { text, chat: this.chat, files: JSON.stringify(files) } })
			.then((r) => {
				this.$input.val("");
				this.autosize();
				this.files = [];
				this.render_files();
				this.chat = r.message;
				this.load(this.chat);
				this.refresh_list();
			})
			.catch(() => {
				this.set_busy(false);
				this.live_since(null);
				this.$thread.find(".tai-pending").remove();
			});
	}

	call(method, args) {
		this.$review.find("button").prop("disabled", true);
		if (method === "decide" || method === "retry") {
			// the work starts again: show the loader straight away
			this.$review.empty().hide();
			this.$thread.find(".tai-error").remove();
			this.$thread.append(this.loader_message());
			this.sig = null;
			this.live_since(0);
			this.update_live(method === "decide" && args.approve ? "Starting" : "Thinking");
			this.$scroll.scrollTop(this.$scroll[0].scrollHeight);
		}
		return frappe.call({ method: API + method, args }).then(() => this.load(this.chat)).catch(() => this.load(this.chat));
	}

	set_busy(busy) {
		this.busy = busy;
		this.$send.prop("disabled", busy);
		this.$root.find(".tai-composer").toggleClass("busy", busy);
	}

	start_poll() {
		if (this.poll) return;
		this.poll = setInterval(() => {
			if (!this.chat || !document.body.contains(this.$root[0])) return this.stop_poll();
			this.load(this.chat);
		}, 1000);
	}

	stop_poll() {
		clearInterval(this.poll);
		this.poll = null;
	}

	// WhatsApp -----------------------------------------------------------------------------------

	connect_whatsapp() {
		frappe.call({ method: "techo_ai.channels.whatsapp.make_link_code" }).then((r) => {
			const d = r.message || {};
			const dialog = new frappe.ui.Dialog({
				title: __("Connect WhatsApp"),
				fields: [{ fieldtype: "HTML", fieldname: "body" }],
				primary_action_label: d.url ? __("Open WhatsApp") : __("Done"),
				primary_action: () => {
					if (d.url) window.open(d.url, "_blank", "noopener");
					dialog.hide();
				},
			});
			dialog.fields_dict.body.$wrapper.html(`
				<div class="tai-wa">
					${d.linked ? `<p class="tai-muted">${__("Linked now: {0}. A new code links another number instead.", [esc(d.linked)])}</p>` : ""}
					<p>${__("From your phone, send this message to {0}", [`<b>${esc(d.number || __("the company's WhatsApp number"))}</b>`])}</p>
					<div class="tai-wa-code">link ${esc(d.code)}</div>
					<p class="tai-muted">${__("The code works for 15 minutes. After that, message the same number to talk to the assistant.")}</p>
				</div>`);
			dialog.show();
		});
	}
}
