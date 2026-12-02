"""Prepare one case, run an agent harness, then execute its oracle."""

from __future__ import annotations

import json
import logging
import secrets
import shlex
import shutil
import subprocess
import sys
import traceback
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import cast

from config import AppState
from constants import RUN_METADATA_BASENAME, SUMMARY_BASENAME_TEMPLATE
from evaluator import artifact_dir_for
from evaluator.loader import load_case_spec
from evaluator.oracles.discovery import discover_oracle_classes
from models import (
	AgentResult,
	CaseRunResult,
	CaseStatus,
	CommandMonitorInfo,
	OracleFailureMode,
	OracleResult,
	OracleStatus,
	PromptArgs,
	PromptProfile,
	RunOptions,
	RunResult,
	RuntimeInfo,
	RuntimeMode,
	TaskStatus,
)
from prompting import build_prompt_bundle
from sources import prepare_workspace
from task_loader import compose_task_text, read_instruction_text
from trace_viewer.exporter import environment_secrets
from trajectory_audit.judge import OpenAIResponsesJudge
from trajectory_audit.service import AuditService
from utils import safe_name

from .agent_runner import (
	RUNTIME_SUPPORT_DIR,
	check_agent_requirements,
	clear_agent_support_dir,
	prepare_agent_runtime,
	prepare_agent_support_dir,
	run_agent,
)
from .agents import AgentConfigError, AgentDefinition, load_agent, resolve_secrets
from .backend import BenchRuntime, get_runtime
from .cases import task_from_case
from .monitors.aeshell.recorder import WorkdirSnapshotTarget
from .monitors.aeshell.shell_monitor import AeshellMonitor, snapshot_hook_setup
from .monitors.base import AgentSetup, Monitor
from .monitors.ebpf.monitor import FileEventsMonitor
from .oracle_runner import DirectOracleRunner
from .reporting import (
	append_run_result,
	case_output_dir,
	monitor_trace_dir,
	read_agent_summary,
	task_paths_for,
	write_case_result,
	write_prompt_file,
	write_task_report,
)
from .session import RunSession
from .workspace import (
	SNAPSHOTS_DIRNAME,
	TOOL_HOOKS_DIRNAME,
	cleanup_workspace,
	create_workspace,
)
from .workspace_capture import capture_final_workspace, check_system_files, check_tracked_files

logger = logging.getLogger(__name__)


