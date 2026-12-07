"""The interface the case runner drives every monitor through.

The case runner calls each step on every active monitor, in list order, before
the next step: prepare (before the container exists), start (once it does),
verify (before the agent runs), then stop once the agent exits, capture once the
agent's container is stopped, and report, or abort if the run fails before the
agent exits. A monitor records into the run's monitor directory and never reads
another monitor's files.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, fields, replace
from pathlib import Path

from models import CommandMonitorInfo

from ..backend import BenchRuntime


@dataclass(frozen=True, slots=True)
class AgentSetup:
	"""What monitors add to the agent's container and launch; None adds nothing."""

	# (host directory, runtime path), each mounted read-only into the container.
	socket_mount: tuple[Path, str] | None = None
	tool_hooks_mount: tuple[Path, str] | None = None
	# The shell AEBench starts the agent with, and the agent's tool hook settings.
	shell_path: str | None = None
	tool_hook_settings: str | None = None

	def combine(self, other: AgentSetup) -> AgentSetup:
		"""Both setups' additions; two monitors may not add the same one."""
		added = {field.name: getattr(other, field.name) for field in fields(other)}
		added = {name: value for name, value in added.items() if value is not None}
		for name in added:
			if getattr(self, name) is not None:
				raise ValueError(f"two monitors set the agent's {name}")
		return replace(self, **added)


class Monitor(ABC):
	"""Records what the agent does during one run."""

	# What the run's error messages call it.
	name: str

	@abstractmethod
	def prepare(self) -> AgentSetup:
		"""Before the container exists. Raising fails the run."""

	@abstractmethod
	def start(self, runtime: BenchRuntime) -> None:
		"""Once the container exists, before any monitor verifies. Raising fails the run."""

	@abstractmethod
	def verify(self, runtime: BenchRuntime) -> None:
		"""After every monitor started, before the agent runs. Raising fails the run."""

	@abstractmethod
	def stop(self) -> list[str]:
		"""After the agent exits, from a finally block: never raises.

		Returns the errors that make the run incomplete.
		"""

	@abstractmethod
	def capture(self, runtime: BenchRuntime | None) -> None:
		"""Once the agent's container is stopped, before it is snapshotted or
		removed: never raises.

		Also reached when the run failed, then possibly without stop(); `runtime`
		is None if the run failed before the container was created.
		"""

	@abstractmethod
	def abort(self) -> None:
		"""The run failed or was interrupted before stop(); releases what is left.

		Idempotent, and does nothing after stop(). Raising records an error.
		"""

	@abstractmethod
	def report(self, info: CommandMonitorInfo | None) -> CommandMonitorInfo | None:
		"""After stop() and capture(): `info` with this monitor's summary added."""
