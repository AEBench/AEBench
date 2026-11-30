"""What the agent image contains from the AEBench checkout, and the paths it names."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from runtime.monitoring import _INSTALL_SHIM, REAL_SHELL_PATH, SHIM_IMAGE_PATH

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


def test_the_agent_image_copies_nothing_from_the_aebench_checkout() -> None:
	# The final stage once copied pyproject.toml and uv.lock for a dependency
	# sync nothing used; any file from the checkout can name the benchmark.
	assert _image_context_sources() == []


def test_the_agent_image_has_no_benchmark_named_paths() -> None:
	instructions = "\n".join(_final_stage(_instructions(_DOCKERFILE.read_text(encoding="utf-8"))))

	assert not re.findall(r"/[\w./-]*(?:aebench|artevalbench)[\w./-]*", instructions, re.IGNORECASE)
	assert not re.search(r"^WORKDIR\s+/opt/", instructions, re.MULTILINE)


def test_the_shell_shim_paths_do_not_name_the_benchmark() -> None:
	main_rs = (_DOCKERFILE.parent / "src/runtime/shim/src/main.rs").read_text(encoding="utf-8")
	default = re.search(r'const DEFAULT_REAL_SHELL: &str = "([^"]+)";', main_rs)

	for path in (SHIM_IMAGE_PATH, REAL_SHELL_PATH):
		assert "aebench" not in path.lower()
	assert default is not None and default.group(1) == REAL_SHELL_PATH
	assert "aebench" not in _INSTALL_SHIM.lower()


def test_agent_scripts_copied_into_runs_do_not_name_the_benchmark() -> None:
	# agent.sh is copied into every run and install.sh into the image build;
	# environment variable names are a separate question.
	agents = _DOCKERFILE.parent / "agents"
	for script in sorted([*agents.glob("*/agent.sh"), *agents.glob("*/install.sh")]):
		text = re.sub(r"\bAEBENCH_\w+", "", script.read_text(encoding="utf-8"))
		assert "aebench" not in text.lower(), script


def test_the_agent_image_does_not_create_a_readme_for_the_dependency_sync() -> None:
	# A README written by a RUN step (to satisfy pyproject's readme field) would
	# leave AEBench's description in a layer just as a COPY would.
	text = _DOCKERFILE.read_text(encoding="utf-8")

	assert not re.search(r"README", "\n".join(_final_stage(_instructions(text))))
