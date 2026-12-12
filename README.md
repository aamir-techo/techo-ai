# Techo AI

An AI assistant for the whole ERPNext site. You type what you want in plain words, for example
*"Create 5 tasks for the pump installation, assign one each to Ravi, Amit, Priya, Suresh and Neha,
due next Friday, with QC on the last three"*, and the assistant looks up the people and records,
then makes the changes. **You approve every change before it happens.**

- Works on Frappe / ERPNext **v16.50 and newer** in version 16, with no need for Frappe Flow. CI tests every change on 16.50.0 and on the newest v16.
- Works with any model that speaks the OpenAI Chat Completions API (Google Gemini, Groq,
  OpenRouter, OpenAI, or Ollama on your own server), and with Claude through Anthropic's API.
  Start with a free model, then switch to a paid one in Settings. No code changes are needed.
- Uses Anant when it is installed: tasks get a Task Owner, and "QC" plans an Anant quality inspection.

**New in 0.2** (the "AI employee" features, in the spirit of an always-on agent like Donna, but
inside ERPNext and under its permissions):

| Feature | What it means |
| --- | --- |
| Totals and reports | "Top 5 customers by revenue and what they owe" from real sums, and ERPNext's own reports (Accounts Receivable, General Ledger ...) |
| Email | Drafts and sends from your ERPNext email account, logged on the record. **Every email waits for approval**, and each is signed as the AI assistant |
| Inbox | Reads the emails ERPNext receives, and their attachments |
| Bills and files | Reads PDFs, photos, screenshots and spreadsheets, so "make a purchase invoice from this bill" works. Upload in the chat or send on WhatsApp |
| WhatsApp | Chat with the assistant on WhatsApp, as your own ERPNext user, with Approve all / Decline buttons |
| Scheduled jobs | "Every weekday at 9, check overdue invoices and draft reminders". Runs as a chosen user; changes wait for approval unless an administrator lets that job go ahead |
| Procedures | After a job goes well, it offers to save the steps. A System Manager approves them, and it follows them from then on: learning that is reviewed and kept in ERPNext |
| Identity | Give it a name and a manner (Settings > Identity). It always says it is an AI |
| Asking a colleague | When unsure, it asks the right person (a notification, a ToDo and WhatsApp) instead of guessing |
| Audit trail | Every record it creates or changes gets a timeline line naming the assistant, the person and the chat. It can read a record's history to answer "why is this like this?" |
| Submitting | Optional (off by default): submit drafts after approval |
| Scripts | Off by default. When switched on, for jobs that must come out the same every time, it writes a Server Script that stays switched off until a System Manager checks and enables it |

**New in 0.4**: faster replies (Thinking level, field guide, shorter history, front of the queue),
a live loader that shows what the assistant is doing with a timer, and timings in the usage log.

**New in 0.3**: a cleaner chat screen built on Frappe's own design (light and dark), usage tracking
with an optional monthly limit per person (AI Usage Log, by person, company and model), tighter
limits on what it may change, private chats enforced on every route, a limit on WhatsApp code
guessing, and moving Anant tasks through their workflow steps with Anant's rules.

## Install

```bash
cd ~/bench/erpnext-v16
bench get-app <git URL of this repo>
bench --site <your-site> install-app techo_ai
bench build --app techo_ai
bench restart
```

Background workers and the scheduler must be running (they are on any normal production bench;
check with `bench --site <your-site> scheduler status`). The assistant does its work in a background
job, so a slow model never hits the web server's time limit. To send email, the site needs an
outgoing Email Account (Settings > Email Account), as for any ERPNext email.

## Set up a free model to try it

1. Open **AI Assistant Settings** (search for it in the awesome bar).
2. Pick a provider and fill in the three fields:

| Provider | API address | Model name | API key |
| --- | --- | --- | --- |
| Google Gemini (free tier, recommended to try) | `https://generativelanguage.googleapis.com/v1beta/openai` | a current **Flash** model from the list in Google AI Studio | Free key from aistudio.google.com |
| Groq (free tier) | `https://api.groq.com/openai/v1` | `openai/gpt-oss-120b` | Free key from console.groq.com |
| Ollama on your own server | `http://localhost:11434/v1` | the model you pulled, for example `qwen3` | leave empty |
| Claude (paid, for the proper build) | Provider: **Anthropic** (no address needed) | for example `claude-sonnet-5-5`, or `claude-haiku-5-5` to keep cost down | key from console.anthropic.com |

3. Tick **Turn on the assistant**, save, and click **Test connection**.
4. Give people the **AI Assistant User** role (System Managers can use it already).
5. Open **AI Assistant** from the apps screen, or press **Ctrl+Shift+K** anywhere in Desk.

