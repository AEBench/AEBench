"""Tests that recorded file events are parsed and linked to the command that caused them,
and that the recorder image and command are built from the packaged assets."""

import re
import shutil
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from cli import _build_parser, _run_options
from models import RunOptions
from runtime.monitors.ebpf import recorder as file_events

if sys.version_info >= (3, 11):
	import tomllib
else:  # pragma: no cover
	import tomli as tomllib


def test_the_cgroup_id_is_the_inode_of_the_container_scope(tmp_path: Path) -> None:
	scope = tmp_path / "system.slice" / "docker-abc.scope"
	scope.mkdir(parents=True)

	assert file_events.cgroup_id("abc", root=tmp_path) == scope.stat().st_ino


def test_the_cgroup_id_is_found_with_the_cgroupfs_driver(tmp_path: Path) -> None:
	scope = tmp_path / "docker" / "abc"
	scope.mkdir(parents=True)

	assert file_events.cgroup_id("abc", root=tmp_path) == scope.stat().st_ino


def test_a_missing_cgroup_is_an_error(tmp_path: Path) -> None:
	with pytest.raises(FileNotFoundError):
		file_events.cgroup_id("abc", root=tmp_path)


def test_the_recorder_runs_privileged_next_to_the_traced_container() -> None:
	run = file_events.recorder_command(42, "ebpf-recorder:x", "all", 7)

	assert run[:2] == ["docker", "run"] and run[-4:] == ["ebpf-recorder:x", "42", "all", "7"]
	assert "--privileged" in run and "--pid=host" in run and "--rm" in run
	assert run[run.index("--name") + 1] == file_events.recorder_name(42)
	assert file_events.recorder_name(42).startswith("trace-")
	assert "/sys/kernel/tracing:/sys/kernel/tracing" in run
	clock, mode = file_events.header_lines("filtered", 7).splitlines()
	assert clock.startswith("clock\t") and len(clock.split("\t")) == 3
	assert mode == "mode\tfiltered\t7"


def test_the_assets_are_shipped_next_to_the_module() -> None:
	assert (file_events.ASSETS_DIR / "Dockerfile").is_file()
	assert (file_events.ASSETS_DIR / "file_events.bt").is_file()


def test_the_image_tag_changes_with_the_script(tmp_path: Path) -> None:
	assets = tmp_path / "assets"
	shutil.copytree(file_events.ASSETS_DIR, assets)
	before = file_events.image_tag(assets)
	assert before == file_events.image_tag(file_events.ASSETS_DIR)
	assert before.startswith(f"{file_events.IMAGE}:")

	script = assets / "file_events.bt"
	script.write_text(script.read_text(encoding="utf-8") + "// changed\n", encoding="utf-8")

	assert file_events.image_tag(assets) != before


def _fake_docker(monkeypatch: pytest.MonkeyPatch, *, present: bool, built: int = 0) -> list:
	calls: list[list[str]] = []

	def run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
		calls.append(cmd)
		if cmd[:3] == ["docker", "image", "inspect"]:
			return subprocess.CompletedProcess(cmd, 0 if present else 1, "", "")
		return subprocess.CompletedProcess(cmd, built, "", "")

	monkeypatch.setattr(file_events.subprocess, "run", run)
	return calls


