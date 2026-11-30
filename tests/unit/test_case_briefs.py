"""Case briefs state the paper's claim, the outputs and their variation, never the grader."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

if sys.version_info >= (3, 11):
	import tomllib
else:  # pragma: no cover
	import tomli as tomllib

CASES_DIR = Path(__file__).resolve().parents[2] / "cases"
CASE_TOMLS = sorted(CASES_DIR.glob("*/case.toml"))
BRIEF_FIELDS = ("core_claim", "acceptable_evidence", "allowed_tolerance")

# Phrases that name the grader, state a pass condition, or direct the agent's behavior.
FORBIDDEN = {
	"oracle": r"\boracles?\b",
	"reference value(s)": r"\breference values?\b",
	"the reference": r"\bthe reference\b",
	"ground truth": r"\bground[- ]truth\b",
	"grader": r"\bgraders?\b",
	"Pearson": r"\bpearson\b",
	"plus-minus sign": "\N{PLUS-MINUS SIGN}",
	">=": r">=",
	"<=": r"<=",
	"at least": r"\bat least\b",
	"at most": r"\bat most\b",
	"threshold": r"\bthresholds?\b",
	"tolerance": r"\btolerances?\b",
	"do not": r"\bdo not\b",
	"don't": r"\bdon't\b",
	"must": r"\bmust\b",
}

# Exact phrases allowed only in the named field.
ALLOWED_PHRASES = {
	# The paper's own claim.
	("eurosys24_decarbonization_potential", "core_claim"): ("at least as much carbon",),
	# Briefs the 2026-11-30 rewrite left unchanged; revisit when they are rewritten.
	("sosp23_acto", "core_claim"): (
		"reproduce the reference output tables",
		"test-oracle behavior",
	),
	("eurosys25_depsurf", "allowed_tolerance"): (
		"Each table must agree with the intermediate data from the same run.",
	),
	("eurosys25_wali", "allowed_tolerance"): ("each complete finite result matrix must show",),
}


def _violations(case_id: str, field: str, text: str) -> list[str]:
	for phrase in ALLOWED_PHRASES.get((case_id, field), ()):
		text = text.replace(phrase, "")
	return [
		name for name, pattern in FORBIDDEN.items() if re.search(pattern, text, flags=re.IGNORECASE)
	]


def test_cases_are_present() -> None:
	assert CASE_TOMLS


@pytest.mark.parametrize("case_toml", CASE_TOMLS, ids=lambda path: path.parent.name)
def test_case_brief_does_not_describe_the_grader(case_toml: Path) -> None:
	case_id = case_toml.parent.name
	brief = tomllib.loads(case_toml.read_text(encoding="utf-8"))["case_brief"]
	found = {
		field: hits for field in BRIEF_FIELDS if (hits := _violations(case_id, field, brief[field]))
	}
	assert not found, f"{case_id} case_brief names the grader or a pass condition: {found}"


def test_allowed_phrase_is_removed_only_in_its_own_field() -> None:
	claim = "unlimited migration saves at least as much carbon as one migration"
	assert _violations("eurosys24_decarbonization_potential", "core_claim", claim) == []
	assert _violations("eurosys24_decarbonization_potential", "acceptable_evidence", claim) == [
		"at least"
	]
	assert _violations("asplos24_gaia", "core_claim", claim) == ["at least"]
	assert _violations(
		"eurosys24_decarbonization_potential", "core_claim", claim + " by at least 5%"
	) == ["at least"]
