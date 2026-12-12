"""Talking to the model.

The chat is kept in one neutral shape, and each provider class turns it into its own API format:

	{"role": "user", "content": "Make 5 tasks ..."}
	{"role": "assistant", "content": "text or empty", "tool_calls": [{"id": "c1", "name": "create_task", "arguments": {...}}]}
	{"role": "tool", "tool_call_id": "c1", "name": "create_task", "content": "result text",
	 "media": [{"mime": "image/png", "data": "<base64>", "name": "bill.png"}]}   # media is optional

Two kinds of provider cover what Techo AI needs:
- OpenAICompatible: OpenAI's Chat Completions format, which Google Gemini, Groq, OpenRouter,
  OpenAI and Ollama (on your own server) all accept. Most free models are reached this way.
- Anthropic: Claude through Anthropic's Messages API.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field

import requests

ANTHROPIC_URL = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2023-06-01"


class ProviderError(Exception):
	"""A model call failed. The message is written for the person using the assistant."""


@dataclass
class Reply:
	text: str = ""
	tool_calls: list[dict] = field(default_factory=list)
	input_tokens: int = 0
	output_tokens: int = 0


class Provider:
	def __init__(
		self,
		model: str,
		api_key: str | None = None,
		base_url: str | None = None,
		timeout: int = 90,
		effort: str | None = None,
	):
		self.model = model
		self.api_key = api_key or ""
		self.base_url = (base_url or "").rstrip("/")
		self.timeout = timeout
		# how hard a thinking model reasons before answering: "low" is much faster for ERP work
		self.effort = (effort or "").lower() or None
		# called with the seconds about to be waited, when the provider asks us to slow down
		self.on_wait = None

	def complete(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
		raise NotImplementedError

	def _post(self, url: str, headers: dict, body: dict) -> dict:
		"""POST with one retry when the provider is busy or rate-limits us."""
		last = None
		for attempt in range(2):
			try:
				resp = requests.post(url, headers=headers, json=body, timeout=self.timeout)
			except requests.Timeout as e:
				raise ProviderError(
					f"The model did not answer within {self.timeout} seconds. Try again, or raise the wait time in AI Assistant Settings."
				) from e
			except requests.RequestException as e:
				raise ProviderError(f"Could not reach the model at {url}: {e}") from e
			if resp.status_code < 400:
				try:
					return resp.json()
				except ValueError as e:
					raise ProviderError("The model sent back something that is not JSON.") from e
			last = resp
			if resp.status_code in (429, 500, 502, 503, 529) and attempt == 0:
				wait = min(_retry_after(resp), 20)
				if self.on_wait:
					self.on_wait(wait)
				time.sleep(wait)
				continue
			break
		raise ProviderError(_error_text(last))


def _retry_after(resp) -> float:
	try:
		return float(resp.headers.get("retry-after") or 3)
	except ValueError:
		return 3


def _error_text(resp) -> str:
	detail = ""
	try:
		data = resp.json()
		err = data.get("error") if isinstance(data, dict) else None
		if isinstance(err, dict):
			detail = err.get("message") or json.dumps(err)
		elif isinstance(data, list) and data and isinstance(data[0], dict):
			detail = (data[0].get("error") or {}).get("message", "")
		else:
			detail = str(err or data)
	except ValueError:
		detail = (resp.text or "")[:500]
	status = resp.status_code
	if status in (401, 403):
		lead = "The model provider refused the API key. Check the key in AI Assistant Settings."
	elif status == 404:
		lead = "The model or API address was not found. Check the model name and API address."
	elif status == 429:
		lead = "The model provider's limit was reached (free tiers allow only so many requests a minute or a day). Wait a little and try again."
	else:
		lead = f"The model provider answered with error {status}."
	return f"{lead} Details: {detail}".strip()


# OpenAI compatible (Gemini, Groq, OpenRouter, OpenAI, Ollama) ---------------------------------


class OpenAICompatible(Provider):
	def complete(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
		if not self.base_url:
			raise ProviderError("Set the API address in AI Assistant Settings.")
		body: dict = {"model": self.model, "messages": self.to_api(system, messages)}
		if tools:
			body["tools"] = [{"type": "function", "function": t} for t in tools]
			body["tool_choice"] = "auto"
		headers = {"Content-Type": "application/json"}
		if self.api_key:
			headers["Authorization"] = f"Bearer {self.api_key}"
		url = f"{self.base_url}/chat/completions"
		if self.effort and not _effort_refused(self.base_url, self.model):
			try:
				return self.from_api(self._post(url, headers, {**body, "reasoning_effort": self.effort}))
			except ProviderError as e:
				# models that do not think refuse the setting: remember, and ask again without it
				if "reasoning" not in str(e).lower():
					raise
				_remember_effort_refused(self.base_url, self.model)
		return self.from_api(self._post(url, headers, body))

	@staticmethod
	def to_api(system: str, messages: list[dict]) -> list[dict]:
		out: list[dict] = [{"role": "system", "content": system}]
		media: list[dict] = []

		def flush():
			# Chat Completions tool results are text only: files from tools follow as one user
			# message, after all the results of that turn
			if media:
				parts: list[dict] = [{"type": "text", "text": "Files from the tool results above:"}]
				for f in media:
					url = f"data:{f['mime']};base64,{f['data']}"
					if f["mime"].startswith("image/"):
						parts.append({"type": "image_url", "image_url": {"url": url}})
					else:
						parts.append(
							{"type": "file", "file": {"filename": f.get("name") or "file", "file_data": url}}
						)
				out.append({"role": "user", "content": parts})
				media.clear()

		for m in messages:
			if m["role"] != "tool":
				flush()
			if m["role"] == "user":
				out.append({"role": "user", "content": m.get("content") or ""})
			elif m["role"] == "assistant":
				msg: dict = {"role": "assistant", "content": m.get("content") or ""}
				if m.get("tool_calls"):
					msg["tool_calls"] = []
					for c in m["tool_calls"]:
						call = {
							"id": c["id"],
							"type": "function",
							"function": {
								"name": c["name"],
								"arguments": json.dumps(c.get("arguments") or {}),
							},
						}
						if c.get("extra"):
							# provider data that must travel back with the call (Gemini's thought signatures)
							call["extra_content"] = c["extra"]
						msg["tool_calls"].append(call)
				out.append(msg)
			elif m["role"] == "tool":
				out.append(
					{"role": "tool", "tool_call_id": m["tool_call_id"], "content": m.get("content") or ""}
				)
				media.extend(m.get("media") or [])
		flush()
		return out

	@staticmethod
	def from_api(data: dict) -> Reply:
		try:
			message = data["choices"][0]["message"]
		except (KeyError, IndexError, TypeError) as e:
			raise ProviderError(
				f"The model sent back an answer Techo AI cannot read: {str(data)[:300]}"
			) from e
		calls = []
		for c in message.get("tool_calls") or []:
			fn = c.get("function") or {}
			call = {
				"id": c.get("id") or _new_id(),
				"name": fn.get("name") or "",
				"arguments": _loads(fn.get("arguments")),
			}
			if c.get("extra_content"):
				call["extra"] = c["extra_content"]
			calls.append(call)
		usage = data.get("usage") or {}
		return Reply(
			text=_text_of(message.get("content")),
			tool_calls=calls,
			input_tokens=int(usage.get("prompt_tokens") or 0),
			output_tokens=int(usage.get("completion_tokens") or 0),
		)


# Anthropic (Claude) ----------------------------------------------------------------------------


class Anthropic(Provider):
	max_tokens = 4096

	def complete(self, system: str, messages: list[dict], tools: list[dict]) -> Reply:
		if not self.api_key:
			raise ProviderError("Set the Anthropic API key in AI Assistant Settings.")
		body: dict = {
			"model": self.model,
			"max_tokens": self.max_tokens,
			"system": system,
			"messages": self.to_api(messages),
		}
		if tools:
			body["tools"] = [
				{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
				for t in tools
			]
		headers = {
			"Content-Type": "application/json",
			"x-api-key": self.api_key,
			"anthropic-version": ANTHROPIC_VERSION,
		}
		data = self._post(f"{self.base_url or ANTHROPIC_URL}/messages", headers, body)
		return self.from_api(data)

	@staticmethod
	def to_api(messages: list[dict]) -> list[dict]:
		out: list[dict] = []

		def add(role: str, blocks: list[dict]):
			# Claude needs user and assistant turns to alternate: merge neighbours of the same role
			if out and out[-1]["role"] == role:
				out[-1]["content"].extend(blocks)
			else:
				out.append({"role": role, "content": list(blocks)})

		for m in messages:
			if m["role"] == "user":
				add("user", [{"type": "text", "text": m.get("content") or "(empty)"}])
			elif m["role"] == "assistant":
				blocks = []
				if m.get("content"):
					blocks.append({"type": "text", "text": m["content"]})
				for c in m.get("tool_calls") or []:
					blocks.append(
						{
							"type": "tool_use",
							"id": c["id"],
							"name": c["name"],
							"input": c.get("arguments") or {},
						}
					)
				if blocks:
					add("assistant", blocks)
			elif m["role"] == "tool":
				content: str | list = m.get("content") or ""
				if m.get("media"):
					content = [{"type": "text", "text": content or "(file)"}]
					for f in m["media"]:
						kind = "image" if f["mime"].startswith("image/") else "document"
						content.append(
							{
								"type": kind,
								"source": {"type": "base64", "media_type": f["mime"], "data": f["data"]},
							}
						)
				add("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": content}])
		return out

	@staticmethod
	def from_api(data: dict) -> Reply:
		texts, calls = [], []
		for block in data.get("content") or []:
			if block.get("type") == "text":
				texts.append(block.get("text") or "")
			elif block.get("type") == "tool_use":
				calls.append(
					{
						"id": block.get("id") or _new_id(),
						"name": block.get("name"),
						"arguments": block.get("input") or {},
					}
				)
		usage = data.get("usage") or {}
		return Reply(
			text="\n".join(t for t in texts if t).strip(),
			tool_calls=calls,
			input_tokens=int(usage.get("input_tokens") or 0)
			+ int(usage.get("cache_read_input_tokens") or 0)
			+ int(usage.get("cache_creation_input_tokens") or 0),
			output_tokens=int(usage.get("output_tokens") or 0),
		)


# Helpers -----------------------------------------------------------------------------------------


def _effort_key(base_url: str, model: str) -> str:
	return f"techo_ai:no_effort:{base_url}:{model}"


def _effort_refused(base_url: str, model: str) -> bool:
	try:
		import frappe

		return bool(frappe.cache.get_value(_effort_key(base_url, model)))
	except Exception:
		return False


def _remember_effort_refused(base_url: str, model: str):
	try:
		import frappe

		frappe.cache.set_value(_effort_key(base_url, model), 1, expires_in_sec=7 * 24 * 3600)
	except Exception:
		pass


def _new_id() -> str:
	return f"call_{uuid.uuid4().hex[:12]}"


def _loads(value) -> dict:
	if isinstance(value, dict):
		return value
	if not value:
		return {}
	try:
		parsed = json.loads(value)
	except TypeError, ValueError:
		return {"_unparsed": value}
	return parsed if isinstance(parsed, dict) else {"_unparsed": parsed}


def _text_of(content) -> str:
	if isinstance(content, list):  # some providers send content parts
		return "".join(p.get("text", "") for p in content if isinstance(p, dict)).strip()
	return (content or "").strip()


PROVIDERS = {"OpenAI compatible": OpenAICompatible, "Anthropic": Anthropic}


def from_settings(settings, model: str | None = None) -> Provider:
	"""model overrides the settings' model (a scheduled job can use a cheaper one)."""
	cls = PROVIDERS.get(settings.provider) or OpenAICompatible
	model = (model or settings.model or "").strip()
	if not model:
		raise ProviderError("Set the model name in AI Assistant Settings.")
	# an empty setting (a site set up before this option existed) means the default, Low
	effort = {"": "low", "Low (fastest)": "low", "Medium": "medium", "High (slowest)": "high"}.get(
		settings.get("thinking") or ""
	)
	return cls(
		effort=effort if cls is OpenAICompatible else None,
		model=model,
		api_key=settings.get_password("api_key", raise_exception=False) if settings.api_key else None,
		base_url=settings.base_url,
		timeout=int(settings.timeout or 90),
	)
