"""Postmortem H2 market repricing: TEST-only, outcome-free probabilities."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from weather_alpha.phase45.method_contract import FORECAST_PROBABILITY_LABEL
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID, OUTCOME_ID
from weather_alpha.phase45.validation import apply_selected_policy, fit_train_model
from weather_alpha.postmortem.h2_market_repricing import (
    PHASE45_FROZEN_SELECTED_POLICY,
    H2OutcomeFreeRepricingRow,
    assert_h2_input_has_no_settlement_fields,
    evaluate_h2_market_repricing,
    map_outcome_free_repricing_rows,
)
from weather_alpha.research.prices import PricePoint
from weather_alpha.research.types import ResearchSnapshot


def _snap(token: str, *, city: str = "london", station: str = "EGLC") -> ResearchSnapshot:
    decision = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    return ResearchSnapshot(
        condition_id=f"cond-{token}",
        market_id=None,
        token_id=token,
        city=city,
        station_icao=station,
        event_date="2026-05-01",
        bucket_label="12°C",
        bucket_kind="exact",
        temperature_celsius_min=12.0,
        temperature_celsius_max=12.0,
        decision_ts=decision,
        market_probability=None,
        executable_entry_price=None,
        best_bid=None,
        best_ask=None,
        midpoint=None,
        spread=None,
        volume=None,
        liquidity=None,
        weather_issued_at=None,
        weather_available_at=None,
        forecast_daily_max_c=None,
        observation_max_so_far_c=None,
        observation_as_of=None,
        settlement_label="No",
        diagnostic_actual_max_c=None,
        provenance_urls=("https://gamma-api.polymarket.com",),
        raw_paths=("historical/raw/x.json",),
        content_hashes=("a" * 64,),
        limitations=(),
        temperature_unit="C",
        temperature_native_min=12.0,
        temperature_native_max=12.0,
    )


def _row(
    *,
    token_id: str,
    event_family_id: str,
    stage: str,
    settlement_label: str,
    point_forecast_c: float,
    probability: float | None = None,
) -> Any:
    from weather_alpha.phase45.rows import Phase45ResearchRow

    decision = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    available = decision - timedelta(hours=6)
    return Phase45ResearchRow(
        token_id=token_id,
        event_family_id=event_family_id,
        condition_id=f"cond-{token_id}",
        city="london",
        station="EGLC",
        event_date="2026-05-01",
        checkpoint_lead_hours=12,
        decision_ts=decision,
        bucket_label="12°C",
        bucket_kind="exact",
        temperature_unit="C",
        temperature_native_min=12.0,
        temperature_native_max=12.0,
        settlement_label=settlement_label,
        settlement_target_definition=OUTCOME_ID,
        forecast_input_id=FORECAST_INPUT_ID,
        forecast_issued_at=available - timedelta(hours=6),
        forecast_available_at=available,
        forecast_run_param=available.strftime("%Y-%m-%dT%H:%M"),
        forecast_target_local_date="2026-05-01",
        forecast_model="ecmwf_ifs",
        forecast_source="open_meteo_single_runs",
        point_forecast_grid_local_day_hourly_max_c=point_forecast_c,
        model_derived_forecast_bucket_probability=probability,
        probability_missing_reason=None if probability is not None else "MISSING",
        probability_label=FORECAST_PROBABILITY_LABEL,
        calibration_scope_id=PHASE45_FROZEN_SELECTED_POLICY if probability is not None else None,
        training_scope_id="TRAIN_PHASE4_EXPLORATORY_SPLIT",
        stage=stage,
        month=5,
        track_a_forecast_calibration=True,
        t0_left_censored=False,
        t0_uncensored=True,
        track_c_left_censored_cohort=False,
        clob_identity=f"clob:{token_id}:12",
        ecmwf_identity=f"ecmwf:EGLC:{available.strftime('%Y-%m-%dT%H:%M')}",
        clob_content_sha256="c" * 64,
        ecmwf_content_sha256="e" * 64,
        ecmwf_stable_raw_provenance_path="historical/raw/open_meteo_single_runs/2026-05-01/e.json",
        gamma_stable_raw_provenance_path="historical/raw/gamma/2026-05-01.json",
        family_token_ids=(token_id,),
    )


def test_h2_repricing_row_rejects_non_test_stage() -> None:
    with pytest.raises(ValueError, match="Phase45 TEST"):
        H2OutcomeFreeRepricingRow(
            token_id="t1",
            event_family_id="f1",
            city="london",
            event_date="2026-05-01",
            checkpoint_lead_hours=12,
            decision_ts=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
            clob_identity="clob:t1:12",
            forecast_probability=0.4,
            stage="train",
        )


def test_h2_map_outcome_free_rows_from_scored_test_projection() -> None:
    family = "event_id:2026-05-01:london"
    train_rows = tuple(
        _row(
            token_id="tok-exact",
            event_family_id=family,
            stage="train",
            settlement_label="Yes" if i % 2 == 0 else "No",
            point_forecast_c=11.0 + i * 0.2,
        )
        for i in range(25)
    )
    test_rows = (
        _row(
            token_id="test-1",
            event_family_id=family,
            stage="test",
            settlement_label="Yes",
            point_forecast_c=12.0,
        ),
    )
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {
        family: (
            _snap("tok-exact"),
            _snap("test-1"),
        )
    }
    model = fit_train_model(train_rows, family_snapshots=snaps)
    scored_test = apply_selected_policy(
        model,
        test_rows,
        family_snapshots=snaps,
        selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
        stages=("test",),
    )
    repricing_rows = map_outcome_free_repricing_rows(scored_test)
    assert len(repricing_rows) >= 1
    assert all(row.stage == "test" for row in repricing_rows)
    assert all(isinstance(row, H2OutcomeFreeRepricingRow) for row in repricing_rows)
    assert not hasattr(repricing_rows[0], "settlement_label")
    assert_h2_input_has_no_settlement_fields(repricing_rows)


def test_h2_input_guard_rejects_settlement_field_injection() -> None:
    with pytest.raises(ValueError, match="settlement"):
        assert_h2_input_has_no_settlement_fields(
            [{"token_id": "t", "settlement_label": "Yes", "forecast_probability": 0.5}]
        )


def test_h2_evaluate_excludes_train_validation_from_population() -> None:
    decision = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    points = (
        PricePoint(observed_at=decision - timedelta(hours=1), price=0.4),
        PricePoint(observed_at=decision + timedelta(hours=1, minutes=30), price=0.45),
    )
    repricing_rows = (
        H2OutcomeFreeRepricingRow(
            token_id="test-only",
            event_family_id="fam-test",
            city="london",
            event_date="2026-05-01",
            checkpoint_lead_hours=12,
            decision_ts=decision,
            clob_identity="clob:test-only:12",
            forecast_probability=0.5,
            stage="test",
        ),
    )
    out = evaluate_h2_market_repricing(
        repricing_rows=repricing_rows,
        clob_points_by_identity={"clob:test-only:12": points},
        probability_provenance={
            "diagnostic_population": "PHASE45_TEST_ONLY",
            "pooling_policy": PHASE45_FROZEN_SELECTED_POLICY,
            "fit_scope": "TRAIN_CHRONOLOGICAL_ONLY",
            "probability_reconstruction": "SNAPSHOT_MATERIALIZER_TRAIN_FIT_TEST_PROJECTION",
            "outcome_labels_used_for_probability": False,
        },
    )
    assert out["population"]["stage_scope"] == "test"
    assert out["methodology"]["no_settlement_labels_used"] is True
    assert out["probability_provenance"]["pooling_policy"] == PHASE45_FROZEN_SELECTED_POLICY
    assert out["horizons"]["1"]["paired_row_count"] == 1