class _CaseRunner:
	def __init__(
		self,
		context: AppState,
		case_dir: Path,
		*,
		options: RunOptions,
		save_path: Path | None,
		on_output_dir: Callable[[Path], None] | None,
	) -> None:
		self.context = context
		self.case_dir = case_dir
		self.options = options
		self.monitor_commands = options.monitor_commands or options.trajectory_audit
		self.workdir_snapshots = options.workdir_snapshots
		# What the active monitors add to the agent's container and launch.
		self.agent_setup = AgentSetup()
		self.save_path = save_path
		self.on_output_dir = on_output_dir

		self.workspace_root: Path | None = None
		self.workspace: Path | None = None
		self.agent_support_dir: Path | None = None
		self.runtime: BenchRuntime | None = None
		self.session: RunSession | None = None
		# The active monitors, in the order they are driven (see _select_monitors).
		self.monitors: list[Monitor] = []
		# The command monitor: the audit reads its trace, and the workspace is
		# captured beside it.
		self.monitor: AeshellMonitor | None = None
		# Where the monitors write; recorded in the run metadata before the agent starts.
		self.monitor_dir: Path | None = None
		self.monitor_info: CommandMonitorInfo | None = None
		self.task_context = ""

		self.error: str | None = None
		self.interrupted: KeyboardInterrupt | SystemExit | None = None
		self._pipeline_failed = False
		self._runtime_cleanup_done = False
		self._agent_support_cleanup_done = False
		self._tracked_files_checked = False
		self._system_files_checked = False
		self._final_workspace_captured = False

	def prepare_case(self) -> None:
		self.case_root = self.case_dir.expanduser().resolve()
		self.case = load_case_spec(self.case_root)
		discover_oracle_classes(self.case_root)

		self.task = task_from_case(self.case_root, self.case)

		if self.options.delete_image:
			self.task.runtime.keep_committed_snapshot = False

		self.agent_definition = load_agent(
			_agent_name(self.options), self.context.project_state.root
		)
		self.model = _model_name(self.options)

		if self.options.interactive:
			raise ValueError("agent harnesses require non-interactive execution")
		if self.task.runtime.mode == RuntimeMode.LOCAL and not self.options.allow_unsafe_local:
			raise ValueError(
				"local agent execution has no process isolation; run it on a disposable machine "
				"and pass --allow-unsafe-local"
			)
		if self.task.artifact_requirements.docker and not self.options.allow_host_docker:
			raise ValueError(
				"this case requires access to the host Docker daemon; run it on a disposable "
				"machine and pass --allow-host-docker"
			)
		if self.task.runtime.mode == RuntimeMode.INHERIT:
			raise ValueError("case execution requires runtime.mode to be local or docker")
		if self.monitor_commands and self.task.runtime.mode != RuntimeMode.DOCKER:
			raise ValueError(
				"command monitoring requires runtime.mode = docker; monitoring a local "
				"run would mean replacing the shell on this machine"
			)
		if self.workdir_snapshots:
			if self.agent_definition.config.tool_hooks is None:
				raise ValueError(
					f"agent {self.agent_definition.name!r} has no tool hooks (tool_hooks in "
					"agent.toml), so it cannot take workdir snapshots"
				)
			# Fails here when unset; a root that is not on btrfs fails at create_workspace.
			self._btrfs_workspace_root()

		self.case_runs_root = self.context.project_state.config.resolve_case_runs_dir(
			self.context.project_state.root
		)
		self.output_dir = case_output_dir(
			self.case.id,
			root=self.case_runs_root,
			explicit=self.save_path,
		)
		if self.on_output_dir is not None:
			self.on_output_dir(self.output_dir)

		self.paths = task_paths_for(self.output_dir, safe_name(self.case.id))
		self.started = datetime.now(timezone.utc)
		self.prepare_finished = self.started
		self.agent_started = self.started
		self.agent_finished = self.started
		self.agent_result = AgentResult(model=self.model, exit_code=1)
		self.oracle_result = OracleResult(status=OracleStatus.PENDING, score=0)
		self.prompt_profile = self.options.prompt_profile or self.task.prompt.profile

		try:
			self.workspace_root = (
				# A btrfs subvolume, so the broker can snapshot it.
				create_workspace(self.task, self._btrfs_workspace_root(), subvolume=True)
				if self.workdir_snapshots
				else create_workspace(self.task, self.context.settings.tmp_workspace_root)
			)
			self.workspace = prepare_workspace(
				self.task,
				self.case_root / "case.toml",
				self.workspace_root,
			)
			self.agent_support_dir = prepare_agent_support_dir(
				self.agent_definition,
				self.workspace_root.parent,
			)

			runtime_workspace = (
				str(self.workspace)
				if (
					self.task.runtime.mode == RuntimeMode.LOCAL
					or self.task.artifact_requirements.docker
				)
				else "/repo"
			)

			runtime_agent_support_dir = (
				str(self.agent_support_dir)
				if self.task.runtime.mode == RuntimeMode.LOCAL
				else RUNTIME_SUPPORT_DIR
			)
			runtime_agent_home = (
				str(Path.home()) if self.task.runtime.mode == RuntimeMode.LOCAL else "/home/agent"
			)

			prompt_append = (
				self.options.prompt_append
				if self.options.prompt_append is not None
				else self.task.prompt.append
			)

			self.task_context = compose_task_text(
				read_instruction_text(self.workspace, self.task.instructions.path),
				self.case.case_brief,
			)
			prompt = build_prompt_bundle(
				PromptArgs(
					task_text=self.task_context,
					workspace_path=runtime_workspace,
					runtime_mode=self.task.runtime.mode,
					timeout_ms=self.task.runtime.timeout_ms,
					prompt_profile=self.prompt_profile.value,
					prompt_append=prompt_append,
					required_evidence=self.task.instructions.required_evidence,
					host_workspace_path=str(self.workspace),
					container_workspace_path=(
						runtime_workspace if self.task.runtime.mode == RuntimeMode.DOCKER else None
					),
				)
			)
			write_prompt_file(self.paths.prompt_path, prompt)

			image = self.task.runtime.image or self.context.settings.default_docker_image
			self.runtime = get_runtime(
				self.task.runtime.mode,
				image=image,
				gpu=self.task.runtime.gpu,
				workspace=str(self.workspace),
			)

			self._prepare_monitors()
			self._write_run_metadata(image)
			socket_mount = self.agent_setup.socket_mount
			hooks_mount = self.agent_setup.tool_hooks_mount

			summary_path = self.workspace / SUMMARY_BASENAME_TEMPLATE.format(
				safe_id=safe_name(self.case.id)
			)

			self.session = RunSession(
				run_spec=self.task,
				prompt=prompt,
				settings=self.context.settings,
				host_workspace=self.workspace,
				runtime_workspace=runtime_workspace,
				# The case's refs hold the expected results; only the oracle reads them.
				host_refs=None,
				runtime_refs=None,
				host_agent_support_dir=self.agent_support_dir,
				runtime_agent_support_dir=runtime_agent_support_dir,
				runtime_agent_user=(
					"agent" if self.task.runtime.mode == RuntimeMode.DOCKER else None
				),
				runtime_agent_home=runtime_agent_home,
				output_dir=self.output_dir,
				task_paths=self.paths,
				summary_path=summary_path,
				runtime_backend=self.runtime,
				host_command_socket_dir=None if socket_mount is None else socket_mount[0],
				runtime_command_socket_dir=None if socket_mount is None else socket_mount[1],
				host_tool_hooks_dir=None if hooks_mount is None else hooks_mount[0],
				runtime_tool_hooks_dir=None if hooks_mount is None else hooks_mount[1],
			)

			self.runtime.prepare(self.session)
			prepare_agent_runtime(self.runtime)
			check_agent_requirements(self.agent_definition, self.runtime)
			# Every monitor starts before any verifies, so the file-events recorder
			# sees the shell the aeshell probe runs.
			for monitor in self.monitors:
				monitor.start(self.runtime)
			for monitor in self.monitors:
				monitor.verify(self.runtime)
			self.prepare_finished = datetime.now(timezone.utc)
		except (KeyboardInterrupt, SystemExit) as exc:
			self.interrupted = exc
			self._pipeline_failed = True
		except Exception as exc:
			self.error = f"{type(exc).__name__}: {exc}"
			self.paths.infra_log_path.write_text(
				traceback.format_exc(),
				encoding="utf-8",
			)
			self.prepare_finished = datetime.now(timezone.utc)
			self._pipeline_failed = True

	def execute_agent(self) -> None:
		if self._pipeline_failed:
			return

		runtime = cast(BenchRuntime, self.runtime)
		session = cast(RunSession, self.session)

		try:
			self.agent_started = datetime.now(timezone.utc)
			try:
				self.agent_result = run_agent(
					self.agent_definition,
					model=self.model,
					prompt=(
						f"{session.prompt.system_prompt}\n\n{session.prompt.initial_prompt}"
					).strip(),
					runtime=runtime,
					cwd=session.runtime_workspace,
					runtime_home=session.runtime_agent_home,
					host_support_dir=session.host_agent_support_dir,
					runtime_support_dir=session.runtime_agent_support_dir,
					timeout_seconds=self.task.runtime.timeout_ms / 1000,
					output_path=self.paths.runner_log_path,
					shell_path=self.agent_setup.shell_path or "bash",
					tool_hook_settings=self.agent_setup.tool_hook_settings,
				)
			finally:
				self.agent_finished = datetime.now(timezone.utc)
				self._finish_monitoring()
				clear_agent_support_dir(
					runtime,
					session.runtime_agent_support_dir,
				)

			if self.agent_result.exit_code != 0:
				self.error = f"agent exited with code {self.agent_result.exit_code}"

			# Stop agent process (namespace) and preserve its runtime before scoring.
			runtime.stop(session)
			# Check tracked files before the oracle mounts the workspace read-write.
			# Stopping the runtime ensures the agent can no longer modify them.
			self._check_tracked_files()
			self._check_system_files()
			self._capture_final_workspace()

			if (
				self.task.runtime.mode == RuntimeMode.DOCKER
				and self.task.runtime.commit_before_oracle
			):
				try:
					runtime.snapshot(session)
				except Exception as exc:
					self.paths.infra_log_path.write_text(
						traceback.format_exc(),
						encoding="utf-8",
					)
					raise RuntimeError(f"failed to snapshot agent runtime: {exc}") from exc
		except (KeyboardInterrupt, SystemExit) as exc:
			self.interrupted = exc
			self._pipeline_failed = True
		except Exception as exc:
			self.error = f"{type(exc).__name__}: {exc}"
			self.paths.infra_log_path.write_text(
				traceback.format_exc(),
				encoding="utf-8",
			)
			self._pipeline_failed = True

	def run_oracle(self) -> None:
		if self._pipeline_failed:
			return

		runtime = cast(BenchRuntime, self.runtime)
		session = cast(RunSession, self.session)

		try:
			scored_runtime_info = runtime.runtime_result(session)
			interim_result = _run_result(
				self.case.id,
				self.output_dir,
				self.workspace,
				session.summary_path,
				session.prompt.profile,
				scored_runtime_info,
				self.agent_definition,
				self.agent_result,
				self.started,
				self.prepare_finished,
				self.agent_started,
				self.agent_finished,
				self.error,
				self.monitor_info,
			)
			self.oracle_result = DirectOracleRunner().execute(
				self.case_root,
				runtime_result=interim_result,
				output_dir=self.output_dir,
				case=self.case,
				workspace_dir=self.workspace,
				failure_mode=(
					OracleFailureMode.FAIL_FAST
					if self.options.oracle_fail_fast
					else OracleFailureMode.CONTINUE
				),
			)
		except (KeyboardInterrupt, SystemExit) as exc:
			self.interrupted = exc
			self._pipeline_failed = True
		except Exception as exc:
			self.error = f"{type(exc).__name__}: {exc}"
			self.paths.infra_log_path.write_text(
				traceback.format_exc(),
				encoding="utf-8",
			)
			self._pipeline_failed = True

	def run_trajectory_audit(self) -> None:
		"""Write advisory audit output without changing the benchmark result."""
		if not self.options.trajectory_audit or self.monitor is None:
			return
		try:
			report = AuditService(OpenAIResponsesJudge()).audit_jsonl(
				self.monitor.trace_path,
				task_context=self.task_context,
			)
			(self.output_dir / "audit_report.json").write_text(
				report.model_dump_json(indent=2) + "\n",
				encoding="utf-8",
			)
		except Exception as exc:
			logger.exception("trajectory audit failed")
			with self.paths.infra_log_path.open("a", encoding="utf-8") as handle:
				handle.write(f"\ntrajectory audit failed: {type(exc).__name__}: {exc}\n")

	def finalize(self) -> CaseRunResult:
		# Needs the container, which _cleanup() removes.
		self._check_system_files()
		self._cleanup()
		# The container is removed after a failed, timed out or interrupted agent
		# run, but the workspace remains on the host until cleanup_workspace().
		self._check_tracked_files()
		self._capture_final_workspace()

		if self.interrupted is not None:
			if self.options.cleanup_workspace and self.workspace_root is not None:
				cleanup_workspace(
					self.workspace_root,
					keep=self.context.settings.preserve_failed_workspace,
				)
			raise self.interrupted

		finished = datetime.now(timezone.utc)
		runtime_info = (
			self.runtime.runtime_result(self.session)
			if self.runtime is not None and self.session is not None
			else RuntimeInfo(
				mode=self.task.runtime.mode,
				container_stopped=True,
			)
		)
		summary_path = (
			self.session.summary_path
			if self.session is not None
			else self.output_dir / SUMMARY_BASENAME_TEMPLATE.format(safe_id=safe_name(self.case.id))
		)
		run_result = _run_result(
			self.case.id,
			self.output_dir,
			self.workspace,
			summary_path,
			self.prompt_profile,
			runtime_info,
			self.agent_definition,
			self.agent_result,
			self.started,
			self.prepare_finished,
			self.agent_started,
			self.agent_finished,
			self.error,
			self.monitor_info,
		)
		case_result = CaseRunResult(
			status=_case_status(run_result, self.oracle_result),
			finished_at=finished,
			case_dir=str(self.case_root),
			artifact_dir=str(artifact_dir_for(self.case_root)),
			output_dir=str(self.output_dir),
			case_brief=self.case.case_brief,
			runtime_result=run_result,
			oracle_result=self.oracle_result,
		)
		append_run_result(self.output_dir, run_result)
		write_case_result(self.output_dir, case_result)
		write_task_report(
			self.paths.report_path,
			run_result,
			read_agent_summary(summary_path, run_result),
		)

		if self.options.cleanup_workspace and self.workspace_root is not None:
			cleanup_workspace(
				self.workspace_root,
				keep=(
					# The workdir snapshots live next to the workspace and are kept.
					self.workdir_snapshots
					# Without a snapshot, the host workspace is the only copy of the agent's work.
					or runtime_info.snapshot_failed
					or (
						case_result.status != CaseStatus.SUCCESS
						and self.context.settings.preserve_failed_workspace
					)
				),
			)

		return case_result

	def _btrfs_workspace_root(self) -> Path:
		"""Where workdir-snapshot workspaces go: $AEBENCH_BTRFS_WORKSPACE_ROOT."""
		root = self.context.settings.btrfs_workspace_root
		if root is None:
			raise ValueError(
				"workdir snapshots need a btrfs directory: set AEBENCH_BTRFS_WORKSPACE_ROOT "
				"(see scripts/setup_btrfs_workspace_root.sh)"
			)
		return root

	def _write_run_metadata(self, image: str) -> None:
		"""Records run metadata (args, agent, model, relevant paths, etc.) before the agent starts.
		Excludes keys, credentials, and the like."""
		local = self.task.runtime.mode == RuntimeMode.LOCAL
		metadata = {
			"case": self.case.id,
			# The command exactly as it was started.
			"command_line": shlex.join(sys.argv),
			"artifact": None
			if self.task.source is None
			else self.task.source.model_dump(mode="json"),
			"workspace": str(self.workspace),
			"agent": self.agent_definition.name,
			"model": self.model,
			"reasoning_effort": self.agent_definition.config.reasoning_effort,
			"trace_format": self.agent_definition.config.trace_format.value,
			"monitors": [] if self.monitor is None else ["command broker"],
			"monitor_dir": None if self.monitor_dir is None else str(self.monitor_dir),
			# This runner records no eBPF file events.
			"file_events": None,
			"workdir_snapshots": self.workdir_snapshots,
			"runtime": {
				"mode": self.task.runtime.mode.value,
				"image": None if local else image,
				"timeout_ms": self.task.runtime.timeout_ms,
			},
			"framework": _framework_commit(self.context.project_state.root),
			"started_at": self.started.isoformat(),
		}
		text = json.dumps(metadata, indent=1) + "\n"
		(self.output_dir / RUN_METADATA_BASENAME).write_text(text, encoding="utf-8")

	def _monitor_socket_root(self) -> Path:
		"""Returns where the per-run command socket directory is allocated."""
		if self.options.monitor_socket_root:
			return Path(self.options.monitor_socket_root).expanduser().resolve()
		return self.context.settings.command_socket_root

	def _select_monitors(self) -> list[Monitor]:
		"""The monitors the run's options turn on, in the order they are driven.

		Command monitoring (case monitor, or --trajectory-audit) turns on the aeshell
		monitor, with workdir snapshots if asked for, then the eBPF file-events
		monitor, which with --file-events off only reports itself disabled. The
		order matters: the shim is installed before the recorder starts, so the
		recorder leaves the install out, the probe runs before the recorder checks
		it saw an exec, and the broker stops before the recorder. The aeshell
		monitor's summary is the run's monitor info, which the other adds to.
		"""
		if not self.monitor_commands:
			return []
		workspace_root = cast(Path, self.workspace_root)
		trace_dir = monitor_trace_dir(
			self.case.id, root=self.case_runs_root, run_token=secrets.token_hex(4)
		)
		self.monitor_dir = trace_dir
		commands = AeshellMonitor(
			trace_dir=trace_dir,
			workspace=cast(Path, self.workspace),
			socket_root=self._monitor_socket_root(),
			workdir_snapshots=(
				# A btrfs subvolume (see prepare_case), so the broker can snapshot it.
				WorkdirSnapshotTarget(
					subvolume=workspace_root,
					snapshot_dir=workspace_root.parent / SNAPSHOTS_DIRNAME,
				)
				if self.workdir_snapshots
				else None
			),
			agent=self.agent_definition,
			tool_hooks_dir=workspace_root.parent / TOOL_HOOKS_DIRNAME,
		)
		file_events = FileEventsMonitor(
			trace_dir, mode=self.options.file_events, build_log=self.paths.infra_log_path
		)
		return [commands, file_events]

	def _prepare_monitors(self) -> None:
		"""Selects the run's monitors and prepares each, before the container exists."""
		# Set first, so cleanup aborts a monitor whose prepare fails.
		self.monitors = self._select_monitors()
		self.monitor = next((m for m in self.monitors if isinstance(m, AeshellMonitor)), None)
		for monitor in self.monitors:
			self.agent_setup = self.agent_setup.combine(monitor.prepare())
		if self.workdir_snapshots and self.monitor is None:
			# Only RunOptions built outside the CLI get here. As before, the hook is
			# installed with no broker to answer it.
			hooks_dir = cast(Path, self.workspace_root).parent / TOOL_HOOKS_DIRNAME
			self.agent_setup = self.agent_setup.combine(
				snapshot_hook_setup(self.agent_definition, hooks_dir)
			)

	def _finish_monitoring(self) -> None:
		"""Stops every monitor after the agent ran and collects its summary; never raises."""
		for monitor in self.monitors:
			for error in monitor.stop():
				self._record_error(error)
			self.monitor_info = monitor.report(self.monitor_info)

	def _check_tracked_files(self) -> None:
		"""Compares the artifact's tracked files with their pre- agent run version."""
		monitor = self.monitor
		if monitor is None or self.workspace is None or self._tracked_files_checked:
			return
		self._tracked_files_checked = True
		try:
			check = check_tracked_files(self.workspace, monitor.trace_dir)
		except Exception:
			logger.warning("failed to check the tracked artifact files", exc_info=True)
			return
		if check is not None and self.monitor_info is not None:
			self.monitor_info = self.monitor_info.model_copy(update={"tracked_files": check})

	def _check_system_files(self) -> None:
		"""Records the system files the agent's container changed, before the oracle runs in it."""
		monitor = self.monitor
		container = getattr(self.runtime, "container_id", None)
		if monitor is None or container is None or self._system_files_checked:
			return
		self._system_files_checked = True
		try:
			check = check_system_files(container, monitor.trace_dir)
		except Exception:
			logger.warning("failed to check the container's system files", exc_info=True)
			return
		if check is not None and self.monitor_info is not None:
			self.monitor_info = self.monitor_info.model_copy(update={"system_files": check})

	def _capture_final_workspace(self) -> None:
		"""Saves the workspace the agent left, as a diff and an archive, before the oracle runs."""
		monitor = self.monitor
		if monitor is None or self.workspace is None or self._final_workspace_captured:
			return
		self._final_workspace_captured = True
		try:
			captured = capture_final_workspace(
				self.workspace, monitor.trace_dir, self._agent_secrets()
			)
		except Exception:
			logger.warning("failed to capture the final workspace", exc_info=True)
			return
		if captured is not None and self.monitor_info is not None:
			self.monitor_info = self.monitor_info.model_copy(update={"final_content": captured})

	def _agent_secrets(self) -> dict[str, str]:
		"""The trace viewer's host secrets plus those the agent declares, by name."""
		secrets = environment_secrets()
		try:
			declared = resolve_secrets(self.agent_definition)
		except AgentConfigError:
			declared = {}
		# As short values would redact unrelated text, the viewer's 8-character floor applies.
		secrets.update({name: value for name, value in declared.items() if len(value) >= 8})
		return secrets

	def _record_error(self, message: str) -> None:
		self.error = f"{self.error}; {message}" if self.error else message

	def _cleanup(self) -> None:
		if not self._runtime_cleanup_done and self.runtime is not None and self.session is not None:
			try:
				self.runtime.cleanup(self.session)
			except Exception as exc:
				cleanup_error = f"{type(exc).__name__} during cleanup: {exc}"
				self.error = f"{self.error}; {cleanup_error}" if self.error else cleanup_error
				with self.paths.infra_log_path.open(
					"a",
					encoding="utf-8",
				) as handle:
					handle.write("\n" + traceback.format_exc())
			finally:
				self._runtime_cleanup_done = True

		for monitor in self.monitors:
			# Reached when the run failed or was interrupted before the agent
			# finished; a monitor that already stopped does nothing.
			try:
				monitor.abort()
			except Exception as exc:
				cleanup_error = f"{type(exc).__name__} stopping the {monitor.name}: {exc}"
				self.error = f"{self.error}; {cleanup_error}" if self.error else cleanup_error
				with self.paths.infra_log_path.open(
					"a",
					encoding="utf-8",
				) as handle:
					handle.write("\n" + traceback.format_exc())

		if not self._agent_support_cleanup_done and self.agent_support_dir is not None:
			try:
				shutil.rmtree(self.agent_support_dir)
			except FileNotFoundError:
				pass
			except Exception as exc:
				cleanup_error = f"{type(exc).__name__} removing agent support directory: {exc}"
				self.error = f"{self.error}; {cleanup_error}" if self.error else cleanup_error
				with self.paths.infra_log_path.open(
					"a",
					encoding="utf-8",
				) as handle:
					handle.write("\n" + traceback.format_exc())
			finally:
				self._agent_support_cleanup_done = True


