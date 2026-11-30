"""What the agent image copies from the AEBench checkout."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

_DOCKERFILE = Path(__file__).parents[2] / "Dockerfile"


def _instructions(text: str) -> list[str]:
	"""The Dockerfile's instructions, with continuation lines joined and comments dropped."""
	instructions: list[str] = []
	current = ""
	for line in text.splitlines():
		stripped = line.strip()
		if not current and (not stripped or stripped.startswith("#")):
			continue
		if stripped.endswith("\\"):
			current += stripped[:-1] + " "
			continue
		instructions.append(current + stripped)
		current = ""
	if current:
		instructions.append(current)
	return instructions


def _final_stage(instructions: list[str]) -> list[str]:
	starts = [i for i, inst in enumerate(instructions) if inst.upper().startswith("FROM ")]
	return instructions[starts[-1] :]


def _context_sources(instruction: str) -> list[str]:
	"""Build-context paths a COPY or ADD instruction copies, or [] for other instructions."""
	words = shlex.split(instruction)
	if words[0].upper() not in {"COPY", "ADD"}:
		return []
	args = words[1:]
	if any(arg.startswith("--from=") for arg in args):
		return []
	paths = [arg for arg in args if not arg.startswith("--")]
	return paths[:-1]


def _image_context_sources() -> list[str]:
	instructions = _final_stage(_instructions(_DOCKERFILE.read_text(encoding="utf-8")))
	return [source for inst in instructions for source in _context_sources(inst)]


def test_the_agent_image_copies_no_aebench_readme_or_docs() -> None:
	sources = _image_context_sources()

	assert "pyproject.toml" in sources and "uv.lock" in sources
	assert not [
		source
		for source in sources
		if source.lower().endswith(".md") or source.rstrip("/") in {"docs", "cases", "README"}
	]


def test_the_agent_image_does_not_create_a_readme_for_the_dependency_sync() -> None:
	# A README written by a RUN step (to satisfy pyproject's readme field) would
	# leave AEBench's description in a layer just as a COPY would.
	text = _DOCKERFILE.read_text(encoding="utf-8")

	assert not re.search(r"README", "\n".join(_final_stage(_instructions(text))))
