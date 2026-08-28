"""Postmortem snapshot materializer stage guards and binding."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from weather_alpha.phase45.rows import (
    Phase45HeldoutCorpus,
    build_phase45_heldout_rows_from_frozen_baseline,
)
from weather_alpha.postmortem.snapshot_materializer import (
    _STAGE_H2_SNAPSHOT,
    _STAGE_H4_LABELS,
    MaterializationStageGuard,
    _bind_heldout_rows_after_h2,
    assert_frozen_selected_policy_from_phase45_artifact,
    assert_phase45_aggregate_artifact_binding,
    materialize_postmortem_source_snapshots,
)


def test_materialization_stage_guard_enforces_order() -> None:
    guard = MaterializationStageGuard()
    with pytest.raises(ValueError, match="stage order"):
        guard.complete(_STAGE_H4_LABELS)


def test_materialization_guard_blocks_h4_before_h2() -> None:
    guard = MaterializationStageGuard()
    with pytest.raises(ValueError, match="H4 label binding refused before H2"):
        guard.assert_before_h4_labels(_STAGE_H4_LABELS)


def test_heldout_label_binding_refused_before_h2_snapshot() -> None:
    guard = MaterializationStageGuard()
    with pytest.raises(ValueError, match="held-out TEST settlement label binding refused"):
        _bind_heldout_rows_after_h2(correction_namespace=None, guard=guard)


def test_materialize_raises_if_heldout_builder_called_before_h2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    original = build_phase45_heldout_rows_from_frozen_baseline

    def _spy_heldout(
        *,
        correction_namespace: Path | None = None,
        authorize_heldout_evaluation: bool = False,
    ) -> Phase45HeldoutCorpus:
        calls.append("heldout")
        return original(
            correction_namespace=correction_namespace,
            authorize_heldout_evaluation=authorize_heldout_evaluation,
        )

    monkeypatch.setattr(
        "weather_alpha.postmortem.snapshot_materializer.build_phase45_heldout_rows_from_frozen_baseline",
        _spy_heldout,
    )

    bundle = materialize_postmortem_source_snapshots(authorize_heldout_evaluation=True)
    completed = [item["stage"] for item in bundle.materialization_report["stages_completed"]]
    h2_index = completed.index(_STAGE_H2_SNAPSHOT)
    assert calls == ["heldout"]
    assert completed.index(_STAGE_H4_LABELS) > h2_index
    assert bundle.h2_repricing_rows
    assert not hasattr(bundle.h2_repricing_rows[0], "settlement_label")


def test_materialize_stages_complete_in_order() -> None:
    bundle = materialize_postmortem_source_snapshots(authorize_heldout_evaluation=True)
    completed = [item["stage"] for item in bundle.materialization_report["stages_completed"]]
    assert completed[-2] == _STAGE_H2_SNAPSHOT
    assert completed[-1] == _STAGE_H4_LABELS
    assert not hasattr(bundle.h2_repricing_rows[0], "settlement_label")
    assert bundle.h4_heldout_score_rows[0].outcome in (0, 1)
    assert bundle.h4_heldout_score_rows[0].market_forecast_prediction is not None


def test_assert_frozen_policy_reads_phase45_artifact_not_reselect() -> None:
    phase45_root = Path("reports/phase45")
    final = json.loads((phase45_root / "phase45_final.json").read_text(encoding="utf-8"))
    binding = final["source_binding"]
    selected = assert_frozen_selected_policy_from_phase45_artifact(
        phase45_root,
        corpus_source_binding=binding,
    )
    assert selected == "city"


def test_assert_phase45_aggregate_binding_matches_pinned_hashes() -> None:
    binding = assert_phase45_aggregate_artifact_binding(Path("reports/phase45"))
    assert binding["phase45_final_json_sha256"] == (
        "656e8d6ffad9e69fba0e112af87e169e66c499e041487efbbb65580703db3ca4"
    )
    assert binding["phase45_method_contract_json_sha256"] == (
        "3247a5835ca69a9f68d85e3dd7e9ea3b63026f47c0ccb308c90dc4b0324b47c9"
    )


def test_materialize_refuses_tampered_phase45_final_hash(tmp_path: Path) -> None:
    tampered_root = tmp_path / "phase45"
    tampered_root.mkdir()
    source = Path("reports/phase45")
    for rel in (
        "phase45_final.json",
        "phase45_method_contract.json",
        "tables/selected_candidate.json",
        "probabilization_validation.json",
    ):
        dest = tampered_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text((source / rel).read_text(encoding="utf-8"), encoding="utf-8")
    final_path = tampered_root / "phase45_final.json"
    final_path.write_text(final_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="aggregate artifact binding mismatch"):
        assert_phase45_aggregate_artifact_binding(tampered_root)
