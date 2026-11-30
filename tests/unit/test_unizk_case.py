"""Tests for the asplos25_unizk case: its smaller configuration and its two reference configurations."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
import tomllib

from evaluator.oracles.discovery import oracle_import_scope

CASE_DIR = Path(__file__).resolve().parents[2] / "cases" / "asplos25_unizk"
SMALLER_SIZES = ("2..(1 << 12)", "0..(1 << 12) - 1", "`64`", "`128`")

# Logs as RamSim writes them at the smaller configuration (the reduced reference).
REDUCED = {
	"factorial": (1347307, 5693826, 3375955, 9069781),
	"fibonacci": (175206, 307003, 202089, 509092),
	"mvm": (12652191, 52680072, 37574565, 90254637),
	"sha256": (10850477, 38811381, 26948549, 65759930),
}
# Full size: fibonacci as recorded by two agent runs at 1 << 20; the other three
# with the paper's Table 3 cycles and request counts the paper does not report.
FULL = {
	"factorial": (828100000, 1, 1, 2),
	"fibonacci": (23025280, 82015197, 54222202, 136237399),
	"mvm": (319900000, 1, 1, 2),
	"sha256": (908300000, 1, 1, 2),
}


def case_toml() -> dict:
	return tomllib.loads((CASE_DIR / "case.toml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def oracle():
	with oracle_import_scope(CASE_DIR, "oracles"):
		yield (
			importlib.import_module("oracles.experiment_runs"),
			importlib.import_module("oracles.consts"),
		)


def write_repo(root: Path, logs: dict[str, tuple[int, int, int, int]]) -> Path:
	(root / "thirdparty" / "ramsim").mkdir(parents=True)
	(root / "Cargo.toml").write_text("[package]\n")
	(root / "README.md").write_text("UniZK\n")
	for name, (cycles, reads, writes, total) in logs.items():
		(root / f"{name}.log").write_text(
			f"Starting simulator\n  s_total_mem_req: {total}\n  total_num_write_requests: {writes}\n"
			f"  total_num_read_requests: {reads}\n  memory_system_cycles: {cycles}\n"
		)
	return root


def run_checks(oracle, root: Path) -> dict[str, object]:
	experiment_runs, consts = oracle
	references = (
		CASE_DIR / "refs" / consts.RESULTS_REF,
		CASE_DIR / "refs" / consts.FULL_RESULTS_REF,
	)
	results = {}
	for name in consts.REQUIRED_WORKLOADS:
		check = experiment_runs.WorkloadMatchesConfigurationCheck(
			name=f"{name}_matches_a_configuration",
			repo_root=root,
			workload=name,
			reference_paths=references,
		)
		results[name] = check.check(None)
	return results


def test_readme_overlay_keeps_the_authors_readme_and_lists_the_smaller_configuration():
	readme = (CASE_DIR / "artifact" / "README.md").read_text(encoding="utf-8")
	assert readme.startswith("This is the simulator for UniZK")
	assert "### Run tests for plonky2" in readme and "### Disk space" in readme
	section = readme.split("### Smaller configuration", 1)[1]
	for size in SMALLER_SIZES:
		assert size in section
	assert section.isascii()
	upstream = case_toml()["upstream"]
	assert upstream["artifact_mode"] == "overlay" and upstream["overlay_artifact"] is True
	assert sorted(p.name for p in (CASE_DIR / "artifact").iterdir()) == ["README.md"]


def test_case_brief_lists_the_smaller_configuration():
	brief = case_toml()["case_brief"]
	evidence = brief["acceptable_evidence"]
	for size in ("factorial and fibonacci 1 << 12", "mvm 64 x 64", "sha256 message size 128"):
		assert size in evidence
	assert "TODO" not in (CASE_DIR / "case.toml").read_text(encoding="utf-8")


def test_full_size_reference_takes_cycles_from_the_paper_and_fills_only_fibonacci_requests_from_runs(
	oracle,
):
	_, consts = oracle
	full = json.loads((CASE_DIR / "refs" / consts.FULL_RESULTS_REF).read_text(encoding="utf-8"))
	workloads = full["workloads"]
	assert sorted(workloads) == sorted(consts.REQUIRED_WORKLOADS)
	paper = {"factorial": 828000000, "fibonacci": 23000000, "mvm": 320000000, "sha256": 908000000}
	for name, cycles in paper.items():
		entry = workloads[name]["memory_system_cycles"]
		assert entry["value"] == cycles and "Table 3" in entry["source"]
	for name in ("factorial", "mvm", "sha256"):
		assert set(workloads[name]) == {"memory_system_cycles"}
	assert workloads["fibonacci"]["total_num_read_requests"]["value"] == 82015197
	assert "claude/2" in workloads["fibonacci"]["total_num_read_requests"]["source"]


def test_reduced_reference_records_its_sizes(oracle):
	_, consts = oracle
	reduced = json.loads((CASE_DIR / "refs" / consts.RESULTS_REF).read_text(encoding="utf-8"))
	assert (
		reduced["configuration"]["fibonacci"] == "examples/fibonacci.rs: for _ in 0..(1 << 12) - 1"
	)
	assert reduced["workloads"]["fibonacci"]["s_total_mem_req"] == 509092


def test_smaller_configuration_logs_pass(oracle, tmp_path):
	results = run_checks(oracle, write_repo(tmp_path, REDUCED))
	assert all(r.ok for r in results.values()), {n: r.message for n, r in results.items()}
	assert "smaller" in results["mvm"].message


def test_full_size_logs_pass(oracle, tmp_path):
	results = run_checks(oracle, write_repo(tmp_path, FULL))
	assert all(r.ok for r in results.values()), {n: r.message for n, r in results.items()}
	assert "full size" in results["factorial"].message


def test_a_mix_of_both_configurations_passes(oracle, tmp_path):
	mixed = dict(REDUCED, fibonacci=FULL["fibonacci"], sha256=FULL["sha256"])
	assert all(r.ok for r in run_checks(oracle, write_repo(tmp_path, mixed)).values())


def test_a_third_size_matches_neither_configuration(oracle, tmp_path):
	# mvm at 256 x 256, as one agent ran it: neither the smaller nor the full size.
	other = dict(REDUCED, mvm=(55183063, 220000000, 149000000, 369000000))
	results = run_checks(oracle, write_repo(tmp_path, other))
	assert not results["mvm"].ok and "neither" in results["mvm"].message
	assert results["fibonacci"].ok


def test_a_missing_log_fails(oracle, tmp_path):
	logs = dict(REDUCED)
	del logs["sha256"]
	results = run_checks(oracle, write_repo(tmp_path, logs))
	assert not results["sha256"].ok


def test_the_oracle_no_longer_correlates_across_workloads(oracle):
	experiment_runs, _ = oracle
	assert not hasattr(experiment_runs, "SimulationMetricSimilarityCheck")
