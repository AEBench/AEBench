#!/usr/bin/env python3
"""Prints an agent trajectory (runner_output.log) as a compact table, an expanded view or a verbose view.

Reads the traces of Claude Code, Codex, DSH (DeepSeek) and ZCode (GLM).
"""

import argparse
import json
import os
import re
import shutil
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

PREFIX = re.compile(r"^\[(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\]\s+")
SHELL_WRAPPER = re.compile(r"^/bin/(?:ba)?sh -lc (['\"])(.*)\1$", re.DOTALL)
INPUT_KEYS = ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt")
FORMATS = ("claude_code", "codex", "dsh", "zcode", "raw")
CONTEXT_WIDTH = 80
# Rows of a step in each view: the compact table, and the lines of output --expanded keeps at each end.
COLUMNS = (("#", 4, ">"), ("START", 8, "<"), ("TYPE", 8, "<"), ("TOOL", 10, "<"), ("STATUS", 6, "<"), ("TIME", 7, "<"))
TEXT_LINES = 3
OUTPUT_LINES = 2
RULE_WIDTH = 79
CLAUDE_EVENTS = {"system", "assistant", "user", "result", "tool_progress", "rate_limit_event"}
DSH_EVENTS = {"session", "status", "thinking", "text", "tool_call", "tool_result", "final"}


# -- reading -----------------------------------------------------------------


