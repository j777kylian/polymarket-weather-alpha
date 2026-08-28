"""Postmortem report writers: path safety and two-root determinism."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots
from weather_alpha.postmortem.reports import write_postmortem_diagnostics_from_frozen_baseline


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def test_postmortem_reports_two_roots_deterministic_and_path_safe(tmp_path: Path) -> None:
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    write_postmortem_diagnostics_from_frozen_baseline(
        output_root=root_a,
        authorize_heldout_evaluation=True,
    )
    write_postmortem_diagnostics_from_frozen_baseline(
        output_root=root_b,
        authorize_heldout_evaluation=True,
    )
    files_a = sorted(p.relative_to(root_a).as_posix() for p in root_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(root_b).as_posix() for p in root_b.rglob("*") if p.is_file())
    assert files_a == files_b
    assert _fingerprint(root_a) == _fingerprint(root_b)
    required = {
        "forecast_target_quality.json",
        "forecast_target_quality.md",
        "market_repricing.json",
        "market_repricing.md",
        "ensemble_pilot.json",
        "ensemble_pilot.md",
        "statistical_power.json",
        "statistical_power.md",
        "hypothesis_inventory.json",
        "postmortem_decision.json",
        "postmortem_decision.md",
        "postmortem_method_contract.json",
        "h4_numerical_contract.json",
        "root_cause_matrix.json",
        "project_gap_analysis.json",
        "project_gap_analysis.md",
        "root_cause_ranking.json",
        "weather_alpha_postmortem_final.json",
        "weather_alpha_postmortem_final.md",
        "tables/root_cause_matrix.csv",
        "tables/project_gap_matrix.csv",
        "snapshots/h2_outcome_free_projection.json",
        "snapshots/h4_comparable_score_snapshot.json",
        "snapshots/snapshot_materialization_report.json",
    }
    assert required.issubset(set(files_a))
    for rel in files_a:
        text = (root_a / rel).read_text(encoding="utf-8")
        assert_text_has_no_machine_roots(text)
        if rel.endswith(".json"):
            json.loads(text)
