#!/usr/bin/env python3
"""Prints the file events the eBPF recorder linked to commands (monitor file_events.jsonl) as a compact table, an expanded view or a verbose view."""

import argparse
import json
import math
import os
import shutil
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

LOG = "file_events.jsonl"
# The recorder writes inotify-era names: close_write is an open for writing, access an open for reading.
TYPES = {"close_write": "write", "moved_to": "write", "open_exec": "exec"}
READ = "read"
PATH_WIDTH = 80
MIN_WIDTH = 4
COLUMNS = (("#", 5, ">"), ("TIME", 12, "<"), ("TYPE", 5, "<"), ("PID", 7, "<"), ("COMMAND", 8, "<"))
GROUP_ORDER = ("write", "exec", "read")
READ_ROWS = 10
RULE_WIDTH = 79
EVENT_KEYS = ("t", "event_type", "path", "command_id", "pid", "host_pid")
MAX_DEPTH = 50


# -- values read from the log ------------------------------------------------


def finite(value):
	"""A finite number, from a number or a numeric string, or None."""
	if isinstance(value, bool):
		return None
	if isinstance(value, str):
		try:
			value = float(value)
		except ValueError:
			return None
	return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def ident(value):
	"""An id as a hashable string, whatever JSON type the log gave it."""
	if value is None or isinstance(value, bool):
		return None
	if isinstance(value, (str, int)):
		return str(value)
	try:
		return json.dumps(value, sort_keys=True)
	except (TypeError, ValueError, RecursionError):
		return f"<{type(value).__name__}>"


def text_of(value):
	if value is None:
		return ""
	if isinstance(value, str):
		return value
	try:
		return json.dumps(value, ensure_ascii=False)
	except (TypeError, ValueError, RecursionError):
		return type(value).__name__


def kind(event_type):
	"""write, exec or read, the way the trajectory checker counts them; an unknown type keeps its name."""
	name = text_of(event_type)
	if name in TYPES:
		return TYPES[name]
	return READ if name in ("access", "close_nowrite", "open", "open_read", "") else name


def is_header(record):
	return record.get("record_type") == "header" or "recorder" in record


# -- reading -----------------------------------------------------------------


def load(path):
	"""(header records, events, lines that are no event), each with its line number."""
	headers, events, other = [], [], []
	for number, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
		if not raw.strip():
			continue
		try:
			record = json.loads(raw)
		except (ValueError, RecursionError):
			other.append((number, raw))
			continue
		if not isinstance(record, dict):
			other.append((number, raw))
		elif is_header(record):
			headers.append((number, record))
		else:
			events.append({"line": number, "r": record, "t": finite(record.get("t")), "type": kind(record.get("event_type")),
				"path": text_of(record.get("path")), "command": ident(record.get("command_id")), "pid": ident(record.get("pid"))})
	# Events with no time (the recorder had no clock) go last, in file order.
	events.sort(key=lambda e: (e["t"] is None, e["t"] or 0, e["line"]))
	for i, e in enumerate(events, 1):
		e["n"] = i
	return headers, events, other


def groups(events):
	"""Events per command, in the order each first appears; events of no command are grouped per pid."""
	out = {}
	for e in events:
		key = ("command", e["command"]) if e["command"] else ("pid", e["pid"] or "?")
		out.setdefault(key, []).append(e)
	return out


# -- formatting --------------------------------------------------------------


def clock(t, ms=True):
	if t is None:
		return "-"
	try:
		when = datetime.fromtimestamp(t, timezone.utc)
	except (OverflowError, OSError, ValueError):
		return "-"
	return when.strftime("%H:%M:%S.%f")[:12] if ms else when.strftime("%H:%M:%S")


def short(command):
	return command[:8] if command else "-"


def cut(text, width):
	return text if len(text) <= width else text[: max(width - 3, 0)] + "..."


def flat(text):
	"""One line: control characters, such as a tab or newline in a path, shown escaped."""
	return "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(text))


def block(text, depth, width):
	rows = str(text).rstrip("\n").split("\n")
	room = max(width - 8 * depth, 20)
	return ["\t" * depth + part for row in rows for part in (textwrap.wrap(row, room, break_on_hyphens=False) or [""])]


def summary(headers, events, other):
	"""The closing line: how many events the file holds and what the recorder says it saw and lost."""
	parts = [f"{len(events)} events"]
	for _, h in headers:
		recorded, lost = finite(h.get("events")), finite(h.get("lost"))
		if recorded is not None:
			parts.append(f"{int(recorded)} recorded by {text_of(h.get('recorder')) or 'the recorder'}")
		if lost:
			parts.append(f"{int(lost)} lost, so the trace is incomplete")
	if other:
		parts.append(f"{len(other)} lines that are no event")
	return "; ".join(parts)


def compact(headers, events, other, width):
	yield "  ".join(f"{name:{align}{size}}" for name, size, align in COLUMNS) + "  PATH"
	for e in events:
		cells = (e["n"], clock(e["t"]), e["type"], e["pid"] or "-", short(e["command"]))
		row = "  ".join(f"{str(v):{align}{size}}" for v, (_, size, align) in zip(cells, COLUMNS, strict=True))
		yield f"{row}  {cut(flat(e['path']), width)}"
	yield summary(headers, events, other)


def plural(count, word):
	return f"{count} {word}" + ("" if count == 1 else "s")


