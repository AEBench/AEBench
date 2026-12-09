from __future__ import annotations

from pathlib import Path

import pytest

import shell
from cli import cli_main
from project_config import load_project_config


def test_cli_shell_opens_the_session_under_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
	opened: list[tuple[Path, Path]] = []
	monkeypatch.setattr(shell, "launch_shell", lambda *dirs: opened.append(dirs) or 0)

	assert cli_main(["shell"]) == 0
	state = load_project_config(Path.cwd())
	runs_dir = state.config.resolve_case_runs_dir(state.root)
	assert opened == [(Path("~/.cache/aebench/shell").expanduser(), runs_dir)]
