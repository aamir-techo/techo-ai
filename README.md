# Techo AI

An AI assistant for the whole ERPNext site. You type what you want in plain words, for example
*"Create 5 tasks for the pump installation, assign one each to Ravi, Amit, Priya, Suresh and Neha,
due next Friday, with QC on the last three"*, and the assistant looks up the people and records,
then makes the changes. **You approve every change before it happens.**

- Works on Frappe / ERPNext **v16** (built for v16.50; it does not need Frappe Flow).
- Works with any model that speaks the OpenAI Chat Completions API (Google Gemini, Groq,
  OpenRouter, OpenAI, or Ollama on your own server), and with Claude through Anthropic's API.
  Start with a free model, then switch to a paid one in Settings. No code changes are needed.
- Uses Anant when it is installed: tasks get a Task Owner, and "QC" plans an Anant quality inspection.

## Install

```bash
cd ~/bench/erpnext-v16
bench get-app <git URL of this repo>
bench --site <your-site> install-app techo_ai
bench build --app techo_ai
bench restart
```

Background workers must be running (they are on any normal production bench). The assistant does its
work in a background job, so a slow model never hits the web server's time limit.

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

**Notes about this site** in the settings is read before every chat. Use it for your own words
and habits, for example "QC means an Anant quality inspection using the Electrical QC template".

## How it keeps the site safe

- **Runs as the person chatting.** Every look-up and change goes through Frappe's normal
  permission checks and validations (and Anant's rules), so the assistant can never see or change
  more than that person can.
- **Changes wait for approval.** Looking things up happens straight away. Creating or changing
  anything shows an approval card listing each change. One click approves them all, **Decline**
  stops them, and typing a new message drops them.
- **Never touches set-up.** It does not create or change users, roles, permissions, DocTypes,
  custom fields, scripts, workflows or its own settings, and it never submits or deletes documents.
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
  agent/prompt.py      the standing instructions
  tools/               lookup, people, records, tasks, anant
  api.py               endpoints for the chat screen (each checks access; only your own chats)
  techo_ai/page/ai_assistant/   the chat screen
  techo_ai/doctype/    AI Assistant Settings, AI Chat, AI Chat Message
  tests/               end-to-end tests with a scripted fake model (no API key needed)
```

## Tests

```bash
bench --site <throwaway-site> set-config allow_tests true
bench --site <throwaway-site> run-tests --app techo_ai
```
