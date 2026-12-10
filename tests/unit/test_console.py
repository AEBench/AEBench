from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from textual.pilot import Pilot

import console
from cli import cli_main
from project_config import load_project_config

Script = Callable[[console.CupolaConsole, Pilot[int]], Awaitable[None]]


def _drive(tmp_path: Path, script: Script, size: tuple[int, int] = (100, 24)) -> None:
	async def run() -> None:
		app = console.CupolaConsole(tmp_path / "session", tmp_path / "runs")
		async with app.run_test(size=size) as pilot:
			await script(app, pilot)

	asyncio.run(run())


def _timeline(app: console.CupolaConsole) -> str:
	return "\n".join(line.text.rstrip() for line in app.query_one(console.RichLog).lines)


async def _until(pilot: Pilot[int], done: Callable[[], bool]) -> None:
	for _ in range(200):
		if done():
			return
		await pilot.pause(0.05)
	raise AssertionError("timed out")


async def _enter(app: console.CupolaConsole, pilot: Pilot[int], command: str) -> None:
	app.query_one(console.CommandLine).load_text(command)
	await pilot.press("enter")


def _fake_cli(monkeypatch: pytest.MonkeyPatch, code: str) -> None:
	monkeypatch.setattr(console, "_CUPOLA", [sys.executable, "-c", code])


