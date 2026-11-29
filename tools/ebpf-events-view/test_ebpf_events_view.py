"""Tests that ebpf_events_view prints the recorder's linked file events in each view."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import ebpf_events_view  # noqa: E402

HEADER = "    #  TIME          TYPE   PID      COMMAND   PATH"
T0 = 1795168800.0  # 2026-11-20T10:00:00Z
CMD = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa1"


def event(dt, event_type, path, command=CMD, pid=40, **extra):
	return {"t": T0 + dt, "event_type": event_type, "path": path, "command_id": command, "pid": pid, "host_pid": 31000 + pid, **extra}


EVENTS = [
	{"recorder": "bpftrace", "lost": 0, "events": 9},
	event(-10, "open_exec", "/usr/local/bin/node", command=None, pid=7),
	event(0.5, "open_exec", "/bin/bash"),
	event(0.6, "access", "/repo/Makefile"),
	event(1.25, "close_write", "/repo/build/a.o", pid=41),
	event(2.0, "access", "/usr/lib/libc.so.6", pid=41),
	event(3.0, "close_write", "/tmp/out\ttab.txt", command="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb2", pid=50),
	event(-9, "close_write", "/repo/notes.md", command=None, pid=7),
]


@pytest.fixture
def run(tmp_path, capsys, monkeypatch):
	monkeypatch.setenv("COLUMNS", "200")

	def run(records, *args, target=None, raw=None):
		log = tmp_path / "file_events.jsonl"
		log.write_text(raw if raw is not None else "".join(json.dumps(r) + "\n" for r in records))
		ebpf_events_view.main([str(target or log), *args])
		return capsys.readouterr().out.splitlines()

	return run


def test_compact_is_the_default_and_lists_events_in_time_order(run):
	assert run(EVENTS) == run(EVENTS, "--compact") == [
		HEADER,
		"    1  09:59:50.000  exec   7        -         /usr/local/bin/node",
		"    2  09:59:51.000  write  7        -         /repo/notes.md",
		"    3  10:00:00.500  exec   40       aaaaaaaa  /bin/bash",
		"    4  10:00:00.600  read   40       aaaaaaaa  /repo/Makefile",
		"    5  10:00:01.250  write  41       aaaaaaaa  /repo/build/a.o",
		"    6  10:00:02.000  read   41       aaaaaaaa  /usr/lib/libc.so.6",
		"    7  10:00:03.000  write  50       bbbbbbbb  /tmp/out\\ttab.txt",
		"7 events; 9 recorded by bpftrace",
	]


def test_compact_path_width_is_configurable_and_lost_events_are_reported(run):
	out = run([{"recorder": "bpftrace", "lost": 3, "events": 10}, event(0, "access", "/a/very/long/path/to/some/file.txt")], "--width", "12")
	assert out[1].endswith("  /a/very/l...")
	assert out[-1] == "1 events; 10 recorded by bpftrace; 3 lost, so the trace is incomplete"


def test_expanded_groups_events_by_command_and_folds_reads(run):
	reads = [event(0.1 * i, "access", f"/usr/lib/lib{i}.so") for i in range(12)]
	out = run(EVENTS + reads, "--expanded")
	assert out[:5] == [
		"no command, pid 7  09:59:50 -> 09:59:51  1 write  1 exec  0 reads  pids 7",
		"\twrites (1)", "\t\t#2  09:59:51.000  pid 7  /repo/notes.md",
		"\texecs (1)", "\t\t#1  09:59:50.000  pid 7  /usr/local/bin/node",
	]
	command = out.index(f"command {CMD}  10:00:00 -> 10:00:02  1 write  1 exec  14 reads  pids 40, 41")
	assert "\treads (14)" in out[command:]
	assert "\t\t... 4 more reads" in out[command:]
	assert out[-1] == "19 events; 9 recorded by bpftrace"


def test_verbose_prints_every_field_of_every_line(run):
	extra = event(4.0, "close_nowrite", "/repo/x", cookie=None, dropped_before=2)
	out = run([], "--verbose", raw="".join(json.dumps(r) + "\n" for r in EVENTS + [extra]) + "not json\n[1, 2]\n")
	assert out[:4] == ["--- line 1  header", "\trecorder: bpftrace", "\tlost: 0", "\tevents: 9"]
	start = out.index("\t#3  line 3")
	assert out[start : start + 6] == ["\t#3  line 3", "\t\tt: 1795168800.5  (10:00:00.500)", "\t\tevent_type: open_exec  (exec)", "\t\tpath: /bin/bash", "\t\tpid: 40", "\t\thost_pid: 31040"]
	assert "\t\tcommand_id: null" in out  # shown per event only where the group is no command
	assert "\t\tdropped_before: 2" in out and "\t\tcookie: null" in out
	assert "--- line 10  not an event" in out and "\tnot json" in out
	assert out[-1] == "8 events; 9 recorded by bpftrace; 2 lines that are no event"


def test_the_older_header_and_event_names_are_read(run):
	records = [{"record_type": "header", "scope": ["/ws"], "t_start": T0}, event(0, "moved_to", "/ws/a"), event(1, "close_nowrite", "/ws/b")]
	assert [row.split()[2] for row in run(records)[1:3]] == ["write", "read"]
	assert "\tscope: [\"/ws\"]" in run(records, "--verbose")


def test_a_monitor_folder_or_the_run_folder_next_to_it_finds_the_log(run, tmp_path):
	direct = run(EVENTS)
	assert run(EVENTS, target=tmp_path) == direct
	(tmp_path / "case" / "monitor").mkdir(parents=True)
	(tmp_path / "case" / "monitor" / "file_events.jsonl").write_text(json.dumps(event(0, "access", "/x")) + "\n")
	(tmp_path / "case" / "run").mkdir()
	assert run(EVENTS, target=tmp_path / "case" / "run")[1].endswith("  /x")


def test_malformed_lines_do_not_crash_any_view(run):
	deep = node = {}
	for _ in range(3000):
		node["a"] = {}
		node = node["a"]
	raw = "\n".join([
		json.dumps({"recorder": "bpftrace", "lost": "x", "events": None}),
		json.dumps({"t": "soon", "event_type": 5, "path": ["a"], "command_id": ["c"], "pid": {"p": 1}}),
		json.dumps({"t": 1e300, "event_type": "close_write", "path": None}),
		json.dumps({"t": float("nan"), "event_type": None}),
		json.dumps({"t": T0, "event_type": "access", "path": "/x", "deep": deep}),
		"[" * 100000 + "]" * 100000,
		"",
	])
	for mode in ("--compact", "--expanded", "--verbose"):
		assert run([], mode, raw=raw)
	out = run([], raw=raw)
	assert [row.split()[1] for row in out[1:5]] == ["10:00:00.000", "-", "-", "-"]
	assert out[-1] == "4 events; 1 lines that are no event"


def test_a_missing_log_and_a_width_below_four_are_errors(tmp_path):
	with pytest.raises(SystemExit) as exit:
		ebpf_events_view.main([str(tmp_path / "nowhere")])
	assert exit.value.code == f"ebpf_events_view: no file_events.jsonl at {tmp_path / 'nowhere'}"
	(tmp_path / "file_events.jsonl").write_text("")
	with pytest.raises(SystemExit) as exit:
		ebpf_events_view.main([str(tmp_path), "--width", "3"])
	assert exit.value.code == 2


def test_a_reader_that_stops_early_ends_the_output_quietly(tmp_path):
	(tmp_path / "file_events.jsonl").write_text("".join(json.dumps(event(i / 1000, "access", f"/lib/{i}")) + "\n" for i in range(50000)))
	script = Path(ebpf_events_view.__file__)
	p = subprocess.run(["bash", "-o", "pipefail", "-c", f"{sys.executable} {script} {tmp_path} --verbose | head -1"], capture_output=True, text=True)
	assert p.returncode == 0 and p.stderr == "" and p.stdout.startswith("=")
