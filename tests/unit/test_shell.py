from __future__ import annotations

from pathlib import Path

import pytest

import shell
from cli import cli_main


def test_cli_shell_opens_the_session_under_the_cache(monkeypatch: pytest.MonkeyPatch) -> None:
	opened: list[Path] = []
	monkeypatch.setattr(shell, "launch_shell", lambda session_dir: opened.append(session_dir) or 0)

	assert cli_main(["shell"]) == 0
	assert opened == [Path("~/.cache/aebench/shell").expanduser()]
