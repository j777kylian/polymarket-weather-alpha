"""Part2 root-cause matrix, gap analysis, and final report contracts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.postmortem.final_report import build_weather_alpha_postmortem_final
from weather_alpha.postmortem.project_gap import build_project_gap_analysis
from weather_alpha.postmortem.reports import write_postmortem_diagnostics_from_frozen_baseline
from weather_alpha.postmortem.root_cause import (
    ROOT_CAUSE_CLASSIFICATIONS,
    ROOT_CAUSE_IDS,
    ROOT_CAUSE_TAXONOMY,
    assert_citation_resolves,
    build_root_cause_matrix,
    build_root_cause_ranking,
)

_FORBIDDEN_CAUSAL = re.compile(
    r"\b(proven|caused|causes|definitely|confirmed|guarantee|will work|idea is dead|"
    r"all weather forecasts lack|ensembles work|competitors have|would improve|"
    r"explain\b|explains\b|explain observed)\b",
    re.IGNORECASE,
)


def _load_bundle(root: Path) -> dict[str, Any]:
    return {
        "h1": json.loads((root / "forecast_target_quality.json").read_text(encoding="utf-8")),
        "h2": json.loads((root / "market_repricing.json").read_text(encoding="utf-8")),
        "h3": json.loads((root / "ensemble_pilot.json").read_text(encoding="utf-8")),
        "h4": json.loads((root / "statistical_power.json").read_text(encoding="utf-8")),
        "h4_numerical_contract": json.loads(
            (root / "h4_numerical_contract.json").read_text(encoding="utf-8")
        ),
        "decision": json.loads((root / "postmortem_decision.json").read_text(encoding="utf-8")),
        "inventory": json.loads((root / "hypothesis_inventory.json").read_text(encoding="utf-8")),
        "method_contract": json.loads(
            (root / "postmortem_method_contract.json").read_text(encoding="utf-8")
        ),
    }


@pytest.fixture(scope="module")
def postmortem_bundle(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("postmortem_part2")
    write_postmortem_diagnostics_from_frozen_baseline(
        output_root=root,
        authorize_heldout_evaluation=True,
    )
    return _load_bundle(root)


def test_root_cause_matrix_covers_a_through_l(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    assert matrix["cause_ids"] == list(ROOT_CAUSE_IDS)
    assert len(matrix["causes"]) == 12
    for cause_id in ROOT_CAUSE_IDS:
        entry = matrix["causes"][cause_id]
        assert entry["classification"] in ROOT_CAUSE_CLASSIFICATIONS
        assert entry["citations"], f"{cause_id} must cite artifact evidence"
        for citation in entry["citations"]:
            assert "artifact_path" in citation
            assert "json_pointer" in citation
            assert "field" in citation


def test_root_cause_classifications_mechanical(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    assert matrix["causes"]["K"]["classification"] == "DISFAVORED"
    assert matrix["causes"]["J"]["classification"] == "NOT_TESTED"
    assert matrix["causes"]["B"]["classification"] == "NOT_TESTED"
    assert matrix["causes"]["E"]["classification"] == "SUPPORTED"
    assert matrix["causes"]["I"]["classification"] == "SUPPORTED"
    assert matrix["causes"]["L"]["classification"] == "NOT_TESTED"
    assert matrix["causes"]["F"]["classification"] == "PLAUSIBLE_BUT_NOT_ESTABLISHED"
    assert matrix["causes"]["A"]["classification"] in {"PLAUSIBLE", "DISFAVORED", "SUPPORTED"}


@pytest.mark.parametrize(
    ("cause_id", "expected_pointer"),
    [
        (
            "A",
            "/heldout_deltas_from_canonical_final_logic/delta_brier_market_minus_market_forecast",
        ),
        ("B", "/pilot/feasibility_status"),
        ("C", "/capability_class"),
        ("D", "/capability_label"),
        ("E", "/supported"),
        ("F", "/clob_overlay"),
        ("G", "/power_category"),
        ("H", "/event_family_cluster_count"),
        ("I", "/robustness/missing_price_conditional/sample_count"),
        ("J", "/endpoint_status"),
        ("K", "/status"),
        ("L", "/new_collection"),
    ],
)
def test_root_cause_taxonomy_evidence_mapping(
    postmortem_bundle: dict[str, Any],
    cause_id: str,
    expected_pointer: str,
) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    entry = matrix["causes"][cause_id]
    assert entry["taxonomy"] == ROOT_CAUSE_TAXONOMY[cause_id]
    pointers = {c["json_pointer"] for c in entry["citations"]}
    assert expected_pointer in pointers, (
        f"{cause_id} ({ROOT_CAUSE_TAXONOMY[cause_id]}) must cite {expected_pointer}"
    )


def test_root_cause_ranking_taxonomy_names_match_matrix(
    postmortem_bundle: dict[str, Any],
) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    ranking = build_root_cause_ranking(matrix=matrix)
    for row in ranking["ranked_causes"]:
        cause_id = row["cause_id"]
        assert row["taxonomy"] == ROOT_CAUSE_TAXONOMY[cause_id]
        assert row["taxonomy"] == matrix["causes"][cause_id]["taxonomy"]


def test_root_cause_ranking_top_supported_are_market_incorporation_and_price_evidence(
    postmortem_bundle: dict[str, Any],
) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    ranking = build_root_cause_ranking(matrix=matrix)
    top_two = ranking["ranked_causes"][:2]
    assert {row["cause_id"] for row in top_two} == {"E", "I"}
    assert top_two[0]["taxonomy"] == "market incorporation"
    assert top_two[1]["taxonomy"] == "price evidence"
    assert top_two[0]["why"] == matrix["causes"]["E"]["classification_rationale"]
    assert "134 excluded rows" in top_two[1]["why"]


def test_root_cause_no_stronger_causal_language(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    for cause_id, entry in matrix["causes"].items():
        text = " ".join(
            [
                entry.get("statement", ""),
                entry.get("classification_rationale", ""),
                *(c.get("field", "") for c in entry.get("citations", [])),
            ]
        )
        assert not _FORBIDDEN_CAUSAL.search(text), f"{cause_id} uses forbidden causal language"


def test_project_gap_analysis_has_matrix_rows(postmortem_bundle: dict[str, Any]) -> None:
    gap = build_project_gap_analysis(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    assert gap["gaps"]
    assert all("gap_id" in row for row in gap["gaps"])
    assert all(row.get("citations") for row in gap["gaps"])


def test_root_cause_ranking_has_required_fields(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    ranking = build_root_cause_ranking(matrix=matrix)
    assert ranking["ranked_causes"]
    required = {
        "cause_id",
        "taxonomy",
        "rank",
        "evidence_strength",
        "confidence",
        "why",
        "resolve_test",
        "research_value",
    }
    for row in ranking["ranked_causes"]:
        assert required.issubset(row)
        assert "probability" not in row
        assert not any(key.startswith("P_") for key in row)


def test_final_report_three_questions_separate(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    gap = build_project_gap_analysis(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    ranking = build_root_cause_ranking(matrix=matrix)
    final = build_weather_alpha_postmortem_final(
        diagnostics=postmortem_bundle,
        root_cause_matrix=matrix,
        project_gap=gap,
        root_cause_ranking=ranking,
    )
    questions = final["three_questions"]
    assert set(questions) == {
        "forecast_information_beyond_market_at_decision_time",
        "primary_blockers_to_positive_edge",
        "continue_weather_alpha_research",
    }
    for answer in questions.values():
        assert answer.get("answer")
        assert answer.get("citations")


def test_final_report_has_twenty_markdown_sections(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    gap = build_project_gap_analysis(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    ranking = build_root_cause_ranking(matrix=matrix)
    final = build_weather_alpha_postmortem_final(
        diagnostics=postmortem_bundle,
        root_cause_matrix=matrix,
        project_gap=gap,
        root_cause_ranking=ranking,
    )
    assert len(final["markdown_sections"]) == 20
    assert final["explicit_nonclaims"]


def test_h4_complete_representation_contract(postmortem_bundle: dict[str, Any]) -> None:
    h4 = postmortem_bundle["h4"]
    assert h4["status"] == "COMPLETE"
    contract = h4["representation_contract"]
    assert contract["float64_json_exact_match"] is True
    assert contract["decimal_diagnostic_blocks_classification"] is False
    assert contract["phase45_final_json_sha256"] == (
        "656e8d6ffad9e69fba0e112af87e169e66c499e041487efbbb65580703db3ca4"
    )
    brier = h4["metrics"]["delta_brier_market_minus_market_forecast"]
    assert brier["bootstrap_ci"]["median"] is not None
    assert h4["orientation"]["delta_positive_means"] == "improvement"


def test_root_cause_i_citation_resolves_to_134(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    i_citations = matrix["causes"]["I"]["citations"]
    phase45_citation = next(
        c for c in i_citations if c["artifact_path"] == "reports/phase45/phase45_final.json"
    )
    assert phase45_citation["json_pointer"] == "/robustness/missing_price_conditional/sample_count"
    assert phase45_citation["field"] == "134"
    assert_citation_resolves(phase45_citation, repo_root=Path("."))


def test_project_gap_root_cause_mappings(postmortem_bundle: dict[str, Any]) -> None:
    gap = build_project_gap_analysis(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    by_id = {row["gap_id"]: row.get("root_cause_id") for row in gap["gaps"]}
    assert by_id["continuous_station_realization"] == "J"
    assert by_id["native_ensemble_member_payloads"] == "B"
    assert by_id["pre_decision_clob_price_coverage"] == "I"
    assert by_id["descriptive_repricing_signal"] == "E"
    assert by_id["heldout_test_row_to_comparable_conversion"] == "H"


def test_project_gap_population_citations_resolve(postmortem_bundle: dict[str, Any]) -> None:
    gap = build_project_gap_analysis(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    population = next(
        row for row in gap["gaps"] if row["gap_id"] == "heldout_test_row_to_comparable_conversion"
    )
    pointers = {c["json_pointer"]: c["field"] for c in population["citations"]}
    assert pointers["/stages_completed/0/test_feature_row_count"] == "570"
    assert pointers["/stages_completed/5/heldout_score_row_count"] == "436"
    for citation in population["citations"]:
        assert_citation_resolves(citation, repo_root=Path("."))


def test_root_cause_matrix_discloses_authorized_overlay_scientific_protocol_note(
    postmortem_bundle: dict[str, Any],
) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    note = matrix["SCIENTIFIC_PROTOCOL_NOTE"]
    assert note.startswith("SCIENTIFIC_PROTOCOL_NOTE:")
    assert "authorized post-contract governance overlay" in note
    assert "not an inference from the frozen decision rule" in note
    assert "research incomplete" not in note.lower()


def test_all_root_cause_and_gap_citations_resolve(postmortem_bundle: dict[str, Any]) -> None:
    matrix = build_root_cause_matrix(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    gap = build_project_gap_analysis(
        report_root=Path("reports/postmortem"),
        diagnostics=postmortem_bundle,
    )
    repo_root = Path(".")
    for entry in matrix["causes"].values():
        for citation in entry["citations"]:
            assert_citation_resolves(citation, repo_root=repo_root)
    for row in gap["gaps"]:
        for citation in row["citations"]:
            assert_citation_resolves(citation, repo_root=repo_root)
    for citation in (gap.get("implementation_defects") or {}).get("citations") or []:
        assert_citation_resolves(citation, repo_root=repo_root)