def test_shell_runs_a_typed_command_and_shows_its_output(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_fake_cli(monkeypatch, "import sys; print('args', sys.argv[1:]); sys.exit(3)")

	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		await _enter(app, pilot, "cupola task run 'my case'")
		# The command line is free again while the command runs.
		assert app.query_one(console.CommandLine).text == ""
		await _until(pilot, lambda: "[exit 3]" in _timeline(app))
		lines = _timeline(app).splitlines()
		# A leading "cupola" is dropped, and quotes group words as in a shell.
		assert lines[0].endswith("cupola   $ cupola task run 'my case'")
		assert lines[1].endswith("cupola   args ['task', 'run', 'my case']")
		assert lines[2].endswith("error    [exit 3]")

	_drive(tmp_path, script)


def test_shell_wraps_long_lines_instead_of_cutting_them(tmp_path: Path) -> None:
	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		app.show("2026-12-09T03:25:10Z", "text", "word " * 30)
		await pilot.pause()
		assert _timeline(app).count("word") == 30
		assert _timeline(app).splitlines()[0].startswith("03:25:10 text     word")

	_drive(tmp_path, script, size=(60, 24))


def test_shell_reports_a_line_it_cannot_split(tmp_path: Path) -> None:
	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		await _enter(app, pilot, "task run 'unclosed")
		await pilot.pause()
		assert "quotation" in _timeline(app)
		assert not app.running

	_drive(tmp_path, script)


def test_ctrl_c_interrupts_the_newest_command_and_quits_when_none_runs(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_fake_cli(monkeypatch, "import time; print('started', flush=True); time.sleep(30)")

	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		await _enter(app, pilot, "task run x")
		await _until(pilot, lambda: "started" in _timeline(app))
		await pilot.press("ctrl+c")
		await _until(pilot, lambda: not app.running)
		assert "Interrupt sent" in _timeline(app) and "[exit" in _timeline(app)
		# With nothing running, the first Ctrl-C only says how to quit.
		await pilot.press("ctrl+c")
		assert app.is_running and "Ctrl-C again" in _timeline(app)
		await pilot.press("ctrl+c")
		assert not app.is_running

	_drive(tmp_path, script)


def test_ctrl_q_asks_again_while_a_command_runs_then_stops_it(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_fake_cli(monkeypatch, "import time; time.sleep(30)")
	sent: list[int] = []
	monkeypatch.setattr(console.os, "killpg", lambda pid, _sig: sent.append(pid))

	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		await _enter(app, pilot, "task run x")
		process = app.running[0]
		await pilot.press("ctrl+q")
		assert app.is_running and "Ctrl-Q again" in _timeline(app)
		await pilot.press("ctrl+q")
		assert not app.is_running
		assert sent == [process.pid]
		process.kill()

	_drive(tmp_path, script)


def test_up_and_down_walk_the_saved_history(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_fake_cli(monkeypatch, "pass")
	history = tmp_path / "session" / console.HISTORY
	history.parent.mkdir()
	history.write_text("agent list\n")

	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		line = app.query_one(console.CommandLine)
		await _enter(app, pilot, "task validate x")
		await _enter(app, pilot, "task validate x")
		texts = []
		for key in ("up", "up", "up", "down", "down"):
			await pilot.press(key)
			texts.append(line.text)
		assert texts == ["task validate x", "agent list", "agent list", "task validate x", ""]
		await _until(pilot, lambda: not app.running)

	_drive(tmp_path, script)
	# A command typed twice in a row is kept once.
	assert history.read_text().splitlines() == ["agent list", "task validate x"]


def test_shell_shows_the_newest_runs_agent_events(tmp_path: Path) -> None:
	run_dir = tmp_path / "runs" / "case_x" / "2026-12-09_01-00-00_000000"

	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		await pilot.pause(0.1)
		run_dir.mkdir(parents=True)
		(run_dir / "runner_output.log").write_text(
			'[2026-10-23T02:38:46Z] {"type":"item.started","item":{"type":"command_execution",'
			'"command":"make","status":"in_progress"}}\n'
		)
		await _until(pilot, lambda: "make" in _timeline(app))
		assert _timeline(app).splitlines() == [
			"         run      case_x/2026-12-09_01-00-00_000000",
			"02:38:46 shell    make",
		]

	_drive(tmp_path, script)


def test_status_line_counts_the_runs_commands_and_snapshots(tmp_path: Path) -> None:
	app = console.CupolaConsole(tmp_path, tmp_path / "runs")
	assert app.status().startswith("Waiting for a run under")
	started = datetime.now(timezone.utc) - timedelta(seconds=75)
	case_dir = tmp_path / "runs" / "case_x"
	monitor = case_dir / "monitor" / "f1c69d40"
	monitor.mkdir(parents=True)
	(monitor / "trace_meta.json").write_text("{}")
	# The monitor of an older run of the same case is not counted.
	(case_dir / "monitor" / "old").mkdir()
	(case_dir / "monitor" / "old" / "trace_meta.json").write_text("{}")
	os.utime(case_dir / "monitor" / "old" / "trace_meta.json", (0, 0))
	commands = monitor / "commands.jsonl"
	commands.write_text('{"event": "start"}\n{"event": "end"}\n{"event": "en')
	(monitor / "workdir_snapshots.jsonl").write_text("{}\n")
	app.case_command = ["task", "monitor", "cases/case_x", "--agent", "claude"]
	app.run_dir = case_dir / started.strftime("%Y-%m-%d_%H-%M-%S_%f")

	assert app.status().startswith("case_x · claude · running 01:1")
	assert app.status().endswith("1 commands · 1 snapshots")
	with commands.open("a") as handle:
		handle.write('d"}\n')
	assert app.status().endswith("2 commands · 1 snapshots")
	(app.run_dir / "case_result.json").parent.mkdir()
	finished = (started + timedelta(minutes=14, seconds=29)).isoformat()
	(app.run_dir / "case_result.json").write_text(
		f'{{"status": "success", "finished_at": "{finished}"}}'
	)
	assert app.status() == ("case_x · claude · success after 14:29 · 2 commands · 1 snapshots")


def test_cli_console_opens_the_session_under_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
	opened: list[tuple[Path, Path]] = []
	monkeypatch.setattr(console, "launch_shell", lambda *dirs: opened.append(dirs) or 0)

	assert cli_main(["console"]) == 0
	state = load_project_config(Path.cwd())
	runs_dir = state.config.resolve_case_runs_dir(state.root)
	assert opened == [(Path("~/.cache/aebench/console").expanduser(), runs_dir)]


def test_page_keys_scroll_the_timeline_and_new_lines_do_not_pull_it_down(tmp_path: Path) -> None:
	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		timeline = app.query_one(console.RichLog)
		for n in range(100):
			app.show(None, "text", f"line {n}")
		await pilot.pause()
		bottom = timeline.scroll_y
		await pilot.press("pageup")
		await pilot.pause()
		assert timeline.scroll_y < bottom
		reading = timeline.scroll_y
		app.show(None, "text", "a new line")
		await pilot.pause()
		assert timeline.scroll_y == reading
		await pilot.press("ctrl+end")
		await pilot.pause()
		app.show(None, "text", "another")
		await pilot.pause()
		assert timeline.is_vertical_scroll_end

	_drive(tmp_path, script)


def test_tab_completes_paths_and_bare_log_names_from_the_newest_run(tmp_path: Path) -> None:
	run = tmp_path / "runs" / "case_a" / "2026-02-01_00-00"
	run.mkdir(parents=True)
	for name in ("infra.log", "info.md", "result.jsonl"):
		(run / name).write_text("", encoding="utf-8")
	runs = tmp_path / "runs"

	assert console.complete(f"log {tmp_path}/ru", runs) == (f"log {tmp_path}/runs/", ["runs/"])
	assert console.complete("log res", runs) == ("log result.jsonl", ["result.jsonl"])
	assert console.complete("log inf", runs) == ("log inf", ["info.md", "infra.log"])
	assert console.complete("task run zzz", runs) == ("task run zzz", [])

	async def script(app: console.CupolaConsole, pilot: Pilot[int]) -> None:
		command = app.query_one(console.CommandLine)
		command.load_text("log res")
		await pilot.press("tab")
		assert command.text == "log result.jsonl"
		command.load_text("log inf")
		await pilot.press("tab")
		assert command.text == "log inf"
		assert "info.md  infra.log" in _timeline(app)

	_drive(tmp_path, script)
