"""The tools the assistant can use.

A tool is a plain Python function marked with @ai_tool and listed under the "techo_ai_tools" hook
(in this app's hooks.py, or any other app's). The model reads the function's docstring and type
hints to decide when and how to call it, so write them for a reader who knows nothing else:

	@ai_tool(requires_confirmation=True)
	def close_issue(issue: str, resolution: str) -> dict:
		'''Close a support Issue.

		Args:
			issue: The Issue ID, for example ISS-2026-00012.
			resolution: One or two sentences on how it was solved.
		'''

Tools run as the person chatting, with their permissions. Tools that change data set
requires_confirmation=True, so the person approves each change before it happens.
"""

from __future__ import annotations

import inspect
import json
import re
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass

import frappe

MARKER = "_techo_ai_tool"
HOOK = "techo_ai_tools"
MAX_RESULT_CHARS = 12000


@dataclass
class Tool:
	name: str
	func: Callable
	description: str
	parameters: dict
	requires_confirmation: bool = False
	describe: Callable | None = None
	always_confirm: bool = False

	@property
	def changes_data(self) -> bool:
		return self.requires_confirmation or self.always_confirm

	def schema(self) -> dict:
		"""Provider-neutral tool definition: name, description, JSON-schema parameters."""
		return {"name": self.name, "description": self.description, "parameters": self.parameters}

	def summary(self, args: dict) -> str:
		"""One line for the approval card."""
		if self.describe:
			try:
				return str(self.describe(**args))
			except Exception:
				pass
		return self.name.replace("_", " ").capitalize()


def ai_tool(
	*,
	requires_confirmation: bool = False,
	always_confirm: bool = False,
	available: Callable[[], bool] | None = None,
	describe: Callable[..., str] | None = None,
):
	"""Mark a function as an assistant tool.

	requires_confirmation: the person approves each call first (use for anything that changes data).
		Scheduled jobs set to "make changes without asking" skip this approval.
	always_confirm: approval is needed every time, even in those jobs (sending email to people).
	available: returns False to hide the tool, for example when the app it needs is not installed.
	describe: builds the one-line summary shown on the approval card from the call's arguments.
	"""

	def wrap(func):
		setattr(
			func,
			MARKER,
			{
				"requires_confirmation": requires_confirmation,
				"always_confirm": always_confirm,
				"available": available,
				"describe": describe,
			},
		)
		return func

	return wrap


def get_tools() -> dict[str, Tool]:
	"""Every tool listed in the hooks that is available on this site, by name."""
	tools: dict[str, Tool] = {}
	for path in frappe.get_hooks(HOOK) or []:
		try:
			func = frappe.get_attr(path)
		except Exception:
			frappe.log_error(title="Techo AI: tool not found", message=path)
			continue
		tool = tool_from_function(func)
		if tool:
			tools[tool.name] = tool
	return tools


def tool_from_function(func: Callable) -> Tool | None:
	meta = getattr(func, MARKER, None)
	if meta is None:
		return None
	if meta["available"] and not meta["available"]():
		return None
	description, arg_help = parse_docstring(func.__doc__ or "")
	return Tool(
		name=func.__name__,
		func=func,
		description=description or func.__name__.replace("_", " "),
		parameters=parameters_schema(func, arg_help),
		requires_confirmation=meta["requires_confirmation"],
		describe=meta["describe"],
		always_confirm=meta.get("always_confirm", False),
	)


# Docstrings and type hints --------------------------------------------------------------------


def parse_docstring(doc: str) -> tuple[str, dict[str, str]]:
	"""Split a Google-style docstring into the description and the help for each argument."""
	doc = inspect.cleandoc(doc)
	parts = re.split(r"^\s*Args:\s*$", doc, maxsplit=1, flags=re.M)
	description = parts[0].strip()
	arg_help: dict[str, str] = {}
	if len(parts) > 1:
		block = re.split(r"^\s*(?:Returns|Raises|Examples?|Notes?):\s*$", parts[1], maxsplit=1, flags=re.M)[0]
		lines = block.splitlines()
		base = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip()), default=0)
		current = None
		for line in lines:
			if not line.strip():
				continue
			indent = len(line) - len(line.lstrip())
			m = re.match(r"^\s*(\w+)(?:\s*\([^)]*\))?:\s*(.*)$", line)
			if indent == base and m:
				current = m.group(1)
				arg_help[current] = m.group(2).strip()
			elif current:
				arg_help[current] = f"{arg_help[current]} {line.strip()}".strip()
	return description, arg_help


