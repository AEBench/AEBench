"""Tests of the interface the case runner drives every monitor through."""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.monitors import base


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
