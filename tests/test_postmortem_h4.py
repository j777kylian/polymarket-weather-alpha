"""Postmortem H4 statistical power: snapshot-bound score rows."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.phase45.analysis import (
    _comparable_rows,
    evaluate_phase45_final_analysis,
)
from weather_alpha.phase45.method_contract import FORECAST_PROBABILITY_LABEL
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID, OUTCOME_ID
from weather_alpha.phase45.validation import apply_selected_policy, fit_train_model
from weather_alpha.postmortem.constants import H4_TARGET_DELTA_BRIER, H4_TARGET_DELTA_LOGLOSS
from weather_alpha.postmortem.h4_bootstrap_train_fit import (
    PHASE45_FROZEN_SELECTED_POLICY,
    _resample_clustered_rows,
)
from weather_alpha.postmortem.h4_float64_kernel import (
    float64_json_text,
    heldout_incremental_delta_brier_float64,
    heldout_incremental_delta_logloss_float64,
    to_float64_json_canonical,
)
from weather_alpha.postmortem.h4_snapshot import H4ScoreSnapshotRow
from weather_alpha.postmortem.h4_statistical_power import evaluate_h4_statistical_power
from weather_alpha.postmortem.snapshot_materializer import _materialize_h4_heldout_score_rows
from weather_alpha.research.types import ResearchSnapshot

_FORBIDDEN_H4_IMPORT_PREFIXES = (
    "weather_alpha.phase45",
    "weather_alpha.postmortem.snapshot_materializer",
)


def _static_imports(module_name: str) -> set[str]:
    spec = importlib.util.find_spec(module_name)
    assert spec is not None and spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text(encoding="utf-8"))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    return imports


def _transitive_imports(module_name: str) -> set[str]:
    discovered: set[str] = set()
    stack = [module_name]
    while stack:
        current = stack.pop()
        if current in discovered or not current.startswith("weather_alpha."):
            continue
        discovered.add(current)
        if importlib.util.find_spec(current) is None:
            continue
        for imported in _static_imports(current):
            if imported.startswith("weather_alpha.") and imported not in discovered:
                stack.append(imported)
    return discovered


def test_h4_statistical_power_import_graph_is_phase45_free() -> None:
    imports = _transitive_imports("weather_alpha.postmortem.h4_statistical_power")
    forbidden = sorted(
        name
        for name in imports
        if any(
            name.startswith(prefix) or name == prefix for prefix in _FORBIDDEN_H4_IMPORT_PREFIXES
        )
    )
    assert forbidden == [], f"H4 import graph must stay phase45/materializer-free: {forbidden}"


def test_h4_point_brier_exact_decimal_for_p03_y0() -> None:
    from weather_alpha.postmortem.h4_snapshot import point_binary_brier

    assert point_binary_brier(probability=Decimal("0.3"), outcome=0) == Decimal("0.09")


def test_h4_snapshot_source_has_no_float_calls_or_phase4_metrics_import() -> None:
    spec = importlib.util.find_spec("weather_alpha.postmortem.h4_snapshot")
    assert spec is not None and spec.origin is not None
    source = Path(spec.origin).read_text(encoding="utf-8")
    assert "weather_alpha.phase4.metrics" not in source
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "float"
        ):
            raise AssertionError("h4_snapshot must not call float()")


def test_h4_constants_module_has_no_phase45_imports() -> None:
    spec = importlib.util.find_spec("weather_alpha.postmortem.constants")
    assert spec is not None
    module = importlib.import_module("weather_alpha.postmortem.constants")
    source_path = Path(str(spec.origin))
    source = source_path.read_text(encoding="utf-8")
    assert "weather_alpha.phase45" not in source
    assert "snapshot_materializer" not in source
    assert Decimal("0.005") == module.H4_BRIER_PRACTICAL_THRESHOLD


def _snap(token: str, *, city: str = "london", station: str = "EGLC") -> ResearchSnapshot:
    decision = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    return ResearchSnapshot(
        condition_id=f"cond-{token}",
        market_id=None,
        token_id=token,
        city=city,
        station_icao=station,
        event_date="2026-03-01",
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
    event_date: str,
    stage: str,
    settlement_label: str,
    point_forecast_c: float,
    checkpoint: int = 12,
) -> Any:
    from weather_alpha.phase45.rows import Phase45ResearchRow

    decision = datetime.fromisoformat(f"{event_date}T12:00:00+00:00")
    available = decision - timedelta(hours=6)
    return Phase45ResearchRow(
        token_id=token_id,
        event_family_id=event_family_id,
        condition_id=f"cond-{token_id}",
        city="london",
        station="EGLC",
        event_date=event_date,
        checkpoint_lead_hours=checkpoint,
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
        forecast_target_local_date=event_date,
        forecast_model="ecmwf_ifs",
        forecast_source="open_meteo_single_runs",
        point_forecast_grid_local_day_hourly_max_c=point_forecast_c,
        model_derived_forecast_bucket_probability=None,
        probability_missing_reason="UNSCORED",
        probability_label=FORECAST_PROBABILITY_LABEL,
        calibration_scope_id=None,
        training_scope_id="TRAIN_PHASE4_EXPLORATORY_SPLIT",
        stage=stage,
        month=int(event_date[5:7]),
        track_a_forecast_calibration=True,
        t0_left_censored=False,
        t0_uncensored=True,
        track_c_left_censored_cohort=False,
        clob_identity=f"clob:{token_id}:{checkpoint}",
        ecmwf_identity=f"ecmwf:EGLC:{available.strftime('%Y-%m-%dT%H:%M')}",
        clob_content_sha256="c" * 64,
        ecmwf_content_sha256="e" * 64,
        ecmwf_stable_raw_provenance_path=f"historical/raw/open_meteo_single_runs/{event_date}/e.json",
        gamma_stable_raw_provenance_path=f"historical/raw/gamma/{event_date}.json",
        family_token_ids=(token_id,),
    )


def _synthetic_bundle() -> tuple[
    list[Any],
    list[Any],
    dict[str, tuple[ResearchSnapshot, ...]],
    dict[tuple[str, int], dict[str, Any]],
]:
    rows: list[Any] = []
    family_snaps: dict[str, tuple[ResearchSnapshot, ...]] = {}
    market: dict[tuple[str, int], dict[str, Any]] = {}
    train_dates = [f"2026-03-{day:02d}" for day in range(1, 25)]
    val_dates = [f"2026-04-{day:02d}" for day in range(1, 9)]
    test_dates = [f"2026-05-{day:02d}" for day in range(1, 9)]
    for stage, dates in (("train", train_dates), ("validation", val_dates), ("test", test_dates)):
        for index, day in enumerate(dates):
            family = f"event_id:{day}:london"
            forecast = 11.6 + (index % 5) * 0.4
            yes_exact = forecast < 12.5
            token = f"{stage}-{day}-exact"
            rows.append(
                _row(
                    token_id=token,
                    event_family_id=family,
                    event_date=day,
                    stage=stage,
                    settlement_label="Yes" if yes_exact else "No",
                    point_forecast_c=forecast,
                )
            )
            family_snaps[family] = (_snap(token),)
            market[(token, 12)] = {
                "market_probability": 0.35 + (index % 7) * 0.02,
                "track_b_fixed_time_market_alpha": True,
                "track_c_early_market_alpha_primary": False,
                "track_c_left_censored_cohort": False,
            }
    train_val = [r for r in rows if r.stage in {"train", "validation"}]
    heldout = [r for r in rows if r.stage == "test"]
    return train_val, heldout, family_snaps, market


def _snapshot_score_rows(
    train_val: list[Any],
    heldout: list[Any],
    snaps: dict[str, tuple[ResearchSnapshot, ...]],
    market: dict[tuple[str, int], dict[str, Any]],
) -> tuple[tuple[H4ScoreSnapshotRow, ...], dict[str, Any], int]:
    model = fit_train_model(train_val, family_snapshots=snaps)
    scored_tv = apply_selected_policy(
        model,
        train_val,
        family_snapshots=snaps,
        selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
        stages=("train", "validation"),
    )
    scored_test = apply_selected_policy(
        model,
        heldout,
        family_snapshots=snaps,
        selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
        stages=("test",),
    )
    train_comp = _comparable_rows(scored_tv, market_by_token_checkpoint=market, stage="train")
    held_comp = _comparable_rows(scored_test, market_by_token_checkpoint=market, stage="test")
    score_rows = _materialize_h4_heldout_score_rows(train_comp, held_comp)
    canonical = evaluate_phase45_final_analysis(
        train_validation_rows=train_val,
        heldout_rows=heldout,
        family_snapshots=snaps,
        market_by_token_checkpoint=market,
        frozen_selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
        fitted_model=model,
    ).as_dict()
    fma = canonical["forecast_market_analysis"]
    return (
        score_rows,
        fma["incremental"]["deltas"],
        int(fma.get("comparable_labelled_priced_count") or 0),
    )


def test_h4_requires_snapshot_score_rows() -> None:
    with pytest.raises(ValueError, match="non-empty snapshot"):
        evaluate_h4_statistical_power(
            heldout_score_rows=(),
            canonical_heldout_deltas={},
            comparable_labelled_priced_count=0,
            frozen_selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
        )


def test_h4_rejects_non_frozen_pooling_policy() -> None:
    train_val, heldout, snaps, market = _synthetic_bundle()
    score_rows, deltas, count = _snapshot_score_rows(train_val, heldout, snaps, market)
    with pytest.raises(ValueError, match="frozen"):
        evaluate_h4_statistical_power(
            heldout_score_rows=score_rows,
            canonical_heldout_deltas=deltas,
            comparable_labelled_priced_count=count,
            frozen_selected_candidate="global",
        )


def test_h4_deltas_match_canonical_phase45_analysis() -> None:
    train_val, heldout, snaps, market = _synthetic_bundle()
    score_rows, canonical_deltas, count = _snapshot_score_rows(train_val, heldout, snaps, market)
    exact_deltas = {
        H4_TARGET_DELTA_BRIER: canonical_deltas[H4_TARGET_DELTA_BRIER],
        H4_TARGET_DELTA_LOGLOSS: canonical_deltas[H4_TARGET_DELTA_LOGLOSS],
    }
    h4 = evaluate_h4_statistical_power(
        heldout_score_rows=score_rows,
        canonical_heldout_deltas=exact_deltas,
        comparable_labelled_priced_count=count,
        frozen_selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
    )
    assert h4["power_category"] != "UNAVAILABLE"
    point_brier = heldout_incremental_delta_brier_float64(score_rows)
    assert point_brier is not None
    assert h4["float64_point_deltas"][H4_TARGET_DELTA_BRIER] == float64_json_text(point_brier)
    assert h4["reconstruction_provenance"]["pooling_policy_asserted"] is True
    assert h4["controlled_train_only_reconstruction_at_snapshot_materialization"] is True
    assert h4["report_evaluation_refit"] is False
    assert h4["bootstrap_refit"] is False
    assert h4["policy_reselection"] is False
    assert "no_refit_or_reselection" not in h4
    assert (
        h4["reconstruction_provenance"]["bootstrap_scoring_source"]
        == "SNAPSHOT_BOUND_FIXED_PREDICTIONS_NO_REFIT_FLOAT64"
    )
    assert (
        h4["reconstruction_provenance"]["incremental_comparator_fit_location"]
        == "SNAPSHOT_MATERIALIZER_ONLY"
    )
    assert all(row.market_forecast_prediction is not None for row in score_rows)


def test_h4_refuses_canonical_delta_mismatch_before_bootstrap() -> None:
    train_val, heldout, snaps, market = _synthetic_bundle()
    score_rows, canonical_deltas, count = _snapshot_score_rows(train_val, heldout, snaps, market)
    tampered = dict(canonical_deltas)
    tampered[H4_TARGET_DELTA_BRIER] = 0.123456789
    h4 = evaluate_h4_statistical_power(
        heldout_score_rows=score_rows,
        canonical_heldout_deltas=tampered,
        comparable_labelled_priced_count=count,
        frozen_selected_candidate=PHASE45_FROZEN_SELECTED_POLICY,
    )
    assert h4["status"] == "NOT_ESTABLISHED"
    assert h4["float64_reproduction"]["protocol_conflict"]["metric_key"] == (H4_TARGET_DELTA_BRIER)
    assert h4["power_category"] == "UNAVAILABLE"


def test_h4_point_delta_refuses_canonical_off_by_one_ulp_at_1e12() -> None:
    from weather_alpha.postmortem.h4_snapshot_reader import (
        H4Float64ReproductionRefusal,
        verify_h4_float64_point_deltas_match_canonical,
    )

    row = H4ScoreSnapshotRow(
        event_family_id="fam-1",
        outcome=0,
        market_probability=Decimal("0.30"),
        forecast_probability=Decimal("0.40"),
        market_only_baseline_prediction=Decimal("0.50"),
        market_forecast_prediction=Decimal("0.60"),
    )
    point_brier = heldout_incremental_delta_brier_float64([row])
    point_logloss = heldout_incremental_delta_logloss_float64([row])
    assert point_brier is not None and point_logloss is not None
    canonical = {
        H4_TARGET_DELTA_BRIER: json.loads(json.dumps(point_brier + 1e-12)),
        H4_TARGET_DELTA_LOGLOSS: point_logloss,
    }
    with pytest.raises(H4Float64ReproductionRefusal) as exc_info:
        verify_h4_float64_point_deltas_match_canonical([row], canonical)
    diagnostic = exc_info.value.diagnostic
    assert diagnostic["status"] == "NOT_ESTABLISHED"
    assert diagnostic["protocol_conflict"]["exact_json_equality"] is False
    assert diagnostic["protocol_conflict"]["metric_key"] == H4_TARGET_DELTA_BRIER


def test_h4_real_snapshot_float64_reproduction_succeeds() -> None:
    from weather_alpha.postmortem.h4_snapshot_reader import load_h4_score_snapshot_bundle

    snapshot_path = Path("reports/postmortem/snapshots/h4_comparable_score_snapshot.json")
    rows, canonical, count, policy = load_h4_score_snapshot_bundle(snapshot_path)
    h4 = evaluate_h4_statistical_power(
        heldout_score_rows=rows,
        canonical_heldout_deltas=canonical,
        comparable_labelled_priced_count=count,
        frozen_selected_candidate=policy,
    )
    assert h4["status"] == "COMPLETE"
    assert h4["power_category"] == "POSITIVE_EDGE_PLAUSIBLE"
    assert h4["comparable_labelled_priced_count"] == 436
    assert h4["event_family_cluster_count"] == 90
    assert h4["bootstrap"]["replications"] == 2000
    assert h4["bootstrap"]["seed"] == 20260828
    brier = h4["metrics"][H4_TARGET_DELTA_BRIER]
    assert brier["bootstrap_ci"]["status"] == "OK"
    assert brier["bootstrap_ci"]["median"] is not None
    assert brier["P_delta_greater_than_0"]["probability"] == "0.3845"
    assert brier["P_delta_greater_than_practical_threshold"]["probability"] == "0.0935"
    assert h4["float64_point_deltas"][H4_TARGET_DELTA_BRIER] == float64_json_text(
        to_float64_json_canonical(canonical[H4_TARGET_DELTA_BRIER])
    )


def test_h4_decimal_difference_recorded_not_artifact_mismatch() -> None:
    from weather_alpha.postmortem.h4_snapshot_reader import load_h4_score_snapshot_bundle

    rows, canonical, count, policy = load_h4_score_snapshot_bundle(
        Path("reports/postmortem/snapshots/h4_comparable_score_snapshot.json")
    )
    h4 = evaluate_h4_statistical_power(
        heldout_score_rows=rows,
        canonical_heldout_deltas=canonical,
        comparable_labelled_priced_count=count,
        frozen_selected_candidate=policy,
    )
    decimal_report = h4["decimal_comparison"]["metrics"][H4_TARGET_DELTA_BRIER]
    assert decimal_report["decimal_point"] != decimal_report["canonical_float64_json"]
    assert decimal_report["decimal_minus_canonical_float64"] != "0"
    assert h4["status"] == "COMPLETE"
    assert h4["representation_contract"]["float64_json_exact_match"] is True


def test_h4_cluster_bootstrap_resamples_event_families_not_iid_rows() -> None:
    row_a1 = H4ScoreSnapshotRow(
        event_family_id="fam-a",
        outcome=1,
        market_probability=Decimal("0.10"),
        forecast_probability=Decimal("0.90"),
        market_only_baseline_prediction=Decimal("0.90"),
        market_forecast_prediction=Decimal("0.10"),
    )
    row_a2 = H4ScoreSnapshotRow(
        event_family_id="fam-a",
        outcome=1,
        market_probability=Decimal("0.10"),
        forecast_probability=Decimal("0.90"),
        market_only_baseline_prediction=Decimal("0.90"),
        market_forecast_prediction=Decimal("0.10"),
    )
    row_b = H4ScoreSnapshotRow(
        event_family_id="fam-b",
        outcome=0,
        market_probability=Decimal("0.50"),
        forecast_probability=Decimal("0.50"),
        market_only_baseline_prediction=Decimal("0.50"),
        market_forecast_prediction=Decimal("0.50"),
    )
    groups = {"fam-a": [row_a1, row_a2], "fam-b": [row_b]}
    draws = _resample_clustered_rows(groups, replications=8, seed=20260828)
    for draw in draws:
        a_count = sum(1 for row in draw if row.event_family_id == "fam-a")
        b_count = sum(1 for row in draw if row.event_family_id == "fam-b")
        assert a_count % 2 == 0
        assert b_count % 1 == 0
    iid_draw_sizes = {len(draw) for draw in draws}
    assert iid_draw_sizes != {1}


def test_h4_snapshot_reader_refuses_pinned_phase45_final_mismatch() -> None:
    from weather_alpha.postmortem.h4_numerical_contract import (
        assert_phase45_artifact_identity,
    )
    from weather_alpha.postmortem.h4_snapshot_reader import (
        assert_canonical_heldout_deltas_match_pinned_phase45_final,
        load_pinned_phase45_final_canonical_deltas,
    )

    assert_phase45_artifact_identity()
    pinned = load_pinned_phase45_final_canonical_deltas()
    forged = {
        H4_TARGET_DELTA_BRIER: pinned[H4_TARGET_DELTA_BRIER] + 1.0,
        H4_TARGET_DELTA_LOGLOSS: pinned[H4_TARGET_DELTA_LOGLOSS],
    }
    with pytest.raises(ValueError, match=r"canonical metric .* mismatch"):
        assert_canonical_heldout_deltas_match_pinned_phase45_final(forged)


def test_h4_refuses_phase45_artifact_sha_mismatch(tmp_path: Path) -> None:
    import hashlib

    from weather_alpha.postmortem.h4_numerical_contract import assert_phase45_artifact_identity

    forged_root = tmp_path / "phase45"
    forged_root.mkdir()
    final_path = forged_root / "phase45_final.json"
    final_path.write_text(
        '{"forecast_market_analysis":{"incremental":{"deltas":{}}}}', encoding="utf-8"
    )
    contract_path = forged_root / "phase45_method_contract.json"
    contract_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        assert_phase45_artifact_identity(phase45_report_root=forged_root)
    digest = hashlib.sha256(b"tampered").hexdigest()
    with pytest.raises(ValueError, match="hash mismatch"):
        assert_phase45_artifact_identity(
            phase45_report_root=forged_root,
        )
    assert digest != hashlib.sha256(final_path.read_bytes()).hexdigest()
    assert digest != hashlib.sha256(contract_path.read_bytes()).hexdigest()