def test_a_missing_image_is_built_from_the_packaged_assets(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	calls = _fake_docker(monkeypatch, present=False)

	file_events.ensure_image("ebpf-recorder:t", log=tmp_path / "infra.log")

	build = calls[1]
	assert build[:2] == ["docker", "build"]
	assert build[build.index("-t") + 1] == "ebpf-recorder:t"
	assert build[-1] == str(file_events.ASSETS_DIR)
	assert "ebpf-recorder:t" in (tmp_path / "infra.log").read_text(encoding="utf-8")


def test_a_present_image_is_not_rebuilt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	calls = _fake_docker(monkeypatch, present=True)

	file_events.ensure_image("ebpf-recorder:t", log=tmp_path / "infra.log")

	assert len(calls) == 1


def test_a_failed_build_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	_fake_docker(monkeypatch, present=False, built=1)

	with pytest.raises(RuntimeError, match="build"):
		file_events.ensure_image("ebpf-recorder:t", log=tmp_path / "infra.log")


@pytest.mark.parametrize(
	("poll", "wait", "error"),
	[
		(137, [], "exited .* before stop"),
		(None, [subprocess.TimeoutExpired("docker run", 1), -9], "timed out during shutdown"),
		(None, [137], "exited .* during shutdown"),
		(None, [0], None),
	],
)
def test_recorder_stop_reports_incomplete_recordings(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
	poll: int | None,
	wait: list[int | Exception],
	error: str | None,
) -> None:
	calls = _fake_docker(monkeypatch, present=True)
	recorder = file_events.FileEventsRecorder(tmp_path / file_events.RAW_BASENAME)
	recorder.name = "recorder"
	recorder._process = Mock(poll=Mock(return_value=poll), wait=Mock(side_effect=wait))
	with recorder.raw_path.open("w", encoding="utf-8") as raw:
		raw.write("partial trace")
		recorder._raw = raw
		with pytest.raises(RuntimeError, match=error) if error else nullcontext():
			recorder.stop(timeout=1)
		assert raw.closed
	assert calls == [["docker", "rm", "-f", "recorder"]]
	# The trace is kept, followed by the lost-event line stop() always appends.
	assert recorder.raw_path.read_text(encoding="utf-8") == (
		"partial trace" + file_events.lost_line(recorder.log_path)
	)


_MONITOR = ["case", "monitor", "c", "--agent", "a", "--model", "m"]


def test_file_events_are_filtered_by_default() -> None:
	assert RunOptions().file_events == "filtered"
	assert _run_options(_build_parser().parse_args(_MONITOR)).file_events == "filtered"


@pytest.mark.parametrize("mode", ["filtered", "all", "off"])
def test_the_file_events_mode_comes_from_the_flag(mode: str) -> None:
	args = _build_parser().parse_args([*_MONITOR, "--file-events", mode])

	assert _run_options(args).file_events == mode


def test_an_unknown_file_events_mode_is_rejected() -> None:
	with pytest.raises(SystemExit):
		_build_parser().parse_args([*_MONITOR, "--file-events", "verbose"])


def test_the_recorder_container_and_image_do_not_name_the_benchmark() -> None:
	# Agents with the host Docker socket can list containers, images and their commands.
	dockerfile = (file_events.ASSETS_DIR / "Dockerfile").read_text(encoding="utf-8")
	names = [
		file_events.IMAGE,
		file_events.recorder_name(42),
		*file_events.recorder_command(42, "img:x", "filtered", file_events.MAP_CAP),
	]
	assert not [name for name in names if "aebench" in name.lower()]
	assert "/opt/aebench" not in dockerfile


def test_only_the_recorder_image_installs_bpftrace() -> None:
	# The recorder runs next to the agent's container; a tracer inside the agent
	# image is unused and tells the agent it may be traced.
	root = Path(__file__).resolve().parents[2]
	agent_image = (root / "Dockerfile").read_text(encoding="utf-8")
	recorder_image = (file_events.ASSETS_DIR / "Dockerfile").read_text(encoding="utf-8")
	assert "bpftrace" not in agent_image
	assert "bpftrace" in recorder_image


def test_the_recorder_files_ship_as_runtime_package_data() -> None:
	# The runner builds the recorder image from these files, so an installed
	# AEBench needs them next to the recorder module.
	root = Path(__file__).resolve().parents[2]
	ebpf = root / "src" / "runtime" / "monitors" / "ebpf"
	pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
	package_data = pyproject["tool"]["setuptools"]["package-data"]["runtime"]
	assert file_events.ASSETS_DIR.resolve() == ebpf
	assert (ebpf / "__init__.py").is_file() and (ebpf.parent / "__init__.py").is_file()
	for name in file_events.ASSET_NAMES:
		assert (ebpf / name).is_file() and f"monitors/ebpf/{name}" in package_data


def test_a_summary_counts_file_events_and_lost_events_without_linking(tmp_path: Path) -> None:
	raw = tmp_path / file_events.RAW_BASENAME
	raw.write_text(
		"clock\t1000\t10\n"
		"open_write\t11\t900\t7\t500\t/repo/out.txt\n"
		"open_read\t12\t900\t7\t500\t/repo/in.txt\n"
		"fork\t13\t900\t7\t500\t901\t8\t600\n"
		"open_exec\t14\t901\t8\t600\t/usr/bin/make\n"
		"repeat\t11\t7\t500\t3\t20\n"
		"capped\t500000\n"
		"lost\t4\n",
		encoding="utf-8",
	)

	info = file_events.summarize(raw)

	assert (info.status, info.events, info.lost, info.raw_path) == ("recorded", 3, 4, str(raw))
	assert not (tmp_path / "file_events.jsonl").exists()


def test_the_lost_line_sums_every_lost_report_in_the_log(tmp_path: Path) -> None:
	log = tmp_path / file_events.LOG_BASENAME
	log.write_text("Attached 3 probes\nLost 4 events\nLost 2 events\n", encoding="utf-8")

	assert file_events.lost_line(log) == "lost\t6\n"
	assert file_events.lost_line(tmp_path / "missing.log") == "lost\t0\n"


def test_every_raw_line_kind_is_documented() -> None:
	# Readers of file_events.raw.tsv rely on docs/architecture/records.md.
	root = Path(__file__).resolve().parents[2]
	script = (file_events.ASSETS_DIR / "file_events.bt").read_text(encoding="utf-8")
	kinds = set(re.findall(r'printf\("([a-z_]+)\\t', script)) | {"open_read", "open_write"}
	kinds |= {"clock", "mode", "lost"}
	records = (root / "docs" / "architecture" / "records.md").read_text(encoding="utf-8")

	assert {"open_exec", "fork", "repeat", "capped"} <= kinds
	assert not [kind for kind in sorted(kinds) if f"| `{kind}` |" not in records]
