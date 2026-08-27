"""Phase45 held-out TEST + final analysis package (review-authorized).

Offline. Reuses frozen TRAIN+VALIDATION selected pooling policy exactly.
No posttest retuning, refit, or method changes. No execution / PnL.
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
from weather_alpha.phase4.method_contract import PHASE4_DISAGREEMENT_BINS, PHASE4_EVENT_TIMING_HOURS
from weather_alpha.phase4.metrics import PHASE4_SAFE_EPSILON
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots
from weather_alpha.phase45.method_contract import (
    FORECAST_PROBABILITY_LABEL,
    PHASE45_POOLING_ORDER,
    load_prespecified_method_contract,
)
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID, OUTCOME_ID
from weather_alpha.research.types import ResearchSnapshot

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_CORRECTION = _REPO_ROOT / PHASE4_CANONICAL_CORRECTION_NAMESPACE
_FROZEN_SELECTED = "city"
_CONCLUSION_SET = {
    "A_INCREMENTAL_SIGNAL_SUPPORTED",
    "B_FORECAST_VALID_BUT_INCREMENTAL_SIGNAL_WEAK",
    "C_PROBABILIZATION_VALID_SIGNAL_UNSTABLE",
    "D_NO_RELIABLE_INCREMENTAL_SIGNAL",
    "E_PROBABILIZATION_NOT_ESTABLISHED",
}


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
    return ResearchSnapshot(
        condition_id=f"cond-{token}",
        market_id=None,
        token_id=token,
        city=city,
        station_icao=station,
        event_date=event_date,
        bucket_label=label,
        bucket_kind=kind,
        temperature_celsius_min=native_min,
        temperature_celsius_max=native_max,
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
    bucket_label: str = "12°C",
    bucket_kind: str = "exact",
    unit: str = "C",
    native_min: float | None = 12.0,
    native_max: float | None = 12.0,
    month: int | None = None,
    probability: float | None = None,
    probability_missing: str | None = None,
    t0_left: bool = False,
    track_c_left: bool = False,
    family_tokens: tuple[str, ...] | None = None,
) -> Any:
    from weather_alpha.phase45.rows import Phase45ResearchRow

    decision = datetime.fromisoformat(f"{event_date}T12:00:00+00:00")
    available = decision - timedelta(hours=6)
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
        model_derived_forecast_bucket_probability=probability,
        probability_missing_reason=probability_missing,
        probability_label=FORECAST_PROBABILITY_LABEL,
        calibration_scope_id=_FROZEN_SELECTED if probability is not None else None,
        training_scope_id="TRAIN_PHASE4_EXPLORATORY_SPLIT",
        stage=stage,
        month=month if month is not None else int(event_date[5:7]),
        track_a_forecast_calibration=True,
        t0_left_censored=t0_left,
        t0_uncensored=not t0_left,
        track_c_left_censored_cohort=track_c_left,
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


def _synthetic_train_val_test() -> tuple[tuple[Any, ...], dict[str, tuple[ResearchSnapshot, ...]]]:
    rows: list[Any] = []
    train_dates = [f"2026-03-{day:02d}" for day in range(1, 25)]
    val_dates = [f"2026-04-{day:02d}" for day in range(1, 9)]
    test_dates = [f"2026-05-{day:02d}" for day in range(1, 9)]
    cities = (("london", "EGLC"), ("paris", "LFPG"))
    for stage, dates in (
        ("train", train_dates),
        ("validation", val_dates),
        ("test", test_dates),
    ):
        for index, day in enumerate(dates):
            for city, station in cities:
                family = f"event_id:{day}:{city}"
                forecast = 11.6 + (index % 5) * 0.4
                yes_exact = forecast < 12.5
                for checkpoint in (48, 24, 12, 6, 3, 1):
                    rows.append(
                        _row(
                            token_id=f"{city}-{day}-exact-{checkpoint}",
                            event_family_id=family,
                            event_date=day,
                            city=city,
                            station=station,
                            checkpoint=checkpoint,
                            settlement_label="Yes" if yes_exact else "No",
                            stage=stage,
                            point_forecast_c=forecast,
                            family_tokens=(
                                f"{city}-{day}-exact-{checkpoint}",
                                f"{city}-{day}-above-{checkpoint}",
                            ),
                        )
                    )
                    rows.append(
                        _row(
                            token_id=f"{city}-{day}-above-{checkpoint}",
                            event_family_id=family,
                            event_date=day,
                            city=city,
                            station=station,
                            checkpoint=checkpoint,
                            settlement_label="No" if yes_exact else "Yes",
                            stage=stage,
                            point_forecast_c=forecast,
                            bucket_label="13°C or higher",
                            bucket_kind="above",
                            native_min=13.0,
                            native_max=None,
                            family_tokens=(
                                f"{city}-{day}-exact-{checkpoint}",
                                f"{city}-{day}-above-{checkpoint}",
                            ),
                        )
                    )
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
    return tuple(rows), snaps


def _market_map_for(rows: tuple[Any, ...]) -> dict[tuple[str, int], dict[str, Any]]:
    out: dict[tuple[str, int], dict[str, Any]] = {}
    for index, row in enumerate(rows):
        if row.stage == "test" and index % 7 == 0:
            out[(row.token_id, row.checkpoint_lead_hours)] = {
                "market_probability": None,
                "market_probability_missing_reason": "NO_PRE_DECISION_PRICE",
                "track_b_fixed_time_market_alpha": False,
                "track_c_early_market_alpha_primary": False,
                "track_c_left_censored_cohort": row.track_c_left_censored_cohort,
            }
            continue
        p = 0.15 + 0.05 * (index % 10)
        out[(row.token_id, row.checkpoint_lead_hours)] = {
            "market_probability": p,
            "market_probability_missing_reason": None,
            "track_b_fixed_time_market_alpha": True,
            "track_c_early_market_alpha_primary": index % 5 == 0,
            "track_c_left_censored_cohort": row.track_c_left_censored_cohort,
        }
    return out


def test_heldout_loader_refuses_without_explicit_authorization() -> None:
    from weather_alpha.phase45.rows import build_phase45_heldout_rows_from_frozen_baseline

    with pytest.raises(ValueError, match=r"authoriz|held.?out|refus"):
        build_phase45_heldout_rows_from_frozen_baseline(authorize_heldout_evaluation=False)


def test_heldout_cannot_modify_selected_policy() -> None:
    from weather_alpha.phase45.analysis import evaluate_phase45_final_analysis
    from weather_alpha.phase45.validation import (
        evaluate_candidates_on_validation,
        fit_train_model,
        select_and_freeze_policy,
    )

    rows, snaps = _synthetic_train_val_test()
    model = fit_train_model(rows, family_snapshots=snaps)
    scores = evaluate_candidates_on_validation(model, rows, family_snapshots=snaps)
    selected = select_and_freeze_policy(scores)
    assert selected in PHASE45_POOLING_ORDER

    poisoned_scores = {
        candidate: {"n": 100, "logloss": 0.01, "brier": 0.01} for candidate in PHASE45_POOLING_ORDER
    }
    # Held-out path must accept the frozen policy and ignore any attempt to re-rank.
    payload = evaluate_phase45_final_analysis(
        train_validation_rows=[row for row in rows if row.stage != "test"],
        heldout_rows=[row for row in rows if row.stage == "test"],
        family_snapshots=snaps,
        market_by_token_checkpoint=_market_map_for(rows),
        frozen_selected_candidate=selected,
        candidate_scores_for_attack=poisoned_scores,
    ).as_dict()
    assert payload["selected_candidate"] == selected
    assert payload["selected_candidate_source"] == "FROZEN_FROM_TRAIN_VALIDATION"
    assert payload["held_out_policy_reselection_attempted"] is False
    assert "test" not in json.dumps(payload.get("candidate_scores") or {})


def test_heldout_outputs_separate_and_no_model_refit() -> None:
    from weather_alpha.phase45.analysis import evaluate_phase45_final_analysis
    from weather_alpha.phase45.probabilization import EmpiricalBucketOrdinalModel
    from weather_alpha.phase45.validation import fit_train_model

    rows, snaps = _synthetic_train_val_test()
    model = fit_train_model(rows, family_snapshots=snaps)
    assert isinstance(model, EmpiricalBucketOrdinalModel)
    baseline = model.pool_yes_rates()

    payload = evaluate_phase45_final_analysis(
        train_validation_rows=[row for row in rows if row.stage != "test"],
        heldout_rows=[row for row in rows if row.stage == "test"],
        family_snapshots=snaps,
        market_by_token_checkpoint=_market_map_for(rows),
        frozen_selected_candidate=_FROZEN_SELECTED,
        fitted_model=model,
    ).as_dict()

    assert payload["held_out_test_evaluated"] is True
    assert payload["model_refit_on_heldout"] is False
    assert model.pool_yes_rates() == baseline
    assert "forecast_market_analysis" in payload
    assert "timing_analysis" in payload
    assert "robustness" in payload
    fma = payload["forecast_market_analysis"]
    assert "forecast_only" in fma
    assert "market_only" in fma
    assert "disagreement" in fma
    assert "incremental" in fma
    # Held-out metrics live under held-out keys, not mixed into train validation.
    assert fma["stage"] == "test"
    assert payload["stages_evaluated"] == ["train", "validation", "test"]


def test_forecast_market_disagreement_incremental_computations() -> None:
    from weather_alpha.phase45.analysis import evaluate_phase45_final_analysis

    rows, snaps = _synthetic_train_val_test()
    payload = evaluate_phase45_final_analysis(
        train_validation_rows=[row for row in rows if row.stage != "test"],
        heldout_rows=[row for row in rows if row.stage == "test"],
        family_snapshots=snaps,
        market_by_token_checkpoint=_market_map_for(rows),
        frozen_selected_candidate=_FROZEN_SELECTED,
    ).as_dict()

    fma = payload["forecast_market_analysis"]
    comparable = fma["comparable_labelled_priced_count"]
    assert comparable > 0
    assert fma["forecast_only"]["sample_count"] == comparable
    assert fma["market_only"]["sample_count"] == comparable

    disagreement = fma["disagreement"]
    assert "signed" in disagreement
    assert "absolute" in disagreement
    assert "forecast_over_market" in disagreement
    assert "market_over_forecast" in disagreement
    assert "outcome_rate_by_signed_bin" in disagreement
    assert len(disagreement["outcome_rate_by_signed_bin"]) == len(PHASE4_DISAGREEMENT_BINS)
    assert "forecast_residual" in disagreement
    assert "market_residual" in disagreement

    incremental = fma["incremental"]
    assert incremental["coefficients_fit_stage"] == "train"
    assert "market_only_baseline" in incremental
    assert "market_plus_forecast" in incremental
    assert "market_plus_disagreement" in incremental
    for key in ("market_only_baseline", "market_plus_forecast", "market_plus_disagreement"):
        block = incremental[key]
        assert "heldout_brier" in block
        assert "heldout_log_loss" in block
        assert block["status"] in {"OK", "UNAVAILABLE"}


def test_timing_and_robustness_contracts() -> None:
    from weather_alpha.phase45.analysis import evaluate_phase45_final_analysis

    rows, snaps = _synthetic_train_val_test()
    payload = evaluate_phase45_final_analysis(
        train_validation_rows=[row for row in rows if row.stage != "test"],
        heldout_rows=[row for row in rows if row.stage == "test"],
        family_snapshots=snaps,
        market_by_token_checkpoint=_market_map_for(rows),
        frozen_selected_candidate=_FROZEN_SELECTED,
    ).as_dict()

    timing = payload["timing_analysis"]
    assert timing["event_relative"]["axis"] == "EVENT_RELATIVE_TIME"
    assert timing["event_relative"]["event_timing_hours"] == list(PHASE4_EVENT_TIMING_HOURS)
    for hour in PHASE4_EVENT_TIMING_HOURS:
        assert str(hour) in timing["event_relative"]["by_checkpoint"]
    assert timing["market_relative_t0"]["role"] == "descriptive_availability_timing_only"
    assert timing["market_relative_t0"]["axis"] == "MARKET_RELATIVE_TIME"
    assert "event_relative" not in json.dumps(timing["market_relative_t0"])

    robustness = payload["robustness"]
    for key in (
        "temporal_heldout",
        "leave_one_city_out",
        "by_city",
        "by_lead",
        "by_month",
        "track_b_vs_track_c",
        "left_censored_exclusion",
        "missing_price_conditional",
        "missing_probability_conditional",
        "selected_pooling_policy",
    ):
        assert key in robustness
    assert robustness["selected_pooling_policy"]["selected_candidate"] == _FROZEN_SELECTED
    assert robustness["no_threshold_selection"] is True
    assert robustness["no_p_hacking"] is True


def test_conclusion_derived_from_criteria_exactly_one() -> None:
    from weather_alpha.phase45.analysis import (
        evaluate_phase45_final_analysis,
        select_phase45_final_conclusion,
    )

    rows, snaps = _synthetic_train_val_test()
    payload = evaluate_phase45_final_analysis(
        train_validation_rows=[row for row in rows if row.stage != "test"],
        heldout_rows=[row for row in rows if row.stage == "test"],
        family_snapshots=snaps,
        market_by_token_checkpoint=_market_map_for(rows),
        frozen_selected_candidate=_FROZEN_SELECTED,
    ).as_dict()

    conclusion = payload["final_conclusion"]
    assert conclusion["decision"] in _CONCLUSION_SET
    assert conclusion["research_only"] is True
    assert conclusion["no_execution"] is True
    assert "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY" in conclusion["capability_c_caveat"]
    assert "grid-to-station" in conclusion["capability_c_caveat"].lower() or (
        "GRID" in conclusion["capability_c_caveat"]
    )

    # Re-deriving from the same machine criteria must be stable and single-valued.
    again = select_phase45_final_conclusion(
        payload["forecast_market_analysis"], payload["robustness"]
    )
    assert again["decision"] == conclusion["decision"]
    assert again["decision"] in _CONCLUSION_SET


def test_hypothesis_inventory_complete_from_contract() -> None:
    from weather_alpha.phase45.analysis import evaluate_phase45_final_analysis

    contract = load_prespecified_method_contract()
    rows, snaps = _synthetic_train_val_test()
    payload = evaluate_phase45_final_analysis(
        train_validation_rows=[row for row in rows if row.stage != "test"],
        heldout_rows=[row for row in rows if row.stage == "test"],
        family_snapshots=snaps,
        market_by_token_checkpoint=_market_map_for(rows),
        frozen_selected_candidate=_FROZEN_SELECTED,
    ).as_dict()
    inventory = payload["hypothesis_inventory"]
    assert len(inventory) == len(contract.hypotheses)
    ids = {item["hypothesis_id"] for item in inventory}
    assert ids == {item.hypothesis_id for item in contract.hypotheses}
    assert any(item["stage"] == "test" for item in inventory)


def test_final_reports_two_roots_deterministic_and_path_safe(tmp_path: Path) -> None:
    from weather_alpha.phase45 import reports as phase45_reports

    rows, snaps = _synthetic_train_val_test()
    binding: dict[str, Any] = {
        "FREEZE_FILE_SHA256": PHASE4_FREEZE_FILE_SHA256,
        "CANONICAL_CORRECTION_NAMESPACE": PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    }
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    train_validation_rows = [row for row in rows if row.stage != "test"]
    heldout_rows = [row for row in rows if row.stage == "test"]
    market_map = _market_map_for(rows)
    artifacts_a = phase45_reports.write_phase45_final_package(
        output_root=root_a,
        train_validation_rows=train_validation_rows,
        heldout_rows=heldout_rows,
        family_snapshots=snaps,
        market_by_token_checkpoint=market_map,
        frozen_selected_candidate=_FROZEN_SELECTED,
        baseline_freeze_file_sha256=PHASE4_FREEZE_FILE_SHA256,
        source_binding=binding,
        authorize_heldout_evaluation=True,
    )
    phase45_reports.write_phase45_final_package(
        output_root=root_b,
        train_validation_rows=train_validation_rows,
        heldout_rows=heldout_rows,
        family_snapshots=snaps,
        market_by_token_checkpoint=market_map,
        frozen_selected_candidate=_FROZEN_SELECTED,
        baseline_freeze_file_sha256=PHASE4_FREEZE_FILE_SHA256,
        source_binding=binding,
        authorize_heldout_evaluation=True,
    )
    assert artifacts_a.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    files_a = sorted(p.relative_to(root_a).as_posix() for p in root_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(root_b).as_posix() for p in root_b.rglob("*") if p.is_file())
    assert files_a == files_b
    required = {
        "evidence_capability.json",
        "evidence_capability.md",
        "phase45_method_contract.json",
        "probabilization_qc.json",
        "probabilization_validation.json",
        "forecast_market_analysis.json",
        "timing_analysis.json",
        "robustness.json",
        "hypothesis_inventory.json",
        "phase45_final.json",
        "phase45_final.md",
    }
    assert required.issubset(set(files_a))
    assert any(name.startswith("tables/") and name.endswith(".csv") for name in files_a)
    assert any(name.startswith("tables/") and name.endswith(".json") for name in files_a)
    for rel in files_a:
        assert (root_a / rel).read_bytes() == (root_b / rel).read_bytes()
        text = (root_a / rel).read_text(encoding="utf-8")
        assert_text_has_no_machine_roots(text)
        assert str(tmp_path) not in text
        assert "/Users/" not in text
        assert "/tmp/" not in text
    final = json.loads((root_a / "phase45_final.json").read_text(encoding="utf-8"))
    assert final["held_out_test_evaluated"] is True
    assert final["final_conclusion"]["decision"] in _CONCLUSION_SET
    assert final["selected_candidate"] == _FROZEN_SELECTED
    assert final["epsilon"] == PHASE4_SAFE_EPSILON
    assert _fingerprint(root_a) == _fingerprint(root_b)


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_real_heldout_loader_scope_and_expected_counts() -> None:
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase4.method_contract import chronological_stage_split
    from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
    from weather_alpha.phase45.rows import build_phase45_heldout_rows_from_frozen_baseline

    binding = bind_frozen_baseline()
    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    dates = tuple(sorted({str(cell["date"]) for cell in expected if cell.get("date")}))
    split = chronological_stage_split(dates)
    assert len(split.test) == 18
    test_cells = [
        cell
        for cell in expected
        if isinstance(cell, dict) and str(cell.get("date") or "") in set(split.test)
    ]
    assert len(test_cells) == 570

    heldout = build_phase45_heldout_rows_from_frozen_baseline(authorize_heldout_evaluation=True)
    assert {row.stage for row in heldout.rows} == {"test"}
    assert len({row.event_date for row in heldout.rows}) == 18
    assert all(row.event_date in set(split.test) for row in heldout.rows)
    # Actual eligible Phase45 rows are evidence-derived — not assumed equal to 570.
    assert len(heldout.rows) > 0
    assert heldout.expected_test_cell_count == 570
    assert heldout.heldout_event_date_count == 18


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_real_final_package_smoke(tmp_path: Path) -> None:
    from weather_alpha.phase45.reports import write_phase45_final_package_from_frozen_baseline

    out = tmp_path / "phase45_final_real"
    artifacts = write_phase45_final_package_from_frozen_baseline(
        output_root=out,
        authorize_heldout_evaluation=True,
    )
    final = json.loads(artifacts.final_json_path.read_text(encoding="utf-8"))
    assert final["held_out_test_evaluated"] is True
    assert final["held_out_expected_cell_count"] == 570
    assert final["held_out_event_date_count"] == 18
    assert final["selected_candidate"] == _FROZEN_SELECTED
    assert final["final_conclusion"]["decision"] in _CONCLUSION_SET
    assert final["model_refit_on_heldout"] is False
    contract = json.loads((out / "phase45_method_contract.json").read_text(encoding="utf-8"))
    assert contract["version"] == load_prespecified_method_contract().version
    capability = json.loads((out / "evidence_capability.json").read_text(encoding="utf-8"))
    # Final package may emit full inventory capability audit.
    assert capability["expected_cell_count"] == 2640
    assert capability["held_out_settlement_labels_not_accessed"] is False
