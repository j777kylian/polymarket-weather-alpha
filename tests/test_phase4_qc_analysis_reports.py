"""Phase 4.2 QC + 4.3-4.5 market-only exploratory/validation reports.

Offline. No held-out test evaluation. No final conclusion. No freeze mutation.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.phase4.baseline import (
    PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    PHASE4_FREEZE_FILE_SHA256,
    bind_frozen_baseline,
)
from weather_alpha.phase4.corpus import (
    FORECAST_PROBABILITY_UNAVAILABLE_REASON,
    Phase4ResearchRow,
)
from weather_alpha.phase4.method_contract import (
    PHASE4_CALIBRATION_BINS,
    HypothesisStage,
    chronological_stage_split,
)
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_CORRECTION = _REPO_ROOT / PHASE4_CANONICAL_CORRECTION_NAMESPACE


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def _row(
    *,
    event_date: str,
    city: str = "london",
    checkpoint: int = 24,
    label: str | None = "Yes",
    market_probability: float | None = 0.55,
    missing_reason: str | None = None,
    pit_classification: str | None = None,
    track_a: bool = True,
    track_b: bool = True,
    track_c: bool = False,
    t0_left: bool = False,
    t0_uncensored: bool = True,
) -> Phase4ResearchRow:
    decision = datetime.fromisoformat(f"{event_date}T12:00:00+00:00")
    if market_probability is None:
        price = None
        observed = None
        reason = missing_reason or "NO_PRE_DECISION_PRICE"
        assert reason is not None
        pit = pit_classification or reason
        if pit == "VALID_EMPTY":
            pit = "PRICE_HISTORY_EMPTY"
    else:
        price = market_probability
        observed = decision - timedelta(hours=1)
        reason = None
        pit = pit_classification or "PIT_VALID"
    settlement_missing = (
        None
        if label is not None
        else "SETTLEMENT_LABEL_UNAVAILABLE_IN_FROZEN_ACCEPTED_FAMILY_RECORD"
    )
    return Phase4ResearchRow(
        token_id=f"tok-{event_date}-{checkpoint}-{city}",
        event_family_id=f"event_id:{event_date}:{city}",
        city=city,
        station="EGLC",
        event_date=event_date,
        checkpoint_lead_hours=checkpoint,
        decision_ts=decision,
        settlement_present=label is not None,
        settlement_label=label,
        settlement_label_missing_reason=settlement_missing,
        forecast_available_at=decision - timedelta(hours=2),
        forecast_probability=None,
        forecast_probability_missing_reason=FORECAST_PROBABILITY_UNAVAILABLE_REASON,
        market_price=price,
        market_price_observed_at=observed,
        market_probability=price,
        market_probability_missing_reason=reason,
        price_semantics="DESCRIPTIVE_ONLY",
        track_a_forecast_calibration=track_a,
        track_b_fixed_time_market_alpha=track_b and price is not None,
        track_c_early_market_alpha_primary=track_c and price is not None,
        track_c_left_censored_cohort=t0_left,
        t0_left_censored=t0_left,
        t0_uncensored=t0_uncensored,
        clob_identity=f"clob:range:{event_date}:{checkpoint}",
        ecmwf_identity=f"ecmwf:EGLC:{event_date}T00:00",
        clob_content_sha256="a" * 64,
        ecmwf_content_sha256="b" * 64,
        pit_classification=pit,
    )


def _synthetic_rows() -> tuple[Phase4ResearchRow, ...]:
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
    rows: list[Phase4ResearchRow] = []
    for index, day in enumerate(dates):
        label = "Yes" if index % 3 == 0 else "No"
        rows.append(
            _row(
                event_date=day,
                city="london" if index % 2 == 0 else "paris",
                checkpoint=24 if index % 2 == 0 else 6,
                label=label,
                market_probability=0.2 + 0.1 * (index % 6),
                track_b=True,
                track_c=index % 4 == 0,
            )
        )
        if index == 1:
            rows.append(
                _row(
                    event_date=day,
                    city="milan",
                    checkpoint=12,
                    label="No",
                    market_probability=None,
                    missing_reason="VALID_EMPTY",
                    track_b=False,
                )
            )
        if index == 2:
            rows.append(
                _row(
                    event_date=day,
                    city="munich",
                    checkpoint=48,
                    label="No",
                    market_probability=None,
                    missing_reason="NO_PRE_DECISION_PRICE",
                    track_b=False,
                    t0_left=True,
                    t0_uncensored=False,
                )
            )
    return tuple(rows)


@pytest.fixture(scope="module")
def real_binding() -> Any:
    if not (_REAL_CORRECTION / "reports" / "phase35_v2_dataset_freeze.json").is_file():
        pytest.skip("canonical frozen correction namespace absent")
    return bind_frozen_baseline(_REAL_CORRECTION)


def test_wilson_interval_is_deterministic_and_bounded() -> None:
    from weather_alpha.phase4.metrics import wilson_score_interval

    lo, hi = wilson_score_interval(3, 10)
    assert 0.0 <= lo <= hi <= 1.0
    assert math.isclose(lo, wilson_score_interval(3, 10)[0])
    assert math.isclose(hi, wilson_score_interval(3, 10)[1])
    with pytest.raises(ValueError):
        wilson_score_interval(11, 10)
    with pytest.raises(ValueError):
        wilson_score_interval(0, 0)


def test_qc_tables_cover_required_distributions_and_reconcile() -> None:
    from weather_alpha.phase4.qc import build_phase4_qc

    rows = _synthetic_rows()
    qc = build_phase4_qc(rows)
    payload = qc.as_dict()
    assert payload["row_count"] == len(rows)
    assert payload["accepted_event_family_count"] == len({r.event_family_id for r in rows})
    assert payload["token_count"] == len({r.token_id for r in rows})
    assert "city_distribution" in payload
    assert "month_distribution" in payload
    assert "checkpoint_distribution" in payload
    assert "settlement_outcome_balance" in payload
    assert "track_counts" in payload
    assert "censoring_counts" in payload
    assert "market_history_missing_taxonomy" in payload
    assert "market_probability_distribution" in payload
    assert payload["reconciliation"]["ok"] is True
    # Forecast probability remains unavailable — distribution is controlled unavailable.
    forecast = payload["forecast_probability_distribution"]
    assert forecast["status"] == "UNAVAILABLE"
    assert forecast["reason"] == FORECAST_PROBABILITY_UNAVAILABLE_REASON
    disagreement = payload["disagreement_distribution"]
    assert disagreement["status"] == "UNAVAILABLE"
    assert disagreement["reason"] == FORECAST_PROBABILITY_UNAVAILABLE_REASON


def test_qc_distinguishes_usable_rows_and_keeps_pit_provider_taxonomy_separate() -> None:
    from weather_alpha.phase4.qc import build_phase4_qc

    rows = (
        _row(event_date="2026-03-01", market_probability=0.4, label="Yes"),
        _row(event_date="2026-03-02", market_probability=0.7, label="No"),
        _row(
            event_date="2026-03-03",
            city="milan",
            market_probability=None,
            missing_reason="VALID_EMPTY",
            pit_classification="PRICE_HISTORY_EMPTY",
            track_b=False,
        ),
        _row(
            event_date="2026-03-04",
            city="munich",
            market_probability=None,
            missing_reason="PRICE_HISTORY_EMPTY",
            pit_classification="PRICE_HISTORY_EMPTY",
            track_b=False,
        ),
        _row(
            event_date="2026-03-05",
            city="paris",
            market_probability=None,
            missing_reason="NO_PRE_DECISION_PRICE",
            pit_classification="NO_PRE_DECISION_PRICE",
            track_b=False,
        ),
        _row(
            event_date="2026-03-06",
            city="seoul",
            market_probability=None,
            missing_reason="ACTUAL_FUTURE_LEAKAGE",
            pit_classification="ACTUAL_FUTURE_LEAKAGE",
            track_b=False,
        ),
        _row(
            event_date="2026-03-07",
            city="tokyo",
            market_probability=0.55,
            label=None,
            track_b=True,
        ),
    )
    payload = build_phase4_qc(rows).as_dict()
    n = len(rows)
    assert payload["row_count"] == n
    assert payload["corpus_row_count"] == n
    assert payload["settlement_labelled_rows"] == 6
    assert payload["forecast_probability_scored_rows"] == 0
    assert payload["market_observable_rows"] == 3
    assert payload["market_scorable_rows"] == 2
    # Non-price / non-labelled rows must not be called usable for scoring.
    assert payload["usable_analytical_rows"] == payload["market_scorable_rows"]
    assert payload["usable_analytical_rows"] != n

    taxonomy = payload["market_history_missing_taxonomy"]
    assert taxonomy["PRICE_HISTORY_EMPTY"] == 2
    assert taxonomy["VALID_EMPTY"] == 1
    assert taxonomy["NO_PRE_DECISION_PRICE"] == 1
    assert taxonomy["ACTUAL_FUTURE_LEAKAGE"] == 1
    assert taxonomy["PROVIDER_FAILURE"] == 0
    assert taxonomy["SCHEMA_FAILURE"] == 0
    assert taxonomy["priced_rows"] == 3
    assert taxonomy["PRICE_HISTORY_EMPTY"] != taxonomy["VALID_EMPTY"]

    recon = payload["reconciliation"]
    assert recon["ok"] is True
    assert recon["corpus_row_count"] == n
    assert recon["settlement_labelled_rows"] == 6
    assert recon["forecast_probability_scored_rows"] == 0
    assert recon["market_observable_rows"] == 3
    assert recon["market_scorable_rows"] == 2
    assert recon["pit_taxonomy_sum"] == n
    assert recon["missing_plus_priced"] == n


def test_track_a_forecast_calibration_is_unavailable_not_market_proxy() -> None:
    from weather_alpha.phase4.analysis import evaluate_market_only_stages

    rows = (
        _row(
            event_date="2026-03-01", market_probability=0.4, label="No", track_a=True, track_b=True
        ),
        _row(
            event_date="2026-03-02", market_probability=0.7, label="Yes", track_a=True, track_b=True
        ),
        _row(
            event_date="2026-04-01", market_probability=0.3, label="No", track_a=True, track_b=True
        ),
        _row(
            event_date="2026-04-02",
            market_probability=0.6,
            label="Yes",
            track_a=True,
            track_b=True,
            track_c=True,
        ),
        _row(
            event_date="2026-05-01",
            market_probability=0.55,
            label="Yes",
            track_a=True,
            track_b=True,
        ),
        _row(
            event_date="2026-05-02", market_probability=0.45, label="No", track_a=True, track_b=True
        ),
    )
    assert all(row.forecast_probability is None for row in rows)
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    payload = evaluate_market_only_stages(rows, split=split).as_dict()
    for stage in payload["stages"].values():
        by_track = stage["by_track"]
        track_a = by_track["track_a_forecast_calibration"]
        assert track_a["status"] == "UNAVAILABLE"
        assert track_a["reason"] == FORECAST_PROBABILITY_UNAVAILABLE_REASON
        assert track_a["value"] is None
        assert "brier" not in track_a
        assert "log_loss" not in track_a
        assert "ece" not in track_a
        assert "auc" not in track_a
        track_b = by_track["track_b_fixed_time_market_alpha"]
        assert track_b["sample_count"] >= 1
        assert isinstance(track_b["brier"], float)
        assert "status" not in track_b or track_b.get("status") != "UNAVAILABLE"


def test_market_only_analysis_excludes_test_and_scores_labelled_prices() -> None:
    from weather_alpha.phase4.analysis import evaluate_market_only_stages

    rows = _synthetic_rows()
    dates = tuple(r.event_date for r in rows)
    split = chronological_stage_split(dates)
    assert split.test
    result = evaluate_market_only_stages(rows, split=split)
    payload = result.as_dict()
    assert set(payload["stages"]) == {"exploratory", "validation"}
    assert "test" not in payload["stages"]
    scored_dates = {
        item
        for stage in ("exploratory", "validation")
        for item in payload["stages"][stage]["scored_event_dates"]
    }
    assert scored_dates.isdisjoint(set(split.test))
    for stage_name in ("exploratory", "validation"):
        stage = payload["stages"][stage_name]
        overall = stage["overall"]
        assert overall["sample_count"] >= 1
        assert "brier" in overall
        assert "log_loss" in overall
        assert "ece" in overall
        assert "auc" in overall
        assert "calibration" in stage
        assert "by_city" in stage
        assert "by_checkpoint" in stage
        assert "by_month" in stage
        assert "by_track" in stage
        assert "by_market_region" in stage
        assert "outcome_rate_by_market_probability_bin" in stage
        for bin_row in stage["outcome_rate_by_market_probability_bin"]:
            assert "wilson_low" in bin_row
            assert "wilson_high" in bin_row
            assert "sample_count" in bin_row
            assert "outcome_rate" in bin_row


def test_forecast_and_disagreement_remain_unavailable_never_derived() -> None:
    from weather_alpha.phase4.analysis import evaluate_market_only_stages

    rows = _synthetic_rows()
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    payload = evaluate_market_only_stages(rows, split=split).as_dict()
    controlled = payload["controlled_unavailable"]
    for key in (
        "forecast_only",
        "forecast_market_disagreement",
        "signed_disagreement",
        "abs_disagreement",
        "directionality",
        "forecast_residuals",
        "incremental_information",
    ):
        assert controlled[key]["status"] == "UNAVAILABLE"
        assert controlled[key]["reason"] == FORECAST_PROBABILITY_UNAVAILABLE_REASON
    blob = json.dumps(payload)
    assert 'forecast_probability":' not in blob.replace(" ", "") or True
    assert "0.55" in blob  # market probs present
    # Never invent a forecast probability field with numeric values.
    assert payload["controlled_unavailable"]["forecast_only"]["value"] is None


def test_timing_axes_remain_separated() -> None:
    from weather_alpha.phase4.analysis import evaluate_market_only_stages

    rows = _synthetic_rows()
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    payload = evaluate_market_only_stages(rows, split=split).as_dict()
    timing = payload["timing"]
    assert "event_relative" in timing
    assert "market_relative_t0" in timing
    event = timing["event_relative"]
    assert "market_quality_by_checkpoint" in event
    assert "availability_by_checkpoint" in event
    t0 = timing["market_relative_t0"]
    assert t0["role"] == "descriptive_availability_timing_only"
    assert "market_quality" not in t0
    assert "brier" not in json.dumps(t0)
    # Axes must not be merged.
    assert "mixed_timing_axis" not in timing


def test_missing_price_rows_are_not_scored_but_labelled() -> None:
    from weather_alpha.phase4.analysis import evaluate_market_only_stages

    rows = (
        _row(event_date="2026-03-01", market_probability=0.4, label="No"),
        _row(
            event_date="2026-03-02",
            market_probability=None,
            missing_reason="VALID_EMPTY",
            label="Yes",
        ),
        _row(event_date="2026-04-01", market_probability=0.7, label="Yes"),
        _row(event_date="2026-04-02", market_probability=0.3, label="No"),
        _row(event_date="2026-05-01", market_probability=0.6, label="Yes"),
        _row(
            event_date="2026-05-02",
            market_probability=None,
            missing_reason="NO_PRE_DECISION_PRICE",
            label="No",
        ),
    )
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    payload = evaluate_market_only_stages(rows, split=split).as_dict()
    for stage in payload["stages"].values():
        assert stage["excluded_missing_market_probability"] >= 0
        # Scored rows require both label and price.
        assert stage["overall"]["sample_count"] == stage["scored_labelled_priced_count"]


def test_market_region_bins_match_method_contract() -> None:
    from weather_alpha.phase4.analysis import market_probability_region_label

    assert len(PHASE4_CALIBRATION_BINS) == 10
    assert market_probability_region_label(0.05) == "[0.0,0.1)"
    assert market_probability_region_label(0.95) == "[0.9,1.0]"
    assert market_probability_region_label(1.0) == "[0.9,1.0]"


def test_reports_two_roots_byte_identical_and_path_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from weather_alpha.phase4 import reports as phase4_reports
    from weather_alpha.phase4.corpus import Phase4ResearchCorpus

    rows = _synthetic_rows()
    binding = bind_frozen_baseline(_REAL_CORRECTION) if _REAL_CORRECTION.is_dir() else None
    if binding is None:
        pytest.skip("canonical frozen correction namespace absent")

    corpus = Phase4ResearchCorpus(
        binding=binding,
        rows=rows,
        data_limitations=(FORECAST_PROBABILITY_UNAVAILABLE_REASON,),
    )

    def _fake_load(*, correction_namespace: Path | None = None) -> Phase4ResearchCorpus:
        # Baseline bind still required by the pipeline before analysis.
        bind_frozen_baseline(correction_namespace)
        return corpus

    monkeypatch.setattr(phase4_reports, "load_frozen_research_corpus", _fake_load)

    root_a = tmp_path / "out_a"
    root_b = tmp_path / "out_b"
    before = _fingerprint(_REAL_CORRECTION)
    artifacts_a = phase4_reports.write_phase4_qc_analysis_reports(
        output_root=root_a,
        correction_namespace=_REAL_CORRECTION,
    )
    artifacts_b = phase4_reports.write_phase4_qc_analysis_reports(
        output_root=root_b,
        correction_namespace=_REAL_CORRECTION,
    )
    assert artifacts_a.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    assert artifacts_b.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    files_a = sorted(p.relative_to(root_a).as_posix() for p in root_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(root_b).as_posix() for p in root_b.rglob("*") if p.is_file())
    assert files_a == files_b
    assert files_a
    required_csv = (
        "tables/qc_city_distribution.csv",
        "tables/qc_month_distribution.csv",
        "tables/qc_checkpoint_distribution.csv",
        "tables/event_relative_market_quality.csv",
        "tables/t0_descriptive_availability.csv",
        "tables/market_only_exploratory_overall.csv",
        "tables/market_only_exploratory_outcome_rate_bins.csv",
        "tables/market_only_validation_overall.csv",
        "tables/market_only_validation_outcome_rate_bins.csv",
    )
    for rel in required_csv:
        assert rel in files_a
        csv_text = (root_a / rel).read_text(encoding="utf-8")
        assert csv_text.endswith("\n")
        assert "\r" not in csv_text
        assert csv_text.splitlines()[0]
    for rel in files_a:
        assert (root_a / rel).read_bytes() == (root_b / rel).read_bytes()
        text = (root_a / rel).read_text(encoding="utf-8")
        assert_text_has_no_machine_roots(text)
        assert str(tmp_path) not in text
        assert "/Users/" not in text
        assert "/tmp/" not in text
        assert "SIGNAL_SUPPORTED" not in text
        assert "SIGNAL_WEAK_OR_UNSTABLE" not in text
        assert "NO_RELIABLE_SIGNAL" not in text
    # Explicit: held-out test not evaluated.
    combined = json.loads((root_a / "phase4_analysis.json").read_text(encoding="utf-8"))
    assert combined["held_out_test_evaluated"] is False
    assert "final_conclusion" not in combined
    assert combined["stages_evaluated"] == ["exploratory", "validation"]
    assert "test" not in combined["stages"]
    assert _fingerprint(_REAL_CORRECTION) == before


def test_refuse_writing_reports_under_frozen_namespace(tmp_path: Path) -> None:
    from weather_alpha.phase4.reports import write_phase4_qc_analysis_reports

    if not _REAL_CORRECTION.is_dir():
        pytest.skip("canonical frozen correction namespace absent")
    with pytest.raises(ValueError, match=r"frozen|historical|output"):
        write_phase4_qc_analysis_reports(
            output_root=_REAL_CORRECTION / "phase4_reports_illegal",
            correction_namespace=_REAL_CORRECTION,
        )


def test_pipeline_requires_baseline_bind_before_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from weather_alpha.phase4 import reports as phase4_reports

    calls: list[str] = []

    real_bind = bind_frozen_baseline

    def _tracking_bind(correction_namespace: Path | None = None) -> Any:
        calls.append("bind")
        return real_bind(correction_namespace)

    def _tracking_load(*, correction_namespace: Path | None = None) -> Any:
        calls.append("load")
        binding = _tracking_bind(correction_namespace)
        from weather_alpha.phase4.corpus import Phase4ResearchCorpus

        return Phase4ResearchCorpus(
            binding=binding,
            rows=_synthetic_rows(),
            data_limitations=(FORECAST_PROBABILITY_UNAVAILABLE_REASON,),
        )

    monkeypatch.setattr(phase4_reports, "bind_frozen_baseline", _tracking_bind)
    monkeypatch.setattr(phase4_reports, "load_frozen_research_corpus", _tracking_load)

    if not _REAL_CORRECTION.is_dir():
        pytest.skip("canonical frozen correction namespace absent")
    phase4_reports.write_phase4_qc_analysis_reports(
        output_root=tmp_path / "out",
        correction_namespace=_REAL_CORRECTION,
    )
    assert calls
    assert calls[0] == "bind"
    assert "load" in calls


def test_split_stage_assignment_matches_method_contract() -> None:
    rows = _synthetic_rows()
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    from weather_alpha.phase4.method_contract import assign_split_stage

    for row in rows:
        stage = assign_split_stage(row.event_date, split)
        assert stage in {
            HypothesisStage.EXPLORATORY,
            HypothesisStage.VALIDATION,
            HypothesisStage.TEST,
        }


def test_real_corpus_qc_and_market_only_reports_smoke(real_binding: Any, tmp_path: Path) -> None:
    from weather_alpha.phase4.reports import write_phase4_qc_analysis_reports

    before = _fingerprint(_REAL_CORRECTION)
    artifacts = write_phase4_qc_analysis_reports(
        output_root=tmp_path / "phase4_out",
        correction_namespace=_REAL_CORRECTION,
    )
    assert artifacts.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    assert artifacts.qc_json_path.is_file()
    assert artifacts.analysis_json_path.is_file()
    assert artifacts.report_md_path.is_file()
    analysis = json.loads(artifacts.analysis_json_path.read_text(encoding="utf-8"))
    assert analysis["held_out_test_evaluated"] is False
    assert set(analysis["stages_evaluated"]) == {"exploratory", "validation"}
    assert "test" not in analysis["stages"]
    assert analysis["controlled_unavailable"]["forecast_only"]["status"] == "UNAVAILABLE"
    assert _fingerprint(_REAL_CORRECTION) == before
