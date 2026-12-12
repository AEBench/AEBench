"""Workspace and task registry helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from constants import CASE_MANIFEST_FILENAME
from models import UpstreamConfig, UpstreamSourceType
from project_config import (
	BundleRegistry,
	BundleRegistryCase,
	ProjectState,
	default_user_config_path,
	load_bundle_registry_file,
)

_WORKSPACE_CONFIG_TEXT = "# Cupola workspace configuration.\n"


@dataclass(frozen=True, slots=True)
class WorkspaceInitResult:
	created: tuple[Path, ...]


def initialize_workspace(workspace: Path) -> WorkspaceInitResult:
	root = workspace.expanduser().resolve()
	root.mkdir(parents=True, exist_ok=True)

	created: list[Path] = []

	config_path = root / "cupola.toml"
	if not config_path.exists():
		config_path.write_text(_WORKSPACE_CONFIG_TEXT, encoding="utf-8")
		created.append(config_path)

	registry_path = root / "tasks.json"
	if not registry_path.exists():
		_write_registry(registry_path, _empty_registry())
		created.append(registry_path)

	cases_dir = root / "aebench"
	if not cases_dir.exists():
		cases_dir.mkdir(parents=True, exist_ok=True)
		created.append(cases_dir)

	return WorkspaceInitResult(created=tuple(created))


def initialize_user_config() -> Path:
	path = default_user_config_path()
	path.parent.mkdir(parents=True, exist_ok=True)
	if not path.exists():
		path.write_text("", encoding="utf-8")
	return path


def register_case(
	case_id: str,
	case_dir: Path,
	*,
	project_state: ProjectState,
) -> None:
	registry_path = project_state.root / "tasks.json"
	registry = (
		load_bundle_registry_file(registry_path) if registry_path.exists() else _empty_registry()
	)

	registry.tasks[case_id] = BundleRegistryCase(
		path=_relative_to_project_root(case_dir, project_state.root)
	)
	_write_registry(registry_path, registry)


class CaseResolutionError(ValueError):
	"""A task reference names no existing task bundle."""


def resolve_case_ref(case_ref: str, *, project_state: ProjectState) -> Path:
	"""Resolves a user's task reference to an existing task directory.

	A registered id resolves to its path in tasks.json. Otherwise it tries, in order, a path
	relative to the current directory or an absolute path, a path relative to the project root, and
	an unregistered id under the bundles directory.

	Raises:
		CaseResolutionError: If no candidate holds a task.toml, or a registered id also names a
			different task directory as a path.
	"""
	root = project_state.root
	as_paths = [Path(case_ref).expanduser(), root / case_ref]
	entry = project_state.registry.tasks.get(case_ref)
	if entry is not None:
		registered = entry.resolve(root)
		if not (registered / CASE_MANIFEST_FILENAME).is_file():
			raise CaseResolutionError(
				f"cannot resolve task reference: {case_ref} "
				f"(registered at {entry.path}, which has no {CASE_MANIFEST_FILENAME})"
			)
		for path in as_paths:
			if (path / CASE_MANIFEST_FILENAME).is_file() and path.resolve() != registered.resolve():
				raise CaseResolutionError(
					f"ambiguous task reference: {case_ref} is registered at {entry.path} "
					f"and is also the task directory {path.resolve()}; pass {entry.path} "
					f"for the registered task or ./{case_ref} for the directory"
				)
		return registered.resolve()
	for candidate in [*as_paths, project_state.config.resolve_bundles_dir(root) / case_ref]:
		if (candidate / CASE_MANIFEST_FILENAME).is_file():
			return candidate.resolve()
	raise CaseResolutionError(f"cannot resolve task reference: {case_ref}")


def new_case_dir(
	case_id: str, *, project_state: ProjectState, target_dir: Path | None = None
) -> Path:
	"""Returns where cupola task init creates a task, target_dir if given, else the bundles directory."""
	if target_dir is not None:
		return target_dir.expanduser().resolve()
	return project_state.config.resolve_bundles_dir(project_state.root) / case_id


def infer_upstream_config(source: str, ref: str | None = None) -> UpstreamConfig:
	path = Path(source).expanduser()
	if path.exists():
		return UpstreamConfig(
			source_type=UpstreamSourceType.LOCAL,
			path=str(path.resolve()),
			requested_ref=ref,
		)

	parsed = urlparse(source)
	if source.startswith("git@") or source.endswith(".git") or parsed.scheme in {"ssh", "git"}:
		return UpstreamConfig(
			source_type=UpstreamSourceType.GIT,
			url=source,
			ref=ref,
			requested_ref=ref,
		)

	if parsed.scheme in {"http", "https"}:
		return UpstreamConfig(
			source_type=UpstreamSourceType.ARCHIVE,
			url=source,
			requested_ref=ref,
		)

	raise ValueError(f"unsupported task source: {source}")


def _empty_registry() -> BundleRegistry:
	return BundleRegistry.model_validate(
		{
			"tasks_dir": "aebench",
			"default_source": {
				"url": None,
				"ref": None,
				"tasks_subdir": "aebench",
			},
			"tasks": {},
		}
	)


def _relative_to_project_root(path: Path, root: Path) -> str:
	try:
		return path.expanduser().resolve().relative_to(root.expanduser().resolve()).as_posix()
	except ValueError as exc:
		raise ValueError(f"a task must live under the workspace root: {path}") from exc


def _write_registry(path: Path, registry: BundleRegistry) -> None:
	path.parent.mkdir(parents=True, exist_ok=True)
	path.write_text(
		json.dumps(registry.model_dump(mode="json", by_alias=True), indent=2) + "\n",
		encoding="utf-8",
	)


__all__ = [
	"CaseResolutionError",
	"WorkspaceInitResult",
	"infer_upstream_config",
	"initialize_user_config",
	"initialize_workspace",
	"new_case_dir",
	"register_case",
	"resolve_case_ref",
]
