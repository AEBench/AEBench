"""Prints a log file, as is or formatted, and optionally the lines added to it later."""

from __future__ import annotations

import sys
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from trace_viewer.exporter import RUNNER_LOG
from trace_viewer.follow import follow_trace

Write = Callable[[str], None]


def show_log(path: Path, *, fmt: str = "raw", follow: bool = False, lines: int = 1000) -> int:
	"""Prints a file's last lines, or lists a directory's files; returns the exit status."""
	path = path.expanduser()
	needed = path if fmt == "raw" else _run_dir(path) / RUNNER_LOG
	if not (needed.is_file() or (fmt == "raw" and path.is_dir())):
		print(f"no such file: {needed}", file=sys.stderr)
		return 1
	_render(path, fmt, follow=follow, lines=lines, write=lambda line: print(line, flush=True))
	return 0


def _render(path: Path, fmt: str, *, follow: bool, lines: int, write: Write) -> None:
	if path.is_dir() and fmt == "raw":
		for entry in sorted(path.iterdir()):
			size = entry.stat().st_size if entry.is_file() else 0
			write(f"{_size(size):>8}  {entry.name}{'/' if entry.is_dir() else ''}")
		return
	if fmt == "agent":

		def show(timestamp: str | None, label: str, summary: object) -> None:
			clock = timestamp[11:19] if timestamp else ""
			write(f"{clock:<8}  {label:<6} {' '.join(str(summary).split())}")

		follow_trace(_run_dir(path), show=show, stop=lambda: not follow)
		return
	with path.open(encoding="utf-8", errors="replace") as handle:
		total, last = 0, deque[str](maxlen=lines or None)
		for total, line in enumerate(handle, 1):
			last.append(line)
		if total > len(last):
			write(f"... {total - len(last)} earlier lines not shown (--lines 0 shows all)")
		for line in last:
			write(line.rstrip("\n"))
		while follow:
			line = handle.readline()
			if line:
				write(line.rstrip("\n"))
			else:
				time.sleep(0.5)


def _run_dir(path: Path) -> Path:
	return path.parent if path.name == RUNNER_LOG else path


def _size(n: float) -> str:
	for unit in ("B", "KB", "MB", "GB"):
		if n < 1024 or unit == "GB":
			return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
		n /= 1024
	return ""
