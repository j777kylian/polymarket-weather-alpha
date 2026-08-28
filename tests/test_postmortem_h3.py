"""Postmortem H3 ensemble pilot feasibility."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.phase45.method_contract import FORECAST_PROBABILITY_LABEL
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID, OUTCOME_ID
from weather_alpha.postmortem.h3_ensemble_pilot import evaluate_h3_ensemble_pilot
from weather_alpha.postmortem.h3_member_evidence import load_source_bound_ensemble_member_evidence
from weather_alpha.postmortem.method_contract import FROZEN_PARENT_ECMWF_NAMESPACE


def test_h3_not_feasible_without_ensemble_members() -> None:
    out = evaluate_h3_ensemble_pilot(preheldout_rows=[])
    pilot = out["pilot"]
    assert pilot["feasibility_status"] == "NOT_FEASIBLE"
    assert pilot["qualified_local_candidate_count"] == 0
    assert out["strong_or_modest"] is False


def _row(
    *,
    event_family_id: str,
    city: str = "london",
    probability: float | None = 0.5,
    bind_ecmwf: bool = False,
) -> Any:
    from weather_alpha.phase45.rows import Phase45ResearchRow

    decision = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    available = decision - timedelta(hours=6)
    token = f"{city}-{event_family_id}"
    return Phase45ResearchRow(
        token_id=token,
        event_family_id=event_family_id,
        condition_id=f"cond-{token}",
        city=city,
        station="EGLC",
        event_date="2026-03-01",
        checkpoint_lead_hours=24,
        decision_ts=decision,
        bucket_label="12°C",
        bucket_kind="exact",
        temperature_unit="C",
        temperature_native_min=12.0,
        temperature_native_max=12.0,
        settlement_label="No",
        settlement_target_definition=OUTCOME_ID,
        forecast_input_id=FORECAST_INPUT_ID,
        forecast_issued_at=available - timedelta(hours=6),
        forecast_available_at=available,
        forecast_run_param=available.strftime("%Y-%m-%dT%H:%M"),
        forecast_target_local_date="2026-03-01",
        forecast_model="ecmwf_ifs",
        forecast_source="open_meteo_single_runs",
        point_forecast_grid_local_day_hourly_max_c=12.0,
        model_derived_forecast_bucket_probability=probability,
        probability_missing_reason=None,
        probability_label=FORECAST_PROBABILITY_LABEL,
        calibration_scope_id="city",
        training_scope_id="TRAIN_PHASE4_EXPLORATORY_SPLIT",
        stage="train",
        month=3,
        track_a_forecast_calibration=True,
        t0_left_censored=False,
        t0_uncensored=True,
        track_c_left_censored_cohort=False,
        clob_identity=f"clob:{token}:24",
        ecmwf_identity=(
            f"ecmwf:EGLC:{available.strftime('%Y-%m-%dT%H:%M')}" if bind_ecmwf else "ecmwf:unbound"
        ),
        clob_content_sha256="c" * 64,
        ecmwf_content_sha256="e" * 64 if bind_ecmwf else "0" * 64,
        ecmwf_stable_raw_provenance_path=(
            "historical/raw/open_meteo_single_runs/2026-03-01/e.json"
            if bind_ecmwf
            else "historical/raw/unbound/ecmwf.json"
        ),
        gamma_stable_raw_provenance_path="historical/raw/gamma/2026-03-01.json",
        family_token_ids=(token,),
    )


def test_h3_model_probability_does_not_qualify_without_member_series() -> None:
    """Adversarial: model probability on row cannot substitute for member evidence."""
    rows = [_row(event_family_id="fam-with-model-prob-only")]
    pilot = evaluate_h3_ensemble_pilot(preheldout_rows=rows)
    assert pilot["pilot"]["feasibility_status"] == "NOT_FEASIBLE"
    assert pilot["pilot"]["qualified_local_candidate_count"] == 0
    assert pilot["pilot"]["feasibility_reason"] == "immutable_raw_byte_digest_mapping_unavailable"


def test_h3_cannot_qualify_via_empty_evidence_with_model_probability_rows() -> None:
    rows = [_row(event_family_id="fam-a"), _row(event_family_id="fam-b", city="nyc")]
    pilot = evaluate_h3_ensemble_pilot(preheldout_rows=rows)
    assert pilot["pilot"]["qualified_local_candidate_count"] == 0
    assert pilot["pilot"]["feasibility_status"] == "NOT_FEASIBLE"


def test_h3_refuses_forged_nonempty_member_evidence() -> None:
    """Adversarial: forged nonempty evidence cannot be injected via public API."""
    rows = [_row(event_family_id="forged-family", bind_ecmwf=True)]
    evidence = load_source_bound_ensemble_member_evidence()
    assert evidence.member_series == ()
    assert evidence.ensemble_members_present is False
    pilot = evaluate_h3_ensemble_pilot(preheldout_rows=rows)
    assert pilot["pilot"]["qualified_local_candidate_count"] == 0
    assert pilot["pilot"]["feasibility_status"] == "NOT_FEASIBLE"


def test_h3_public_loader_rejects_reader_injection() -> None:
    """Adversarial: public loader cannot accept caller-supplied reader or payload."""

    class _ForgedReader:
        raw_root = Path("/tmp/forged")

        def read_raw_payload(self, **kwargs: object) -> dict[str, object]:
            return {"hourly": {"temperature_2m_member01": [1.0]}}

    with pytest.raises(TypeError):
        load_source_bound_ensemble_member_evidence(trusted_reader=_ForgedReader())  # type: ignore[call-arg]


def test_h3_frozen_parent_namespace_constant_matches_baseline() -> None:
    expected = (Path.cwd() / FROZEN_PARENT_ECMWF_NAMESPACE).resolve()
    assert expected.is_dir()
    evidence = load_source_bound_ensemble_member_evidence()
    assert evidence.ensemble_members_present is False
    assert evidence.bound_event_family_ids == frozenset()
    assert evidence.feasibility_reason == "immutable_raw_byte_digest_mapping_unavailable"


def test_h3_parsed_ecmwf_content_sha_mutation_cannot_alter_expected_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adversarial: parsed ecmwf.json content_sha256 must not supply digest binding."""
    import weather_alpha.postmortem.h3_member_evidence as member_evidence

    parsed_reads = 0

    def _poison_parsed_ecmwf(path: Path) -> list[Any]:
        nonlocal parsed_reads
        if path.name == "ecmwf.json" and "parsed" in path.parts:
            parsed_reads += 1
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, list):
                return member_evidence._load_json_list(path)
            for row in payload:
                if isinstance(row, dict):
                    row["content_sha256"] = "f" * 64
            return payload
        return member_evidence._load_json_list(path)

    monkeypatch.setattr(member_evidence, "_load_json_list", _poison_parsed_ecmwf)
    evidence = load_source_bound_ensemble_member_evidence()
    assert evidence.feasibility_reason == "immutable_raw_byte_digest_mapping_unavailable"
    assert evidence.member_series == ()
    assert parsed_reads == 0