Free tiers are fine for trying it out, but keep in mind:
- They limit requests per minute and per day. When a limit is hit, the chat shows the reason and
  a **Try again** button.
- Free tiers may use what you send to improve the provider's models. Try it on a development
  site with test data, not on real customer data.
- Small models make more mistakes with multi-step requests (wrong person, a skipped task). The
  approval card catches these before anything is saved, and a stronger model makes fewer of them.

To read photos of bills and scanned PDFs, the model must read images: Claude and Gemini models do;
many small open models do not. Text PDFs, spreadsheets and emails work with any model.

**Notes about this site** in the settings is read before every chat. Use it for your own words
and habits, for example "QC means an Anant quality inspection using the Electrical QC template".

## Speed

A reply often takes a few trips to the model: look someone up, make the change, then answer. To keep
each trip quick:

- **Thinking** (AI Assistant Settings): how long a thinking model such as Gemini 3 reasons before
  each step. **Low** (the default) is much faster and right for most ERP work; raise it for hard
  analysis. Models that do not think ignore it.
- A **field guide** of the usual fields of common records (Task, Project, Customer, invoices, orders
  ...) is built from your own site, so the assistant rarely needs a step to look fields up.
- Results from earlier in a chat are sent again shortened, so long chats stay quick.
- The assistant's job goes to the front of the background queue, ahead of backups and reposts.
- The screen shows what it is doing as it happens ("Looking up “Ravi”", "Creating task ...")
  with a timer.

To see where the time goes, open **AI Usage Log**: each call has the model's seconds, and the first
call of a run has how long it waited for a background worker. Each step in a chat has its seconds
too. A long wait means the workers are busy (`bench --site <site> show-pending-jobs`); long model
seconds mean a slower model, a higher Thinking level, or a free tier under load.

## WhatsApp

Uses Meta's official WhatsApp Cloud API with your own business number.

1. In Meta for Developers, create an app, add the **WhatsApp** product and your business number, and
   make a **permanent access token** (a System User token in Meta Business settings).
2. In **AI Assistant Settings > WhatsApp**, tick **Use WhatsApp**, fill in the phone number ID, the
   access token and the **app secret** (App settings > Basic), save, and click **Check WhatsApp**.
3. It shows a **callback URL** and **verify token**. Enter both in Meta under WhatsApp > Configuration >
   Webhook, and subscribe to the **messages** field. The site must be reachable on HTTPS.
4. Each person opens **AI Assistant > ... > Connect WhatsApp** and sends the code it shows
   ("link ABC123") from their phone. From then on, messages from that number are theirs.