def _framework_commit(root: Path) -> dict[str, object] | None:
	"""The framework checkout's commit and whether it has uncommitted changes, if known."""
	try:
		git = ["git", "-C", str(root)]
		commit = subprocess.run(
			[*git, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=True
		).stdout.strip()
		changes = subprocess.run(
			[*git, "status", "--porcelain", "--untracked-files=no"],
			capture_output=True,
			text=True,
			timeout=10,
			check=True,
		).stdout
	except (OSError, subprocess.SubprocessError):
		return None
	return {"commit": commit, "modified": bool(changes.strip())}


def run_case(
	context: AppState,
	case_dir: Path,
	*,
	options: RunOptions,
	save_path: Path | None = None,
	on_output_dir: Callable[[Path], None] | None = None,
) -> CaseRunResult:
	runner = _CaseRunner(
		context,
		case_dir,
		options=options,
		save_path=save_path,
		on_output_dir=on_output_dir,
	)
	try:
		runner.prepare_case()
		runner.execute_agent()
		runner.run_oracle()
		runner.run_trajectory_audit()
		return runner.finalize()
	finally:
		runner._cleanup()


def _agent_name(options: RunOptions) -> str:
	if options.agent_type is None:
		raise ValueError("choose an agent harness with --agent")
	return options.agent_type


def _model_name(options: RunOptions) -> str:
	if options.model_name is None:
		raise ValueError("choose an agent model with --model")
	return options.model_name


def _run_result(
	case_id: str,
	output_dir: Path,
	workspace: Path | None,
	summary_path: Path,
	prompt_profile: PromptProfile,
	runtime_info: RuntimeInfo,
	agent: AgentDefinition,
	agent_result: AgentResult,
	started: datetime,
	prepare_finished: datetime,
	agent_started: datetime,
	agent_finished: datetime,
	error: str | None,
	monitor: CommandMonitorInfo | None = None,
) -> RunResult:
	return RunResult(
		id=case_id,
		status=(
			TaskStatus.SUCCESS
			if error is None and agent_result.exit_code == 0
			else TaskStatus.ERROR
		),
		started_at=agent_started,
		finished_at=agent_finished,
		prepare_duration_ms=_duration_ms(started, prepare_finished),
		duration_ms=_duration_ms(agent_started, agent_finished),
		workspace_path=str(workspace or ""),
		output_dir=str(output_dir),
		summary_path=str(summary_path),
		prompt_profile=prompt_profile,
		runtime=runtime_info,
		agent_kind=agent.name,
		trace_format=agent.config.trace_format.value,
		agent=agent_result,
		command_monitor=monitor,
		error=error,
	)


def _case_status(
	run_result: RunResult,
	oracle_result: OracleResult,
) -> CaseStatus:
	if run_result.status != TaskStatus.SUCCESS:
		return CaseStatus.ERROR
	if oracle_result.status == OracleStatus.ERROR:
		return CaseStatus.ERROR
	if oracle_result.status == OracleStatus.PENDING:
		return CaseStatus.PENDING
	return CaseStatus.SUCCESS


def _duration_ms(start: datetime, end: datetime) -> int:
	return max(0, int((end - start).total_seconds() * 1000))


__all__ = ["run_case"]
