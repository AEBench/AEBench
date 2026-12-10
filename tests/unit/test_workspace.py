"""Where a run's workspace is created on the host.

Docker cases that run docker themselves mount the workspace at its host path,
so the agent sees these names; they must not name the benchmark.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from config import resolve_settings
from project_config import load_project_config
from runtime import workspace as workspace_module
from runtime.workspace import cleanup_workspace, create_workspace

# Non-empty, so resolve_settings does not fall back to the host's environment.
_NO_OVERRIDES = {"HOME": "/nonexistent"}


def _names_the_benchmark(text: str) -> bool:
	lowered = text.lower()
	return "aebench" in lowered or "ae_" in lowered or "artevalbench" in lowered


def test_the_default_workspace_root_does_not_name_the_benchmark(tmp_path: Path) -> None:
	settings = resolve_settings(load_project_config(tmp_path), environ=_NO_OVERRIDES)

	assert settings.tmp_workspace_root == Path("/tmp/workspaces")
	assert not _names_the_benchmark(str(settings.tmp_workspace_root))


def test_the_workspace_root_can_still_be_overridden(tmp_path: Path) -> None:
	settings = resolve_settings(
		load_project_config(tmp_path),
		environ={"AEBENCH_EPHEMERAL_WORKSPACE_ROOT": str(tmp_path / "fast-ssd")},
	)

	assert settings.tmp_workspace_root == tmp_path / "fast-ssd"


def test_a_run_directory_is_named_after_the_case_and_not_the_benchmark(tmp_path: Path) -> None:
	workspace = create_workspace("OSDI24 Kondo", tmp_path)

	assert workspace.name == "workspace" and workspace.is_dir()
	run_dir = workspace.parent
	assert run_dir.parent == tmp_path
	assert run_dir.name.startswith("osdi24_kondo-")
	assert not _names_the_benchmark(str(workspace.relative_to(tmp_path)))


def test_each_run_gets_its_own_private_run_directory(tmp_path: Path) -> None:
	first = create_workspace("kondo", tmp_path)
	second = create_workspace("kondo", tmp_path)

	assert first.parent != second.parent
	assert first.parent.stat().st_mode & 0o777 == 0o700


def test_a_btrfs_workspace_is_a_subvolume_in_the_same_layout(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	created: list[Path] = []
	monkeypatch.setattr(
		workspace_module.btrfs,
		"create_subvolume",
		lambda path: (created.append(path), path.mkdir()),
	)

	workspace = create_workspace("kondo", tmp_path, subvolume=True)

	assert created == [workspace]
	assert workspace.name == "workspace" and workspace.parent.name.startswith("kondo-")


def test_cleanup_removes_the_run_directory(tmp_path: Path) -> None:
	workspace = create_workspace("kondo", tmp_path)
	(workspace.parent / "agent-support").mkdir()
	(workspace / "kondo").mkdir()

	cleanup_workspace(workspace, keep=False)

	assert not workspace.parent.exists()
	assert tmp_path.is_dir()


def test_cleanup_keeps_the_run_directory_when_asked(tmp_path: Path) -> None:
	workspace = create_workspace("kondo", tmp_path)

	cleanup_workspace(workspace, keep=True)

	assert workspace.is_dir()


@pytest.mark.parametrize("run_dir_name", ["kondo", "home", "kondo-notrandom", "-12345678"])
def test_cleanup_refuses_a_directory_it_did_not_create(tmp_path: Path, run_dir_name: str) -> None:
	workspace = tmp_path / run_dir_name / "workspace"
	workspace.mkdir(parents=True)

	cleanup_workspace(workspace, keep=False)

	assert workspace.is_dir()