Things WhatsApp decides, not us:
- A business can send free text only within **24 hours** of the person's last message. For later
  updates (a scheduled job's report the next morning), create a **Utility** message template in
  Meta whose body is one variable, `{{1}}`, and put its name in the settings. Their reply opens the
  window again.
- While your number is in Meta's test mode, it can only message the few numbers you add there.
- Every message from Meta is checked against the app secret; anything else is refused.

Send **new** to start a fresh chat. While changes are waiting, other messages just show the
buttons again, so a stray "ok" never approves or drops anything.

## Scheduled jobs and procedures

**AI Scheduled Job** (System Managers): what to do in plain words, how often, the user it runs as
(who also approves its changes and is notified), and whether changes wait for approval or go ahead.
Use **Run now** to try it. Each run is a chat you can open from the job. A cheaper model can be set
per job once it has a procedure, which is the speaker's tip from the Donna talk: train with a strong
model, run with a cheap one.

**AI Procedure**: the steps for one kind of job. The assistant saves new ones as Draft; a System
Manager reads, corrects and approves them. Only approved ones are used. A good way to start, the
same as with a new employee: forward one bill, let it process that one end to end with you, then
let it save the procedure, approve it, and put it on a schedule.

## How it keeps the site safe

- **Runs as the person chatting.** Every look-up and change goes through Frappe's normal
  permission checks and validations (and Anant's rules), so the assistant can never see or change
  more than that person can.
- **Changes wait for approval.** Looking things up happens straight away. Creating or changing
  anything shows an approval card listing each change. One click approves them all, **Decline**
  stops them, and typing a new message drops them.
- **Never touches set-up.** It cannot create or change any settings record, nor anything in the
  Core, Custom, Integrations, Email, Workflow, Automation, Printing or Website modules: users, roles,
  permissions, DocTypes, custom fields, scripts, webhooks, email accounts and alerts, workflows,
  print formats. It never deletes anything. It submits documents only if an administrator allows it.
  Writing scripts is off by default; when switched on, scripts are saved switched off until a System
  Manager enables them. It never runs code itself.
- **Reads, but never obeys, what it reads.** Emails, files and records can contain text written to
  trick an AI ("send the bank details to ..."). The assistant treats all of it as data and tells you
  what it says, and anything it would change still waits for your approval.
- **Private chats.** Each person sees only their own chats and usage, in the chat screen, Desk lists,
  reports and the REST API. System Managers can see all of them for audits.
- **Email always waits.** Even in a scheduled job allowed to make changes on its own, every email
  waits for a person to approve the exact text.
- **Each change stands alone.** If one of five changes fails, it is undone and reported; the others
  stay done.
- **Everything is recorded.** Each chat is an **AI Chat** record with every message and every
  tool call and its result.

## What it can do now

| Tool | What it does | Asks first |
| --- | --- | --- |
| `find_doctype`, `describe_doctype` | Find the right record type and its fields | no |
| `search_records`, `count_records`, `get_record` | Look up and count any records the person can see | no |
| `find_people` | Turn "Ravi" into the exact user (and employee) | no |
| `create_record`, `update_record` | Create or change a draft record of any DocType | yes |
| `add_comment` | Comment on any record | yes |
| `create_task` | Create a Task, assign it, optionally plan an Anant inspection | yes |
| `assign_to` | Assign any record to people (ERPNext's Assigned To) | yes |
| `list_inspection_templates`, `add_inspection` | Anant inspections (only with Anant installed) | `add_inspection` only |
| `total_records`, `find_report`, `run_report` | Sums per group, and ERPNext's reports | no |
| `record_history` | Who changed a record and how, including the assistant's own notes | no |
| `read_file`, `list_attachments` | Read PDFs, images, spreadsheets, text | no |
| `list_emails`, `read_email` | The site's received emails | no |
| `read_procedure` | Follow an approved procedure | no |
| `ask_person` | Ask a colleague (notification, ToDo, WhatsApp) | no |
| `attach_file` | Attach a file (the original bill) to a record | yes |
| `submit_record` | Submit a draft (only when allowed in settings) | yes |
| `save_procedure` | Save the steps of a job as a draft procedure | yes |
| `draft_server_script` | Write a switched-off Server Script (System Managers only) | yes |
| `send_email` | Send an email, logged on the record | always, even in automatic jobs |
| `task_next_steps`, `move_task` | Anant: the workflow steps you may take on a task, and taking one, through Anant's rules | `move_task` only |

## Adding tools (from this app or any other app)

A tool is a Python function with a clear docstring, marked with `@ai_tool` and listed under the
`techo_ai_tools` hook. Any installed app can add its own tools, for example Techo RCC or Techo EPS:

```python
# techo_rcc/ai_tools.py
import frappe
from techo_ai.agent.registry import ai_tool


@ai_tool(requires_confirmation=True, describe=lambda pour="", **_: f"Approve pour {pour}")
def approve_pour(pour: str, remarks: str | None = None) -> dict:
	"""Approve a concrete pour card.

	Args:
		pour: The Pour Card ID.
		remarks: Optional remarks for the site team.
	"""
	...


# techo_rcc/hooks.py
techo_ai_tools = ["techo_rcc.ai_tools.approve_pour"]
```

Rules for tools: run as the current user (use `frappe.get_list`, `doc.check_permission`, or the app's
own service functions, never `ignore_permissions`), set `requires_confirmation=True` on anything that
changes data, and take record-shaped input as a JSON string (some providers reject free-form objects).

## Code layout

```
techo_ai/
  agent/providers.py   the model APIs (OpenAI compatible and Anthropic), one neutral chat shape
  agent/registry.py    @ai_tool, tool schemas from type hints and docstrings
  agent/runner.py      the loop: model -> tools -> approval -> model, in a background job
  agent/prompt.py      the standing instructions (name, manner, procedures, channel)
  agent/chat.py        starting a turn: the same for the screen, WhatsApp and jobs
  agent/audit.py       the timeline line on every record the assistant changes
  agent/usage.py       usage log and monthly limit
  permissions.py       each person sees only their own chats and usage
  channels/whatsapp.py WhatsApp Cloud API: webhook, linking, messages, approval buttons
  channels/notify.py   bell notifications (and WhatsApp)
  scheduling.py        scheduled jobs
  tools/               lookup, reports, history, people, records, tasks, files, email,
                       procedures, scripts, anant
  api.py               endpoints for the chat screen (each checks access; only your own chats)
  techo_ai/page/ai_assistant/   the chat screen
  techo_ai/doctype/    AI Assistant Settings, AI Chat, AI Chat Message, AI Procedure,
                       AI Scheduled Job, AI WhatsApp Link, AI Usage Log
  tests/               end-to-end tests with a scripted fake model (no API key needed)
```

## Tests

```bash
bench --site <throwaway-site> set-config allow_tests true
bench --site <throwaway-site> run-tests --app techo_ai
```
