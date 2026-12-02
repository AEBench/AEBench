"""Tests of the interface the case runner drives every monitor through, and of which
monitors a run's options turn on."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from cli import _build_parser, _run_options
from runtime.agent_runner import RUNTIME_TOOL_HOOKS_DIR, TOOL_HOOK_SETTINGS
from runtime.agents import AgentConfig, AgentDefinition, ToolHookFormat
from runtime.case_runner import _CaseRunner
from runtime.monitors import base
from runtime.monitors.aeshell.shell_monitor import AeshellMonitor
from runtime.monitors.ebpf.monitor import FileEventsMonitor
from runtime.workspace import SNAPSHOTS_DIRNAME, TOOL_HOOKS_DIRNAME


def test_agent_setups_combine_what_each_monitor_adds() -> None:
	socket = base.AgentSetup(
		socket_mount=(Path("/tmp/mon-1"), "/run/aebench"), shell_path="/x/bash"
	)
	hooks = base.AgentSetup(
		tool_hooks_mount=(Path("/tmp/hooks"), "/run/hooks"), tool_hook_settings="s"
	)

	combined = base.AgentSetup().combine(socket).combine(hooks)

	assert combined == base.AgentSetup(
		socket_mount=(Path("/tmp/mon-1"), "/run/aebench"),
		tool_hooks_mount=(Path("/tmp/hooks"), "/run/hooks"),
		shell_path="/x/bash",
		tool_hook_settings="s",
	)


def test_two_monitors_cannot_set_the_same_part_of_the_agent_setup() -> None:
	with pytest.raises(ValueError, match="shell_path"):
		base.AgentSetup(shell_path="/a").combine(base.AgentSetup(shell_path="/b"))


def test_a_monitor_adds_nothing_to_the_agent_setup_by_default() -> None:
	class Quiet(base.Monitor):
		name = "quiet monitor"

		def start(self, runtime: object) -> None:
			pass

		def verify(self, runtime: object) -> None:
			pass

		def stop(self) -> list[str]:
			return []

		def abort(self) -> None:
			pass

		def report(self, info: object) -> object:
			return info

	assert Quiet().prepare() == base.AgentSetup()


def test_a_monitor_must_define_its_whole_lifecycle() -> None:
	class StartOnly(base.Monitor):
		name = "partial monitor"

		def start(self, runtime: object) -> None:
			pass

	with pytest.raises(TypeError):
		StartOnly()  # type: ignore[abstract]


def _runner(tmp_path: Path, command: str, *flags: str) -> _CaseRunner:
	"""A runner past workspace setup, with the options the CLI gives `case <command>`."""
	args = ["case", command, "demo", "--agent", "claude", "--model", "m", *flags]
	runner = _CaseRunner(
		SimpleNamespace(settings=SimpleNamespace(command_socket_root=tmp_path / "sockets")),
		tmp_path / "demo",
		options=_run_options(_build_parser().parse_args(args)),
		save_path=None,
		on_output_dir=None,
	)
	runner.case = SimpleNamespace(id="demo")
	runner.case_runs_root = tmp_path / "runs"
	runner.workspace_root = tmp_path / "ae_workspace_demo" / "workspace"
	runner.workspace = runner.workspace_root / "repo"
	runner.paths = SimpleNamespace(infra_log_path=tmp_path / "infra.log")
	runner.agent_definition = AgentDefinition(
		name="claude", directory=tmp_path, config=AgentConfig()
	)
	return runner


def test_an_unmonitored_run_has_no_monitors(tmp_path: Path) -> None:
	assert _runner(tmp_path, "run")._select_monitors() == []


@pytest.mark.parametrize(("command", "flags"), [("monitor", ()), ("run", ("--trajectory-audit",))])
def test_command_monitoring_turns_on_aeshell_then_file_events(
	tmp_path: Path, command: str, flags: tuple[str, ...]
) -> None:
	aeshell, file_events = _runner(tmp_path, command, *flags)._select_monitors()

	assert isinstance(aeshell, AeshellMonitor) and isinstance(file_events, FileEventsMonitor)
	# One monitor directory per run, keyed by a token, shared by both monitors.
	assert aeshell.trace_dir.parent == (tmp_path / "runs" / "demo" / "monitor").resolve()
	assert file_events.trace_dir == aeshell.trace_dir
	assert aeshell.broker.workspace_dir == tmp_path / "ae_workspace_demo" / "workspace" / "repo"
	assert aeshell.broker.workdir_snapshots is None
	assert file_events.mode == "filtered"
	assert file_events.build_log == tmp_path / "infra.log"


@pytest.mark.parametrize("mode", ["all", "off"])
def test_the_file_events_mode_reaches_the_file_events_monitor(tmp_path: Path, mode: str) -> None:
	# With off it records nothing, and reports itself disabled.
	_aeshell, file_events = _runner(tmp_path, "monitor", "--file-events", mode)._select_monitors()

	assert isinstance(file_events, FileEventsMonitor) and file_events.mode == mode


def test_workdir_snapshots_are_a_feature_of_the_aeshell_monitor(tmp_path: Path) -> None:
	runner = _runner(tmp_path, "monitor", "--workdir-snapshots", "--socket-dir", "/tmp/s")
	aeshell, _file_events = runner._select_monitors()

	assert isinstance(aeshell, AeshellMonitor)
	target = aeshell.broker.workdir_snapshots
	assert target is not None and target.subvolume == runner.workspace_root
	assert target.snapshot_dir == tmp_path / "ae_workspace_demo" / SNAPSHOTS_DIRNAME
	assert aeshell.tool_hooks_dir == tmp_path / "ae_workspace_demo" / TOOL_HOOKS_DIRNAME
	assert aeshell.agent is runner.agent_definition
	assert aeshell.broker._socket_root == Path("/tmp/s")


def test_workdir_snapshots_without_command_monitoring_still_install_the_hook(
	tmp_path: Path,
) -> None:
	# Only RunOptions built outside the CLI ask for this. As before the monitors, the
	# hook is installed with no broker to answer it, so no monitor is turned on.
	runner = _runner(tmp_path, "run")
	runner.workdir_snapshots = True
	runner.workspace_root.mkdir(parents=True)
	runner.agent_definition = AgentDefinition(
		name="claude", directory=tmp_path, config=AgentConfig(tool_hooks=ToolHookFormat.CLAUDE_CODE)
	)

	runner._prepare_monitors()

	assert runner.monitors == [] and runner.monitor is None
	setup = runner.agent_setup
	hooks_dir = tmp_path / "ae_workspace_demo" / TOOL_HOOKS_DIRNAME
	assert setup.tool_hooks_mount == (hooks_dir, RUNTIME_TOOL_HOOKS_DIR)
	assert setup.tool_hook_settings == f"{RUNTIME_TOOL_HOOKS_DIR}/{TOOL_HOOK_SETTINGS}"
	assert (hooks_dir / TOOL_HOOK_SETTINGS).is_file()
	assert setup.socket_mount is None and setup.shell_path is None
