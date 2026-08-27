"""Phase 4 statistical-method contract: timing, bins, split, hypotheses."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from weather_alpha.phase4.method_contract import (
    PHASE4_CALIBRATION_BINS,
    PHASE4_DISAGREEMENT_BINS,
    PHASE4_EVENT_TIMING_HOURS,
    PHASE4_METHOD_CONTRACT_VERSION,
    PHASE4_T0_HORIZON_HOURS,
    HypothesisStage,
    Phase4MethodContract,
    assign_split_stage,
    chronological_stage_split,
    load_prespecified_method_contract,
    serialize_method_contract,
)


def test_prespecified_contract_declares_event_timing_and_separate_t0() -> None:
    contract = load_prespecified_method_contract()
    assert isinstance(contract, Phase4MethodContract)
    assert contract.version == PHASE4_METHOD_CONTRACT_VERSION
    assert contract.event_timing_hours == PHASE4_EVENT_TIMING_HOURS
    assert contract.event_timing_hours == (-48, -24, -12, -6, -3, -1)
    assert contract.t0_horizon_hours == PHASE4_T0_HORIZON_HOURS
    assert contract.t0_horizons_separate is True
    assert contract.t0_analysis_only_when_supported is True
    assert "pnl" not in contract.as_dict()
    assert "execution" not in json.dumps(contract.as_dict()).lower()


def test_coarse_fixed_bins_are_deterministic() -> None:
    contract = load_prespecified_method_contract()
    assert contract.disagreement_bins == PHASE4_DISAGREEMENT_BINS
    assert contract.calibration_bins == PHASE4_CALIBRATION_BINS
    assert len(contract.disagreement_bins) >= 4
    assert contract.calibration_bins[0][0] == 0.0
    assert contract.calibration_bins[-1][1] == 1.0


def test_hypothesis_inventory_has_stage_labels() -> None:
    contract = load_prespecified_method_contract()
    assert 1 <= len(contract.hypotheses) <= 8
    stages = {item.stage for item in contract.hypotheses}
    assert HypothesisStage.EXPLORATORY in stages
    assert HypothesisStage.VALIDATION in stages
    assert HypothesisStage.TEST in stages
    for item in contract.hypotheses:
        assert item.hypothesis_id
        assert item.statement
        assert item.stage in {
            HypothesisStage.EXPLORATORY,
            HypothesisStage.VALIDATION,
            HypothesisStage.TEST,
        }


def test_chronological_split_declared_before_results_no_leakage() -> None:
    dates = (
        "2026-03-01",
        "2026-03-02",
        "2026-03-10",
        "2026-04-01",
        "2026-04-15",
        "2026-05-01",
        "2026-05-10",
        "2026-05-20",
        "2026-05-29",
    )
    split = chronological_stage_split(dates)
    assert max(split.exploratory) < min(split.validation)
    assert max(split.validation) < min(split.test)
    assert set(split.exploratory).isdisjoint(split.validation)
    assert set(split.validation).isdisjoint(split.test)
    assert set(split.exploratory).isdisjoint(split.test)
    assert sorted(set(dates)) == sorted([*split.exploratory, *split.validation, *split.test])
    # Isolation: assigning by date never places a later date into an earlier stage.
    assert assign_split_stage("2026-03-01", split) == HypothesisStage.EXPLORATORY
    assert assign_split_stage("2026-05-29", split) == HypothesisStage.TEST
    with pytest.raises(ValueError, match=r"unknown|not in split"):
        assign_split_stage("2099-01-01", split)


def test_method_contract_deterministic_serialization() -> None:
    contract = load_prespecified_method_contract()
    first = serialize_method_contract(contract)
    second = serialize_method_contract(contract)
    assert first == second
    parsed = json.loads(first)
    assert parsed["version"] == PHASE4_METHOD_CONTRACT_VERSION
    assert parsed["event_timing_hours"] == [-48, -24, -12, -6, -3, -1]
    # Stable key order via canonical JSON.
    assert first == json.dumps(parsed, sort_keys=True, separators=(",", ":")) + "\n"


def test_contract_file_roundtrip_optional(tmp_path: Path) -> None:
    contract = load_prespecified_method_contract()
    path = tmp_path / "phase4_method_contract.json"
    path.write_text(serialize_method_contract(contract), encoding="utf-8")
    reloaded = json.loads(path.read_text(encoding="utf-8"))
    assert reloaded == contract.as_dict()