def headline(key, group):
	what, value = key
	times = [e["t"] for e in group if e["t"] is not None]
	span = f"{clock(min(times), False)} -> {clock(max(times), False)}" if times else "-"
	counts = {k: sum(e["type"] == k for e in group) for k in GROUP_ORDER}
	extra = sorted({e["type"] for e in group} - set(GROUP_ORDER))
	tally = "  ".join(plural(counts[k], k) for k in GROUP_ORDER) + "".join(f"  {plural(sum(e['type'] == k for e in group), k)}" for k in extra)
	pids = sorted({e["pid"] or "?" for e in group}, key=lambda p: (len(p), p))
	label = f"command {value}" if what == "command" else f"no command, pid {value}"
	return f"{label}  {span}  {tally}  pids {', '.join(pids)}"


def expanded(headers, events, other, width):
	for i, (key, group) in enumerate(groups(events).items()):
		if i:
			yield ""
		yield headline(key, group)
		kinds = list(GROUP_ORDER) + sorted({e["type"] for e in group} - set(GROUP_ORDER))
		for k in kinds:
			rows = [e for e in group if e["type"] == k]
			if not rows:
				continue
			yield f"\t{k}s ({len(rows)})"
			# Reads are mostly libraries and sources; the first ones say enough here.
			shown = rows[:READ_ROWS] if k == READ else rows
			for e in shown:
				yield cut(f"\t\t#{e['n']}  {clock(e['t'])}  pid {e['pid'] or '-'}  {flat(e['path'])}", 8 * 2 + width + 40)
			if len(rows) > len(shown):
				yield f"\t\t... {len(rows) - len(shown)} more reads"
	if events:
		yield ""
	yield summary(headers, events, other)


def pairs(value):
	"""Every leaf field of a JSON value as (dotted path, value), without recursion."""
	stack = [("", value, 0)]
	while stack:
		path, item, depth = stack.pop()
		if depth > MAX_DEPTH and isinstance(item, (dict, list)):
			yield path, f"(nested deeper than {MAX_DEPTH} levels)"
		elif isinstance(item, dict):
			stack.extend(reversed([(f"{path}.{k}" if path else str(k), v, depth + 1) for k, v in item.items()]))
		elif isinstance(item, list) and any(isinstance(v, (dict, list)) for v in item):
			stack.extend(reversed([(f"{path}[{i}]", v, depth + 1) for i, v in enumerate(item)]))
		else:
			yield path, item


def leaf(value):
	return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def verbose(headers, events, other, width):
	rule = "=" * min(width, RULE_WIDTH)
	for number, h in headers:
		yield f"--- line {number}  header"
		for path, value in pairs(h):
			yield from block(f"{path}: {leaf(value)}", 1, width)
	for key, group in groups(events).items():
		yield rule
		yield headline(key, group)
		if key[0] == "command":
			yield f"\tcommand_id: {key[1]}"
		for e in group:
			r = e["r"]
			yield f"\t#{e['n']}  line {e['line']}"
			yield f"\t\tt: {leaf(r.get('t'))}  ({clock(e['t'])})"
			yield f"\t\tevent_type: {leaf(r.get('event_type'))}  ({e['type']})"
			yield from block(f"path: {flat(e['path'])}", 2, width)
			if key[0] == "pid":
				yield f"\t\tcommand_id: {leaf(r.get('command_id'))}"
			for name in ("pid", "host_pid"):
				yield f"\t\t{name}: {leaf(r.get(name))}"
			for path, value in pairs({k: v for k, v in r.items() if k not in EVENT_KEYS}):
				yield from block(f"{path}: {leaf(value)}", 2, width)
	for number, raw in other:
		yield f"--- line {number}  not an event"
		yield from block(raw, 1, width)
	if events:
		yield rule
	yield summary(headers, events, other)


VIEWS = {"compact": compact, "expanded": expanded, "verbose": verbose}


def find_log(path):
	"""file_events.jsonl itself, or the one in a monitor folder or next to a run folder."""
	if path.is_file():
		return path
	for candidate in (path / LOG, path / "monitor" / LOG, path.parent / "monitor" / LOG):
		if candidate.is_file():
			return candidate
	return None


def width_arg(text):
	value = int(text)
	if value < MIN_WIDTH:
		raise argparse.ArgumentTypeError(f"must be at least {MIN_WIDTH}")
	return value


def emit(rows):
	"""Prints the rows; a reader that stops early (| head) ends the output quietly."""
	try:
		for row in rows:
			sys.stdout.write(row + "\n")
		sys.stdout.flush()
	except BrokenPipeError:
		os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
		sys.exit(0)


def main(argv=None):
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("path", help=f"a monitor {LOG} file, its monitor folder, or the run folder next to it")
	group = parser.add_mutually_exclusive_group()
	for mode in VIEWS:
		group.add_argument(f"--{mode}", action="store_const", dest="mode", const=mode)
	parser.add_argument("--width", type=width_arg, default=PATH_WIDTH, help=f"characters of path in --compact (default {PATH_WIDTH})")
	args = parser.parse_args(argv)
	path = Path(args.path).expanduser()
	log = find_log(path)
	if log is None:
		sys.exit(f"ebpf_events_view: no {LOG} at {path}")
	mode = args.mode or "compact"
	width = args.width if mode == "compact" else max(shutil.get_terminal_size((120, 24)).columns, 40)
	emit(VIEWS[mode](*load(log), width))


if __name__ == "__main__":
	main()
