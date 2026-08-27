"""Phase45 C bucket/ordinal probabilization (TRAIN+VALIDATION only).

Strict TDD. Offline. Reuses Stage0 method contract exactly. No held-out test
evaluation, no market features as model inputs, no invented sigma.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.phase4.baseline import (
    PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    PHASE4_FREEZE_FILE_SHA256,
)
from weather_alpha.phase4.metrics import PHASE4_SAFE_EPSILON
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots
from weather_alpha.phase45.method_contract import (
    FORECAST_PROBABILITY_LABEL,
    PHASE45_MIN_SAMPLES_PER_POOL,
    PHASE45_POOLING_ORDER,
    load_prespecified_method_contract,
)
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID, OUTCOME_ID
from weather_alpha.research.model import match_settlement_bucket, round_to_settlement_degree
from weather_alpha.research.types import ResearchSnapshot

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_CORRECTION = _REPO_ROOT / PHASE4_CANONICAL_CORRECTION_NAMESPACE


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def _snap(
    *,
    token: str,
    label: str,
    kind: str,
    unit: str,
    native_min: float | None,
    native_max: float | None,
    city: str = "london",
    station: str = "EGLC",
    event_date: str = "2026-03-01",
) -> ResearchSnapshot:
    decision = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    if unit == "F":
        from weather_alpha.models.units import fahrenheit_to_celsius

        c_min = None if native_min is None else fahrenheit_to_celsius(native_min)
        c_max = None if native_max is None else fahrenheit_to_celsius(native_max)
    else:
        c_min = native_min
        c_max = native_max
    return ResearchSnapshot(
        condition_id=f"cond-{token}",
        market_id=None,
        token_id=token,
        city=city,
        station_icao=station,
        event_date=event_date,
        bucket_label=label,
        bucket_kind=kind,
        temperature_celsius_min=c_min,
        temperature_celsius_max=c_max,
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
        temperature_unit=unit,
        temperature_native_min=native_min,
        temperature_native_max=native_max,
    )


def _row(
    *,
    token_id: str,
    event_family_id: str,
    event_date: str,
    city: str,
    station: str,
    checkpoint: int,
    settlement_label: str,
    stage: str,
    point_forecast_c: float,
    bucket_label: str,
    bucket_kind: str,
    unit: str,
    native_min: float | None,
    native_max: float | None,
    month: int | None = None,
    decision_ts: datetime | None = None,
    forecast_available_at: datetime | None = None,
    family_tokens: tuple[str, ...] | None = None,
) -> Any:
    from weather_alpha.phase45.rows import Phase45ResearchRow

    decision = decision_ts or datetime.fromisoformat(f"{event_date}T12:00:00+00:00")
    available = forecast_available_at or (decision - timedelta(hours=6))
    return Phase45ResearchRow(
        token_id=token_id,
        event_family_id=event_family_id,
        condition_id=f"cond-{token_id}",
        city=city,
        station=station,
        event_date=event_date,
        checkpoint_lead_hours=checkpoint,
        decision_ts=decision,
        bucket_label=bucket_label,
        bucket_kind=bucket_kind,
        temperature_unit=unit,
        temperature_native_min=native_min,
        temperature_native_max=native_max,
        settlement_label=settlement_label,
        settlement_target_definition=OUTCOME_ID,
        forecast_input_id=FORECAST_INPUT_ID,
        forecast_issued_at=available - timedelta(hours=6),
        forecast_available_at=available,
        forecast_run_param=available.strftime("%Y-%m-%dT%H:%M"),
        forecast_target_local_date=event_date,
        forecast_model="ecmwf_ifs",
        forecast_source="open_meteo_single_runs",
        point_forecast_grid_local_day_hourly_max_c=point_forecast_c,
        model_derived_forecast_bucket_probability=None,
        probability_missing_reason=None,
        probability_label=FORECAST_PROBABILITY_LABEL,
        calibration_scope_id=None,
        training_scope_id="TRAIN_PHASE4_EXPLORATORY_SPLIT",
        stage=stage,
        month=month if month is not None else int(event_date[5:7]),
        track_a_forecast_calibration=True,
        t0_left_censored=False,
        t0_uncensored=True,
        track_c_left_censored_cohort=False,
        clob_identity=f"clob:{token_id}:{checkpoint}",
        ecmwf_identity=f"ecmwf:{station}:{available.strftime('%Y-%m-%dT%H:%M')}",
        clob_content_sha256="c" * 64,
        ecmwf_content_sha256="e" * 64,
        ecmwf_stable_raw_provenance_path=(
            f"historical/raw/open_meteo_single_runs/{event_date}/{'e' * 64}.json"
        ),
        gamma_stable_raw_provenance_path=f"historical/raw/gamma/{event_date}.json",
        family_token_ids=family_tokens or (token_id,),
    )


def _synthetic_corpus() -> tuple[Any, ...]:
    """Enough TRAIN rows for all pooling candidates (N>=20) plus VALIDATION."""

    rows: list[Any] = []
    # TRAIN: 24 dates x 2 cities x 2 buckets = plenty for station_month pools.
    train_dates = [f"2026-03-{day:02d}" for day in range(1, 25)]
    val_dates = [f"2026-04-{day:02d}" for day in range(1, 9)]
    cities = (("london", "EGLC"), ("paris", "LFPG"))
    for stage, dates in (("train", train_dates), ("validation", val_dates)):
        for index, day in enumerate(dates):
            for city, station in cities:
                family = f"event_id:{day}:{city}"
                # Two buckets: exact 12C and above 13C (open tail).
                forecast = 11.6 + (index % 5) * 0.4
                yes_is_exact = forecast < 12.5
                rows.append(
                    _row(
                        token_id=f"{city}-{day}-exact",
                        event_family_id=family,
                        event_date=day,
                        city=city,
                        station=station,
                        checkpoint=24,
                        settlement_label="Yes" if yes_is_exact else "No",
                        stage=stage,
                        point_forecast_c=forecast,
                        bucket_label="12°C",
                        bucket_kind="exact",
                        unit="C",
                        native_min=12.0,
                        native_max=12.0,
                        family_tokens=(f"{city}-{day}-exact", f"{city}-{day}-above"),
                    )
                )
                rows.append(
                    _row(
                        token_id=f"{city}-{day}-above",
                        event_family_id=family,
                        event_date=day,
                        city=city,
                        station=station,
                        checkpoint=24,
                        settlement_label="No" if yes_is_exact else "Yes",
                        stage=stage,
                        point_forecast_c=forecast,
                        bucket_label="13°C or higher",
                        bucket_kind="above",
                        unit="C",
                        native_min=13.0,
                        native_max=None,
                        family_tokens=(f"{city}-{day}-exact", f"{city}-{day}-above"),
                    )
                )
    return tuple(rows)


def test_method_contract_unchanged_for_probabilization() -> None:
    contract = load_prespecified_method_contract()
    assert contract.forecast_probability_label == FORECAST_PROBABILITY_LABEL
    assert contract.market_price_input_allowed is False
    assert contract.invented_sigma_uncertainty_allowed is False
    assert contract.min_samples_per_pool == PHASE45_MIN_SAMPLES_PER_POOL == 20
    assert contract.pooling_order == PHASE45_POOLING_ORDER
    assert contract.epsilon == PHASE4_SAFE_EPSILON
    assert contract.fit_stage == "TRAIN_ONLY"


def test_forecast_in_bucket_uses_native_rounding_and_open_tails() -> None:
    from weather_alpha.phase45.probabilization import forecast_implies_token_bucket

    family_c = (
        _snap(
            token="t-exact",
            label="12°C",
            kind="exact",
            unit="C",
            native_min=12.0,
            native_max=12.0,
        ),
        _snap(
            token="t-above",
            label="13°C or higher",
            kind="above",
            unit="C",
            native_min=13.0,
            native_max=None,
        ),
        _snap(
            token="t-below",
            label="11°C or below",
            kind="below",
            unit="C",
            native_min=None,
            native_max=11.0,
        ),
    )
    # 12.4 -> rounds to 12 via settlement rounding; hits exact.
    assert round_to_settlement_degree(12.4) == 12
    assert forecast_implies_token_bucket(family_c, token_id="t-exact", forecast_c=12.4) is True
    assert forecast_implies_token_bucket(family_c, token_id="t-above", forecast_c=12.4) is False
    assert forecast_implies_token_bucket(family_c, token_id="t-below", forecast_c=12.4) is False
    # Open tail above.
    assert forecast_implies_token_bucket(family_c, token_id="t-above", forecast_c=13.4) is True
    # Matcher identity: matched label equals token bucket.
    matched = match_settlement_bucket(family_c, 13.4)
    assert matched == "13°C or higher"

    family_f = (
        _snap(
            token="f-exact",
            label="50°F",
            kind="exact",
            unit="F",
            native_min=50.0,
            native_max=50.0,
            city="new york",
            station="KLGA",
        ),
        _snap(
            token="f-above",
            label="51°F or higher",
            kind="above",
            unit="F",
            native_min=51.0,
            native_max=None,
            city="new york",
            station="KLGA",
        ),
    )
    # ~10C -> ~50F; must use matcher path (no hand conversion in caller).
    assert forecast_implies_token_bucket(family_f, token_id="f-exact", forecast_c=10.0) is True
    assert forecast_implies_token_bucket(family_f, token_id="f-above", forecast_c=10.0) is False


def test_pit_future_available_at_refuses_point_forecast() -> None:
    from weather_alpha.phase45.rows import Phase45RowError, assert_pit_forecast_allowed

    decision = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    with pytest.raises(Phase45RowError, match=r"available_at|decision|PIT|refus"):
        assert_pit_forecast_allowed(
            decision_ts=decision,
            forecast_available_at=decision + timedelta(seconds=1),
        )
    assert_pit_forecast_allowed(
        decision_ts=decision,
        forecast_available_at=decision,
    )


def test_absent_forecast_conditioned_cell_refuses_probability_no_pool_fallback() -> None:
    """Pool N sufficient but pool|in (or out) cell missing must refuse — never P(Yes|pool)."""

    from weather_alpha.phase45.probabilization import (
        FORECAST_CONDITIONED_CELL_UNAVAILABLE_REFUSED,
        EmpiricalBucketOrdinalModel,
    )
    from weather_alpha.phase45.validation import apply_selected_policy

    # TRAIN: only OUT-of-bucket forecasts for exact-12°C token (never builds pool|in).
    train_rows = []
    for day in range(1, 25):
        event_date = f"2026-03-{day:02d}"
        family = f"event_id:{event_date}:london"
        train_rows.append(
            _row(
                token_id=f"london-{event_date}-exact",
                event_family_id=family,
                event_date=event_date,
                city="london",
                station="EGLC",
                checkpoint=24,
                settlement_label="Yes" if day % 2 == 0 else "No",
                stage="train",
                point_forecast_c=20.0,  # rounds away from 12°C exact
                bucket_label="12°C",
                bucket_kind="exact",
                unit="C",
                native_min=12.0,
                native_max=12.0,
                family_tokens=(f"london-{event_date}-exact",),
            )
        )
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    for row in train_rows:
        snaps[row.event_family_id] = (
            _snap(
                token=row.token_id,
                label=row.bucket_label,
                kind=row.bucket_kind,
                unit=row.temperature_unit,
                native_min=row.temperature_native_min,
                native_max=row.temperature_native_max,
                city=row.city,
                station=row.station,
                event_date=row.event_date,
            ),
        )

    model = EmpiricalBucketOrdinalModel()
    model.fit(train_rows, family_snapshots=snaps)
    assert model._pool_n["global"].get("global", 0) >= PHASE45_MIN_SAMPLES_PER_POOL
    assert "global|out" in model._cells["global"]
    assert "global|in" not in model._cells["global"]

    # Predict with IN-bucket forecast: conditioned cell absent.
    query = _row(
        token_id="london-2026-04-01-exact",
        event_family_id="event_id:2026-04-01:london",
        event_date="2026-04-01",
        city="london",
        station="EGLC",
        checkpoint=24,
        settlement_label="No",
        stage="validation",
        point_forecast_c=12.0,
        bucket_label="12°C",
        bucket_kind="exact",
        unit="C",
        native_min=12.0,
        native_max=12.0,
        family_tokens=("london-2026-04-01-exact",),
    )
    snaps[query.event_family_id] = (
        _snap(
            token=query.token_id,
            label=query.bucket_label,
            kind=query.bucket_kind,
            unit=query.temperature_unit,
            native_min=query.temperature_native_min,
            native_max=query.temperature_native_max,
            city=query.city,
            station=query.station,
            event_date=query.event_date,
        ),
    )

    pred = model.predict_one(
        query,
        family_snapshots=snaps,
        candidate="global",
        min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
    )
    assert pred.probability is None
    assert pred.missing_reason == FORECAST_CONDITIONED_CELL_UNAVAILABLE_REFUSED

    scored = apply_selected_policy(
        model,
        [query],
        family_snapshots=snaps,
        selected_candidate="global",
        stages=("validation",),
    )
    assert len(scored) == 1
    assert scored[0].model_derived_forecast_bucket_probability is None
    assert scored[0].probability_missing_reason == FORECAST_CONDITIONED_CELL_UNAVAILABLE_REFUSED


def test_model_has_no_market_price_feature_access() -> None:
    from weather_alpha.phase45.probabilization import (
        EmpiricalBucketOrdinalModel,
        predict_probability,
    )

    rows = _synthetic_corpus()
    train = [row for row in rows if row.stage == "train"]
    model = EmpiricalBucketOrdinalModel()
    model.fit(train, family_snapshots={})
    # Feature extraction / predict must not require or read market price.
    assert not hasattr(train[0], "market_price")
    assert not hasattr(train[0], "market_probability")
    assert "market_price" not in model.feature_names
    assert "market_probability" not in model.feature_names

    # Build minimal family map for all tokens in synthetic set.
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    by_family: dict[str, list[Any]] = {}
    for row in rows:
        by_family.setdefault(row.event_family_id, []).append(row)
    for family_id, family_rows in by_family.items():
        snaps[family_id] = tuple(
            _snap(
                token=item.token_id,
                label=item.bucket_label,
                kind=item.bucket_kind,
                unit=item.temperature_unit,
                native_min=item.temperature_native_min,
                native_max=item.temperature_native_max,
                city=item.city,
                station=item.station,
                event_date=item.event_date,
            )
            for item in family_rows
        )
    model = EmpiricalBucketOrdinalModel()
    model.fit(train, family_snapshots=snaps)
    p1 = predict_probability(model, train[0], family_snapshots=snaps, candidate="global")
    # Mutating a non-existent market field is impossible; ensure predict is stable
    # under settlement-irrelevant attribute absence and returns bounded prob.
    assert p1 is None or (0.0 <= p1 <= 1.0)


def test_train_only_fit_ignores_validation_and_test_labels() -> None:
    from weather_alpha.phase45.probabilization import EmpiricalBucketOrdinalModel

    rows = list(_synthetic_corpus())
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    by_family: dict[str, list[Any]] = {}
    for row in rows:
        by_family.setdefault(row.event_family_id, []).append(row)
    for family_id, family_rows in by_family.items():
        snaps[family_id] = tuple(
            _snap(
                token=item.token_id,
                label=item.bucket_label,
                kind=item.bucket_kind,
                unit=item.temperature_unit,
                native_min=item.temperature_native_min,
                native_max=item.temperature_native_max,
                city=item.city,
                station=item.station,
                event_date=item.event_date,
            )
            for item in family_rows
        )

    train = [row for row in rows if row.stage == "train"]
    model = EmpiricalBucketOrdinalModel()
    model.fit(train, family_snapshots=snaps)
    baseline = model.pool_yes_rates()

    # Poison validation/test labels; refit must be identical when only TRAIN passed.
    for row in rows:
        if row.stage != "train":
            object.__setattr__(row, "settlement_label", "Yes")
    model2 = EmpiricalBucketOrdinalModel()
    model2.fit([row for row in rows if row.stage == "train"], family_snapshots=snaps)
    assert model2.pool_yes_rates() == baseline

    # Fitting with validation included must be refused.
    with pytest.raises(ValueError, match=r"TRAIN|train|stage|refus"):
        EmpiricalBucketOrdinalModel().fit(rows, family_snapshots=snaps)


def test_validation_only_policy_selection_freezes_candidate() -> None:
    from weather_alpha.phase45.probabilization import EmpiricalBucketOrdinalModel
    from weather_alpha.phase45.validation import (
        evaluate_candidates_on_validation,
        fit_train_model,
        select_and_freeze_policy,
    )

    rows = _synthetic_corpus()
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    by_family: dict[str, list[Any]] = {}
    for row in rows:
        by_family.setdefault(row.event_family_id, []).append(row)
    for family_id, family_rows in by_family.items():
        snaps[family_id] = tuple(
            _snap(
                token=item.token_id,
                label=item.bucket_label,
                kind=item.bucket_kind,
                unit=item.temperature_unit,
                native_min=item.temperature_native_min,
                native_max=item.temperature_native_max,
                city=item.city,
                station=item.station,
                event_date=item.event_date,
            )
            for item in family_rows
        )
    model = fit_train_model(rows, family_snapshots=snaps)
    assert isinstance(model, EmpiricalBucketOrdinalModel)
    scores = evaluate_candidates_on_validation(model, rows, family_snapshots=snaps)
    assert set(scores) <= set(PHASE45_POOLING_ORDER)
    for _candidate, payload in scores.items():
        assert payload["n"] >= 0
        assert "logloss" in payload
        assert "brier" in payload
    selected = select_and_freeze_policy(scores)
    assert selected in PHASE45_POOLING_ORDER
    # Selection must not consult test-stage rows (none present) and must be frozen.
    assert "test" not in json.dumps(scores)


def test_probability_bounds_and_no_sigma() -> None:
    from weather_alpha.phase45.validation import apply_selected_policy, fit_train_model

    rows = _synthetic_corpus()
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    by_family: dict[str, list[Any]] = {}
    for row in rows:
        by_family.setdefault(row.event_family_id, []).append(row)
    for family_id, family_rows in by_family.items():
        snaps[family_id] = tuple(
            _snap(
                token=item.token_id,
                label=item.bucket_label,
                kind=item.bucket_kind,
                unit=item.temperature_unit,
                native_min=item.temperature_native_min,
                native_max=item.temperature_native_max,
                city=item.city,
                station=item.station,
                event_date=item.event_date,
            )
            for item in family_rows
        )
    model = fit_train_model(rows, family_snapshots=snaps)
    scored = apply_selected_policy(
        model,
        rows,
        family_snapshots=snaps,
        selected_candidate="global",
        stages=("train", "validation"),
    )
    assert scored
    for row in scored:
        assert row.probability_label == FORECAST_PROBABILITY_LABEL
        assert not hasattr(row, "sigma")
        if row.model_derived_forecast_bucket_probability is not None:
            p = row.model_derived_forecast_bucket_probability
            assert 0.0 <= p <= 1.0
            assert "sigma" not in row.as_dict()


def test_heldout_absent_from_validation_artifacts(tmp_path: Path) -> None:
    from weather_alpha.phase45 import reports as phase45_reports

    rows = _synthetic_corpus()
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    by_family: dict[str, list[Any]] = {}
    for row in rows:
        by_family.setdefault(row.event_family_id, []).append(row)
    for family_id, family_rows in by_family.items():
        snaps[family_id] = tuple(
            _snap(
                token=item.token_id,
                label=item.bucket_label,
                kind=item.bucket_kind,
                unit=item.temperature_unit,
                native_min=item.temperature_native_min,
                native_max=item.temperature_native_max,
                city=item.city,
                station=item.station,
                event_date=item.event_date,
            )
            for item in family_rows
        )

    out = tmp_path / "phase45_prob"
    artifacts = phase45_reports.write_phase45_probabilization_reports(
        output_root=out,
        rows=rows,
        family_snapshots=snaps,
        baseline_freeze_file_sha256=PHASE4_FREEZE_FILE_SHA256,
        source_binding={
            "FREEZE_FILE_SHA256": PHASE4_FREEZE_FILE_SHA256,
            "CANONICAL_CORRECTION_NAMESPACE": PHASE4_CANONICAL_CORRECTION_NAMESPACE,
        },
    )
    validation = json.loads(artifacts.validation_json_path.read_text(encoding="utf-8"))
    assert validation["held_out_test_evaluated"] is False
    assert "final_conclusion" not in validation
    assert validation["stages_evaluated"] == ["train", "validation"]
    assert "test" not in validation.get("stages", {})
    blob = json.dumps(validation).lower()
    assert "pnl" not in blob
    assert "execution" not in blob
    # Explicit absence of held-out forecast/market/disagreement evaluation.
    assert validation.get("held_out_forecast_metrics") is None
    assert validation.get("held_out_market_metrics") is None
    assert validation.get("held_out_disagreement_metrics") is None
    assert validation["held_out_test_evaluated"] is False


def test_deterministic_two_roots_and_source_evidence_binding(
    tmp_path: Path,
) -> None:
    from weather_alpha.phase45 import reports as phase45_reports

    rows = _synthetic_corpus()
    snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    by_family: dict[str, list[Any]] = {}
    for row in rows:
        by_family.setdefault(row.event_family_id, []).append(row)
    for family_id, family_rows in by_family.items():
        snaps[family_id] = tuple(
            _snap(
                token=item.token_id,
                label=item.bucket_label,
                kind=item.bucket_kind,
                unit=item.temperature_unit,
                native_min=item.temperature_native_min,
                native_max=item.temperature_native_max,
                city=item.city,
                station=item.station,
                event_date=item.event_date,
            )
            for item in family_rows
        )
    binding = {
        "FREEZE_FILE_SHA256": PHASE4_FREEZE_FILE_SHA256,
        "CANONICAL_CORRECTION_NAMESPACE": PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    }
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    artifacts_a = phase45_reports.write_phase45_probabilization_reports(
        output_root=root_a,
        rows=rows,
        family_snapshots=snaps,
        baseline_freeze_file_sha256=PHASE4_FREEZE_FILE_SHA256,
        source_binding=binding,
    )
    phase45_reports.write_phase45_probabilization_reports(
        output_root=root_b,
        rows=rows,
        family_snapshots=snaps,
        baseline_freeze_file_sha256=PHASE4_FREEZE_FILE_SHA256,
        source_binding=binding,
    )
    assert artifacts_a.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    files_a = sorted(p.relative_to(root_a).as_posix() for p in root_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(root_b).as_posix() for p in root_b.rglob("*") if p.is_file())
    assert files_a == files_b
    assert "probabilization_qc.json" in files_a
    assert "probabilization_validation.json" in files_a
    for rel in files_a:
        assert (root_a / rel).read_bytes() == (root_b / rel).read_bytes()
        text = (root_a / rel).read_text(encoding="utf-8")
        assert_text_has_no_machine_roots(text)
        assert str(tmp_path) not in text
        assert "/Users/" not in text
        assert "/tmp/" not in text
    qc = json.loads((root_a / "probabilization_qc.json").read_text(encoding="utf-8"))
    assert qc["source_binding"]["FREEZE_FILE_SHA256"] == PHASE4_FREEZE_FILE_SHA256
    assert "sample_counts" in qc
    assert "probability_bins" in qc or "coverage" in qc
    assert qc["selected_candidate"] in PHASE45_POOLING_ORDER


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_preheldout_builder_never_binds_test_settlement_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-heldout Phase45 must not parse/bind TEST settlement labels at all."""

    import json

    from weather_alpha.phase4 import corpus as phase4_corpus
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase4.method_contract import chronological_stage_split
    from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
    from weather_alpha.phase45 import rows as phase45_rows

    binding = bind_frozen_baseline()
    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    all_dates = tuple(sorted({str(cell["date"]) for cell in expected if cell.get("date")}))
    split = chronological_stage_split(all_dates)
    test_dates = frozenset(split.test)
    assert test_dates, "fixture must include held-out TEST dates"

    bind_calls: list[dict[str, Any]] = []
    gamma_dates_loaded: set[str] = set()
    real_bind = phase4_corpus._bind_token_settlement_labels

    def _spy_bind(**kwargs: Any) -> dict[str, str]:
        bind_calls.append(kwargs)
        allowed = kwargs.get("allowed_event_dates")
        families = [f for f in (kwargs.get("families") or []) if isinstance(f, dict)]
        family_dates = {str(f.get("date") or "") for f in families}
        assert allowed is not None, "Phase45 must pass allowed_event_dates into settlement bind"
        assert test_dates.isdisjoint(frozenset(allowed)), "TEST dates must not be allowed"
        assert test_dates.isdisjoint(family_dates), "TEST families must not reach settlement bind"

        parent = kwargs["parent"]
        gamma_path = parent / "discovery" / "gamma_summaries.json"
        gamma_rows = json.loads(gamma_path.read_text(encoding="utf-8"))
        by_stable = {
            str(row.get("stable_raw_provenance_path") or ""): str(row.get("date") or "")
            for row in gamma_rows
            if isinstance(row, dict)
        }
        orig_load = phase4_corpus.__dict__["_load_stable_raw"]

        def _load_traced(ns: Path, stable: str) -> Any:
            day = by_stable.get(str(stable), "")
            if day:
                gamma_dates_loaded.add(day)
            return orig_load(ns, stable)

        monkeypatch.setattr(phase4_corpus, "_load_stable_raw", _load_traced)
        try:
            return real_bind(**kwargs)
        finally:
            monkeypatch.setattr(phase4_corpus, "_load_stable_raw", orig_load)

    monkeypatch.setattr(phase4_corpus, "_bind_token_settlement_labels", _spy_bind)

    built = phase45_rows.build_phase45_rows_from_frozen_baseline()
    assert bind_calls, "settlement binding must run"
    assert test_dates.isdisjoint(gamma_dates_loaded), (
        "TEST settlement gamma raw must not be deserialized; "
        f"leaked={sorted(test_dates & gamma_dates_loaded)}"
    )
    assert {row.stage for row in built.rows} <= {"train", "validation"}
    assert not any(row.stage == "test" for row in built.rows)
    assert all(row.event_date not in test_dates for row in built.rows)
    assert len(built.rows) == 2070


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_preheldout_builder_ecmwf_digest_validator_never_sees_test_identities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase45 builder: ECMWF raw digest validator must not receive TEST identities."""

    import json

    from weather_alpha.phase4 import corpus as phase4_corpus
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase4.method_contract import chronological_stage_split
    from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
    from weather_alpha.phase45 import rows as phase45_rows

    binding = bind_frozen_baseline()
    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    families = {
        str(row["event_family_id"]): row
        for row in json.loads((view / "events" / "accepted.json").read_text(encoding="utf-8"))
        if isinstance(row, dict) and row.get("event_family_id")
    }
    all_dates = tuple(sorted({str(cell["date"]) for cell in expected if cell.get("date")}))
    split = chronological_stage_split(all_dates)
    allowed = frozenset(split.exploratory) | frozenset(split.validation)
    test_dates = frozenset(split.test)
    assert test_dates

    def _idents(dates: frozenset[str]) -> frozenset[str]:
        out: set[str] = set()
        for cell in expected:
            if not isinstance(cell, dict) or str(cell.get("date") or "") not in dates:
                continue
            run_cycle = cell.get("ecmwf_run_cycle")
            if not run_cycle:
                continue
            family = families.get(str(cell.get("event_family_id") or ""))
            station = str(cell.get("station") or (family or {}).get("station") or "")
            out.add(f"ecmwf:{station}:{run_cycle}")
        return frozenset(out)

    allowed_ids = _idents(allowed)
    test_ids = _idents(test_dates)
    test_only_ids = test_ids - allowed_ids
    assert test_only_ids

    digest_calls: list[set[str]] = []
    from weather_alpha.phase35.full_collection.correction_recovery import (
        _assert_namespace_raw_digests as real_assert,
    )

    def _spy_assert(*, namespace: Path, ledger: Any, identities: set[str], label: str) -> None:
        digest_calls.append(set(identities))
        if label == "parent ECMWF":
            assert test_only_ids.isdisjoint(identities), (
                "TEST-only ECMWF identities reached corpus digest validator: "
                f"{sorted(test_only_ids & identities)[:3]}"
            )
            assert identities <= allowed_ids
        return real_assert(namespace=namespace, ledger=ledger, identities=identities, label=label)

    monkeypatch.setattr(phase4_corpus, "_assert_namespace_raw_digests", _spy_assert)

    built = phase45_rows.build_phase45_rows_from_frozen_baseline()
    assert digest_calls, "ECMWF digest validation must run"
    ecmwf_calls = [ids for ids in digest_calls if ids & allowed_ids or ids & test_ids]
    assert ecmwf_calls, "parent ECMWF digest validation must run"
    assert len(ecmwf_calls[0]) == 1059
    assert len(built.rows) == 2070


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_build_rows_from_frozen_corpus_refuses_future_pit(monkeypatch: pytest.MonkeyPatch) -> None:
    from weather_alpha.phase45 import rows as phase45_rows

    built = phase45_rows.build_phase45_rows_from_frozen_baseline()
    assert built.rows
    assert all(row.forecast_available_at <= row.decision_ts for row in built.rows)
    assert all(row.forecast_input_id == FORECAST_INPUT_ID for row in built.rows)
    assert all(row.settlement_target_definition == OUTCOME_ID for row in built.rows)
    assert all(row.probability_label == FORECAST_PROBABILITY_LABEL for row in built.rows)
    assert not any(hasattr(row, "market_price") for row in built.rows[:5])
    # Pre-heldout builder exposes train/validation only; held-out TEST absent.
    assert {row.stage for row in built.rows} <= {"train", "validation"}
    assert len(built.rows) == 2070