def parameters_schema(func: Callable, arg_help: dict[str, str] | None = None) -> dict:
	arg_help = arg_help or {}
	sig = inspect.signature(func)
	try:
		hints = typing.get_type_hints(func)
	except Exception:
		hints = {}
	properties: dict[str, dict] = {}
	required: list[str] = []
	for name, param in sig.parameters.items():
		if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD) or name.startswith("_"):
			continue
		hint = hints.get(name, str)
		prop, optional = type_schema(hint)
		if name in arg_help:
			prop["description"] = arg_help[name]
		properties[name] = prop
		if param.default is inspect.Parameter.empty and not optional:
			required.append(name)
	schema: dict = {"type": "object", "properties": properties}
	if required:
		schema["required"] = required
	return schema


_SIMPLE = {str: "string", int: "integer", float: "number", bool: "boolean"}


def type_schema(hint) -> tuple[dict, bool]:
	"""JSON schema for one type hint, and whether None is allowed.

	Nested objects are avoided on purpose: some providers (Gemini) reject an object parameter with no
	fixed properties, so tools take free-form records as a JSON string instead (see parse_json_arg).
	"""
	optional = False
	origin = typing.get_origin(hint)
	if origin in (typing.Union, types.UnionType):
		args = [a for a in typing.get_args(hint) if a is not type(None)]
		optional = len(args) < len(typing.get_args(hint))
		hint = args[0] if args else str
		origin = typing.get_origin(hint)
	if origin is typing.Literal:
		values = list(typing.get_args(hint))
		return {"type": _SIMPLE.get(type(values[0]), "string"), "enum": values}, optional
	if hint in _SIMPLE:
		return {"type": _SIMPLE[hint]}, optional
	if origin in (list, tuple) or hint in (list, tuple):
		item_args = typing.get_args(hint)
		item = type_schema(item_args[0])[0] if item_args else {"type": "string"}
		return {"type": "array", "items": item}, optional
	return {"type": "string"}, optional


# Running a tool --------------------------------------------------------------------------------


def parse_json_arg(value, what: str = "value") -> dict:
	"""Accept a JSON object given as text (what the tool schema asks for) or already parsed."""
	if value in (None, ""):
		return {}
	if isinstance(value, dict):
		return value
	try:
		parsed = json.loads(value)
	except (TypeError, ValueError) as e:
		raise ValueError(f'{what} must be a JSON object, for example {{"field": "value"}}') from e
	if not isinstance(parsed, dict):
		raise ValueError(f'{what} must be a JSON object, for example {{"field": "value"}}')
	return parsed


@dataclass
class FileForModel:
	"""A file a tool hands to the model to look at (an image, or a PDF with no text layer)."""

	file_url: str
	mime: str
	name: str


@dataclass
class ToolResult:
	text: str
	files: list[FileForModel]


def show_files(text: str, files: list[FileForModel]) -> dict:
	"""What a tool returns when the model should see files, not only text."""
	return {"_text": text, "_files": files}


def run_tool(tool: Tool, args: dict) -> ToolResult:
	"""Call the tool with the model's arguments; its result becomes text (and files) for the model."""
	allowed = set(inspect.signature(tool.func).parameters)
	kwargs = {k: v for k, v in (args or {}).items() if k in allowed}
	result = tool.func(**kwargs)
	if isinstance(result, dict) and "_files" in result:
		return ToolResult(text=to_text(result.get("_text") or ""), files=list(result["_files"]))
	return ToolResult(text=to_text(result), files=[])


def to_text(result) -> str:
	text = result if isinstance(result, str) else json.dumps(result, default=str, ensure_ascii=False)
	if len(text) > MAX_RESULT_CHARS:
		text = text[:MAX_RESULT_CHARS] + " ... (cut short; ask for fewer rows or fields)"
	return text