def read_lines(path):
	"""Returns (line number, timestamp, JSON object or text) per line, with secrets redacted."""
	secrets = [v for k, v in os.environ.items() if len(v) >= 8 and any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET"))]
	lines = []
	for number, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
		for value in secrets:
			raw = raw.replace(value, "[REDACTED]")
		line, ts = raw.strip(), None
		if match := PREFIX.match(line):
			ts, line = match.group(1), line[match.end():]
		try:
			payload = json.loads(line)
		except ValueError:
			payload = None
		if isinstance(payload, dict):
			lines.append((number, ts, payload))
		elif line:
			lines.append((number, ts, line))
	return lines


def trace_format(lines):
	"""Tells the agent from the first JSON events: ZCode, Codex, DSH or Claude Code."""
	for _, _, payload in lines[:50]:
		if not isinstance(payload, dict):
			continue
		kind = str(payload.get("type", ""))
		if "eventId" in payload or kind.startswith(("model.", "tool.", "session.", "checkpoint.", "streamRecovery.")):
			return "zcode"
		if kind == "thread.started" or kind.startswith("item."):
			return "codex"
		if kind in DSH_EVENTS:
			return "dsh"
		if kind in CLAUDE_EVENTS:
			return "claude_code"
	return "raw"


def recorded_format(run_dir):
	"""The trace format the run recorded in result.jsonl, if any."""
	try:
		rows = (run_dir / "result.jsonl").read_text(encoding="utf-8").splitlines()
		value = json.loads(rows[-1]).get("trace_format") if rows else None
	except (OSError, ValueError, AttributeError):
		return None
	return value if value in FORMATS else None


def content_text(content):
	"""Tool results hold a string or a list of text (and image) blocks."""
	if isinstance(content, list):
		return "\n".join(b.get("text", f"[{b.get('type')}]") if isinstance(b, dict) else str(b) for b in content)
	return "" if content is None else str(content)


def epoch_ms(value):
	if not isinstance(value, (int, float)) or isinstance(value, bool):
		return None
	return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Trace:
	"""The steps of a run: calls with their results, text, thinking, errors, the end, and other events."""

	def __init__(self):
		self.steps, self.calls = [], {}

	def add(self, kind, ts, line, **fields):
		step = {"type": kind, "ts": ts, "end": None, "tool": None, "id": None, "input": {}, "text": "",
			"status": None, "exit": None, "output": None, "meta": {}, "progress": [], "lines": [line] if line else []}
		step.update(fields)
		self.steps.append(step)
		if kind == "call" and step["id"] is not None:
			self.calls[step["id"]] = step
		return step

	def event(self, ts, line, label, **fields):
		"""An event that is no step of its own; only --verbose prints it."""
		return self.add("event", ts, line, text=label, **fields)

	def attach(self, call_id, line):
		"""Adds a line to its call, or keeps it as an event when the call is unknown."""
		step = self.calls.get(call_id)
		if step is None:
			return self.event(None, line, str(line[1].get("type")))
		step["lines"].append(line)
		return step

	def finish(self, call_id, ts, line, output, failed, exit=None):
		step = self.calls.get(call_id)
		if step is None:  # a result whose call the trace does not hold
			step = self.add("call", ts, None, id=call_id, tool="?")
		step.update(end=ts, output=output, status="fail" if failed else "ok", exit=exit)
		step["lines"].append(line)
		return step


def log_step(trace, number, ts, text):
	trace.add("log", ts, (number, text), text=text)


def claude_meta(payload, message):
	usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
	meta = {"model": message.get("model"), "message": message.get("id"), "request": payload.get("request_id"),
		"session": payload.get("session_id")}
	if usage:
		meta["tokens"] = (f"in {usage.get('input_tokens', 0)}, cache-read {usage.get('cache_read_input_tokens', 0)}, "
			f"cache-write {usage.get('cache_creation_input_tokens', 0)}, out {usage.get('output_tokens', 0)}")
	return {k: v for k, v in meta.items() if v}


def read_claude(lines, trace):
	for number, prefix_ts, p in lines:
		if not isinstance(p, dict):
			log_step(trace, number, prefix_ts, p)
			continue
		ts, kind, line = p.get("timestamp") or prefix_ts, p.get("type"), (number, p)
		message = p.get("message") if isinstance(p.get("message"), dict) else {}
		blocks = message.get("content") if kind in ("assistant", "user") else None
		if isinstance(blocks, list) and blocks:
			meta = claude_meta(p, message) if kind == "assistant" else {}
			for b in blocks:
				block = b.get("type") if isinstance(b, dict) else None
				if block == "text" and kind == "assistant":
					trace.add("text", ts, line, text=b.get("text") or "", meta=meta)
				elif block == "thinking":
					trace.add("thinking", ts, line, text=b.get("thinking") or "", meta=meta)
				elif block == "tool_use":
					trace.add("call", ts, line, id=b.get("id"), tool=str(b.get("name")), input=b.get("input") or {}, meta=meta)
				elif block == "tool_result":
					trace.finish(b.get("tool_use_id"), ts, line, content_text(b.get("content")), bool(b.get("is_error")))
				else:
					trace.event(ts, line, f"{kind}/{block}")
		elif kind == "tool_progress" and p.get("parent_tool_use_id") in trace.calls:
			step = trace.attach(p["parent_tool_use_id"], line)
			beat = str(p.get("tool_use_id", "")).rpartition("-heartbeat-")
			label = f"heartbeat-{beat[2]}" if beat[1] else "progress"
			step["progress"].append((ts, label, f"{p.get('elapsed_time_seconds')}s"))
		elif kind == "result":
			parts = [str(p.get("subtype") or p.get("stop_reason") or "finished")]
			if isinstance(p.get("num_turns"), int):
				parts.append(f"{p['num_turns']} turns")
			if isinstance(p.get("total_cost_usd"), (int, float)):
				parts.append(f"${p['total_cost_usd']:.2f}")
			trace.add("done", ts, line, text=", ".join(parts), status="fail" if p.get("is_error") else "ok")
		else:
			trace.event(ts, line, "/".join(str(x) for x in (kind, p.get("subtype")) if x))


def read_codex(lines, trace):
	for number, ts, p in lines:
		if not isinstance(p, dict):
			log_step(trace, number, ts, p)
			continue
		kind, line = str(p.get("type")), (number, p)
		item = p.get("item") if isinstance(p.get("item"), dict) else {}
		item_type, item_id = item.get("type"), item.get("id")
		if kind == "turn.completed":
			usage = p.get("usage") if isinstance(p.get("usage"), dict) else {}
			text = ", ".join(f"{k} {v}" for k, v in usage.items())
			trace.add("done", ts, line, text=f"turn completed{', ' + text if text else ''}", status="ok")
		elif kind in ("error", "turn.failed"):
			error = p.get("error") if isinstance(p.get("error"), dict) else {}
			trace.add("error", ts, line, text=str(p.get("message") or error.get("message") or kind), status="fail")
		elif not kind.startswith("item."):
			trace.event(ts, line, kind)
		elif item_type == "reasoning":
			if kind == "item.completed":
				trace.add("thinking", ts, line, text=str(item.get("text") or ""))
		elif item_type == "agent_message":
			if kind == "item.completed":
				trace.add("text", ts, line, text=str(item.get("text") or ""))
		elif item_type == "command_execution":
			match = SHELL_WRAPPER.match(str(item.get("command")))
			command = match.group(2) if match else str(item.get("command"))
			if item_id not in trace.calls:
				trace.add("call", ts, line, id=item_id, tool="shell", input={"command": command})
			if kind == "item.completed":
				code = item.get("exit_code")
				trace.finish(item_id, ts, line, str(item.get("aggregated_output") or ""), code not in (0, None), exit=code)
			elif kind != "item.started":
				trace.attach(item_id, line)
		else:
			# file_change, web_search, todo_list and other items, each shown as one call.
			tool = "edit" if item_type == "file_change" else str(item_type)
			details = {k: v for k, v in item.items() if k not in ("id", "type", "status")}
			if item_id not in trace.calls:
				trace.add("call", ts, line, id=item_id, tool=tool, input=details)
			if kind == "item.completed":
				changes = item.get("changes") if isinstance(item.get("changes"), list) else []
				output = "\n".join(f"{c.get('kind')} {c.get('path')}" for c in changes if isinstance(c, dict))
				trace.finish(item_id, ts, line, output, item.get("status") == "failed")
			elif kind != "item.started":
				trace.attach(item_id, line)


def read_dsh(lines, trace):
	for number, ts, p in lines:
		if not isinstance(p, dict):
			log_step(trace, number, ts, p)
			continue
		kind, line = str(p.get("type")), (number, p)
		text = str(p.get("text") or "")
		if kind in ("thinking", "text") and text.strip():
			trace.add(kind, ts, line, text=text)
		elif kind == "tool_call":
			arguments = p.get("input") if isinstance(p.get("input"), dict) else {"arguments": p.get("input")}
			trace.add("call", ts, line, id=p.get("callId"), tool=str(p.get("tool")), input=arguments)
		elif kind == "tool_result":
			output, error = str(p.get("result") or ""), p.get("error")
			if isinstance(error, dict):
				detail = " ".join(str(error[k]) for k in ("name", "code") if error.get(k))
				detail += f": {error['reason']}" if error.get("reason") else ""
				output = f"{output}\n{detail}" if output else detail
			# "completed" only means the tool returned; a shell command in it may still have failed.
			trace.finish(p.get("callId"), ts, line, output, p.get("status") != "completed" or isinstance(error, dict))
		elif kind == "final":
			trace.add("done", ts, line, text=text or "final", status="ok")
		elif kind == "error":
			trace.add("error", ts, line, text=str(p.get("message") or p.get("code") or "error"), status="fail")
		else:
			label = "/".join(str(x) for x in (kind, p.get("phase")) if x)
			trace.event(ts, line, label)


def read_zcode(lines, trace):
	# ZCode streams each reply in small deltas; each run of one kind becomes one text or thinking step.
	streams = {}
	for number, prefix_ts, p in lines:
		if not isinstance(p, dict):
			log_step(trace, number, prefix_ts, p)
			continue
		kind, line = str(p.get("type")), (number, p)
		body = p.get("payload") if isinstance(p.get("payload"), dict) else {}
		part = str(body.get("kind") or "")
		ts = epoch_ms(p.get("timestamp")) or prefix_ts
		reply = str(body.get("assistantMessageId") or "")
		if kind == "model.streaming" and part in ("reasoning_delta", "text_delta"):
			step = streams.get(reply)
			step_type = "thinking" if part == "reasoning_delta" else "text"
			if step is None or step["type"] != step_type:
				step = streams[reply] = trace.add(step_type, ts, None, meta={"deltas": 0, "lines": f"{number}-{number}"})
			step["text"] += str(body.get("delta") or "")
			step["meta"]["deltas"] += 1
			step["meta"]["lines"] = f"{step['meta']['lines'].split('-')[0]}-{number}"
			continue
		streams.pop(reply, None) if kind == "model.streaming" else streams.clear()
		call_id = body.get("toolCallId")
		if kind == "model.streaming" and part == "tool_call":
			arguments = body.get("input") if isinstance(body.get("input"), dict) else {"arguments": body.get("input")}
			trace.add("call", ts, line, id=call_id, tool=str(body.get("toolName")), input=arguments)
		elif kind == "model.streaming" and part.startswith("tool_input") and call_id in trace.calls:
			trace.attach(call_id, line)
		elif kind == "tool.updated" and part in ("result", "error") and call_id in trace.calls:
			result = body.get("result") if isinstance(body.get("result"), dict) else {}
			output = result.get("content", "")
			output = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
			error = body.get("error")
			if isinstance(error, dict):
				detail = ": ".join(str(error[k]) for k in ("code", "message") if error.get(k))
				output = f"{output}\n{detail}" if output else detail
			trace.finish(call_id, ts, line, output, part == "error" or result.get("success") is False)
		elif kind == "tool.updated" and call_id in trace.calls:
			step = trace.attach(call_id, line)
			if part == "progress":
				step["progress"].append((ts, "progress", f"{(body.get('elapsedMs') or 0) / 1000:.0f}s, {body.get('outputBytes', 0)} bytes"))
		elif kind == "turn.failed":
			error = body.get("error") if isinstance(body.get("error"), dict) else {}
			trace.add("error", ts, line, text=str(error.get("message") or error.get("code") or "turn failed"), status="fail")
		elif kind == "result":
			trace.add("done", ts, line, text=str(p.get("response") or "result"), status="ok")
		else:
			trace.event(ts, line, "/".join(x for x in (kind, part) if x))


def read_raw(lines, trace):
	for number, ts, p in lines:
		if isinstance(p, dict):
			trace.add("json", ts, (number, p), text=json.dumps(p, ensure_ascii=False))
		else:
			log_step(trace, number, ts, p)


READERS = {"claude_code": read_claude, "codex": read_codex, "dsh": read_dsh, "zcode": read_zcode, "raw": read_raw}


def steps(lines, fmt):
	trace = Trace()
	READERS[fmt](lines, trace)
	number = 0
	for step in trace.steps:
		if step["type"] != "event":
			number += 1
			step["n"] = number
	return trace.steps


# -- formatting --------------------------------------------------------------


def parse_time(ts):
	try:
		return datetime.fromisoformat(ts.replace("Z", "+00:00"))
	except (AttributeError, ValueError):
		return None


def clock(ts):
	return ts[11:19] if ts else "-"


def duration(step):
	start, end = parse_time(step["ts"]), parse_time(step["end"])
	if start is None or end is None:
		return "-"
	seconds = max((end - start).total_seconds(), 0.0)
	# Log prefixes carry whole seconds; only agents that log milliseconds get tenths.
	if seconds < 10 and "." in step["ts"] + step["end"]:
		return f"{seconds:.1f}s"
	if seconds < 60:
		return f"{seconds:.0f}s"
	minutes, seconds = divmod(int(round(seconds)), 60)
	if minutes < 60:
		return f"{minutes}m{seconds:02d}s"
	hours, minutes = divmod(minutes, 60)
	return f"{hours}h{minutes:02d}m"


def cut(text, width):
	return text if len(text) <= width else text[: max(width - 3, 0)] + "..."


def flat(text):
	return " ".join(str(text).split())


def primary_input(step):
	"""The input that says most about a call: its command, path or query."""
	if step["tool"] == "edit" and isinstance(step["input"].get("changes"), list):
		return ", ".join(str(c.get("path")) for c in step["input"]["changes"] if isinstance(c, dict))
	return next((str(step["input"][k]) for k in INPUT_KEYS if step["input"].get(k)), None)


def context(step):
	if step["type"] == "call":
		value = primary_input(step)
		return value if value is not None else json.dumps(step["input"], ensure_ascii=False)
	return step["text"]


def status(step):
	if step["type"] == "call":
		return step["status"] or "?"
	return step["status"] or "-"


def compact(trace_steps, width):
	header = "  ".join(f"{name:{align}{size}}" for name, size, align in COLUMNS) + "  CONTEXT"
	yield header
	for step in trace_steps:
		if step["type"] == "event":
			continue
		cells = (step["n"], clock(step["ts"]), step["type"], cut(step["tool"] or "-", 10), status(step),
			duration(step) if step["type"] == "call" else "-")
		row = "  ".join(f"{str(v):{align}{size}}" for v, (_, size, align) in zip(cells, COLUMNS, strict=True))
		yield f"{row}  {cut(flat(context(step)), width)}"


def block(text, depth, width, limit=None):
	"""Indents text by depth tabs, wrapped to the terminal width, keeping only limit source lines."""
	rows = str(text).rstrip("\n").split("\n")
	room = max(width - 8 * depth, 20)
	wrapped = [part for row in rows for part in (textwrap.wrap(row, room, break_on_hyphens=False) or [""])]
	if limit is not None and len(wrapped) > limit:
		wrapped = wrapped[:limit]
		wrapped[-1] = cut(wrapped[-1], room - 3) if wrapped[-1].endswith("...") else wrapped[-1].rstrip() + " ..."
	return ["\t" * depth + part for part in wrapped]


def head_tail(text, depth, keep):
	"""The first and last keep lines of the output, with the count of the lines between."""
	rows = str(text).rstrip("\n").split("\n")
	if len(rows) > 2 * keep + 1:
		rows = rows[:keep] + [f"... {len(rows) - 2 * keep} more lines ..."] + rows[-keep:]
	return [("\t" * depth + ("-> " if i == 0 else "   ") + row).rstrip() for i, row in enumerate(rows)]


def headline(step, verbose=False):
	when = clock(step["ts"])
	if verbose and step["end"]:
		when = f"{when} -> {clock(step['end'])}"
	parts = [f"#{step['n']}", when, step["type"]]
	if step["type"] == "call":
		state = status(step)
		if verbose and step["status"]:
			state += f" (exit {step['exit']})" if step["exit"] is not None else f" (is_error={str(step['status'] == 'fail').lower()})"
		elif step["exit"] not in (None, 0):
			state += f" (exit {step['exit']})"
		parts += [step["tool"] or "?", state, duration(step)]
	elif step["status"]:
		parts.append(step["status"])
	return "  ".join(parts)


def expanded(trace_steps, width):
	first = True
	for step in trace_steps:
		if step["type"] == "event":
			continue
		if not first:
			yield ""
		first = False
		yield headline(step)
		if step["type"] == "call":
			main = primary_input(step)
			if main is not None:
				yield from block(main, 1, width)
			for key, value in step["input"].items():
				if key in INPUT_KEYS and str(value) == main or (step["tool"] == "edit" and key == "changes"):
					continue
				yield from block(f"{key}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}", 1, width, TEXT_LINES)
			if step["output"]:
				yield from head_tail(step["output"], 1, OUTPUT_LINES)
		else:
			yield from block(step["text"], 1, width, TEXT_LINES)


def fields(value, depth, width, shown, path=""):
	"""Every field of a JSON value, one per row; a value printed earlier in the step is marked instead of repeated."""
	if isinstance(value, dict):
		for key, item in value.items():
			yield from fields(item, depth, width, shown, f"{path}.{key}" if path else str(key))
	elif isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
		for i, item in enumerate(value):
			yield from fields(item, depth, width, shown, f"{path}[{i}]")
	elif isinstance(value, str) and len(value) > 40 and value in shown:
		yield "\t" * depth + f"{path}: (shown above)"
	elif isinstance(value, str) and "\n" in value:
		yield "\t" * depth + f"{path}:"
		yield from block(value, depth + 1, width)
	else:
		text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
		yield from block(f"{path}: {text}", depth, width)


def verbose(trace_steps, width):
	printed = set()
	rule = "=" * min(width, RULE_WIDTH)
	for step in trace_steps:
		new_lines = [(n, p) for n, p in step["lines"] if n not in printed]
		printed.update(n for n, _ in new_lines)
		if step["type"] == "event":
			for number, payload in new_lines:
				yield f"--- line {number}  {clock(step['ts'])}  {step['text']}"
				yield from fields(payload, 1, width, set())
			continue
		yield rule
		yield headline(step, verbose=True)
		shown = {step["text"], step["output"] or ""}
		for key, value in step["meta"].items():
			yield f"\t{key}: {value}"
			shown.add(str(value))
		if step["id"]:
			yield f"\tid: {step['id']}"
			shown.add(str(step["id"]))
		if step["type"] == "call":
			yield "\tinput"
			for key, value in step["input"].items():
				text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
				yield f"\t\t{key}"
				yield from block(text, 3, width)
				shown.add(text)
			if step["progress"]:
				yield f"\tprogress ({len(step['progress'])})"
				for ts, label, detail in step["progress"]:
					yield f"\t\t{clock(ts)}  {label}  {detail}"
			if step["output"] is not None:
				rows = step["output"].rstrip("\n").split("\n")
				yield f"\toutput ({len(rows)} lines, {len(step['output'])} chars)"
				yield from block(step["output"], 2, width)
		else:
			yield from block(step["text"], 1, width)
		for number, payload in new_lines:
			yield f"\tline {number}"
			if isinstance(payload, dict):
				yield from fields(payload, 2, width, shown)
			else:
				yield from block(payload, 2, width)
	yield rule


VIEWS = {"compact": compact, "expanded": expanded, "verbose": verbose}


def main(argv=None):
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("path", help="a trace file such as runner_output.log, or the run directory that holds it")
	group = parser.add_mutually_exclusive_group()
	for mode in VIEWS:
		group.add_argument(f"--{mode}", action="store_const", dest="mode", const=mode)
	parser.add_argument("--format", choices=FORMATS, help="the trace format; detected from the run or the trace by default")
	parser.add_argument("--width", type=int, default=CONTEXT_WIDTH, help=f"characters of context in --compact (default {CONTEXT_WIDTH})")
	args = parser.parse_args(argv)
	path = Path(args.path).expanduser()
	fmt = args.format
	if path.is_dir():
		fmt = fmt or recorded_format(path)
		path = path / "runner_output.log"
	if not path.is_file():
		sys.exit(f"trajectory_view: no trace file at {path}")
	lines = read_lines(path)
	trace_steps = steps(lines, fmt or trace_format(lines))
	width = args.width if args.mode in (None, "compact") else shutil.get_terminal_size((120, 24)).columns
	try:
		for row in VIEWS[args.mode or "compact"](trace_steps, width):
			print(row)
	except BrokenPipeError:
		sys.stderr.close()


if __name__ == "__main__":
	main()
