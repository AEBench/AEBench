from __future__ import annotations

import logging
import re
import secrets
import shutil
from pathlib import Path

from utils import safe_name

from . import btrfs

logger = logging.getLogger(__name__)

# Beside the workspace subvolume: snapshot N of a workdir-snapshot run is
# <tmp root>/snapshots/<N as 6 digits>, a read-only btrfs snapshot.
SNAPSHOTS_DIRNAME = "snapshots"
# Also beside it: the harness's tool hook and settings, mounted read-only into the container.
TOOL_HOOKS_DIRNAME = "tool-hooks"

# A run directory is <case>-<8 hex digits>. The agent can see this name (a
# docker-using case mounts the workspace at its host path), so it names the
# case and nothing else; cleanup_workspace() removes only directories named so.
_RUN_DIR_NAME = re.compile(r"^[a-z0-9._-]+-[0-9a-f]{8}$")
_RUN_DIR_ATTEMPTS = 100


def create_workspace(task_id: str, root_parent: Path, *, subvolume: bool = False) -> Path:
	"""Creates <root_parent>/<id>-<random>/workspace and returns it.

	With `subvolume`, the workspace is a btrfs subvolume (root_parent must be on btrfs).
	"""
	root_parent.mkdir(parents=True, exist_ok=True)
	tmp_root = _create_run_dir(root_parent, safe_name(task_id))
	workspace = tmp_root / "workspace"
	if subvolume:
		btrfs.create_subvolume(workspace)
	else:
		workspace.mkdir()
	return workspace


def _create_run_dir(root_parent: Path, safe_id: str) -> Path:
	for _ in range(_RUN_DIR_ATTEMPTS):
		run_dir = root_parent / f"{safe_id}-{secrets.token_hex(4)}"
		try:
			run_dir.mkdir(mode=0o700)
		except FileExistsError:
			continue
		return run_dir
	raise FileExistsError(f"no unused run directory name for {safe_id!r} under {root_parent}")


def refs_dir_for_case_manifest(case_manifest: Path) -> Path | None:
	refs_dir = case_manifest.resolve().parent / "refs"
	return refs_dir if refs_dir.is_dir() else None


def cleanup_workspace(workspace: Path | str, *, keep: bool) -> None:
	if keep:
		return

	workspace_path = Path(workspace).expanduser().resolve()
	tmp_root = workspace_path.parent

	if workspace_path.name != "workspace":
		logger.warning("refusing to clean unexpected workspace path: %s", workspace_path)
		return
	if not _RUN_DIR_NAME.match(tmp_root.name):
		logger.warning("refusing to clean unexpected temp root: %s", tmp_root)
		return

	try:
		shutil.rmtree(tmp_root)
	except FileNotFoundError:
		return
	except Exception:
		logger.exception("failed to clean workspace tree under %s", tmp_root)


# Backward-compatible aliases for old call sites during migration.
create_workspace_root = create_workspace
bundle_refs_path = refs_dir_for_case_manifest
cleanup_workspace_tree = cleanup_workspace
