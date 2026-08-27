"""Phase 4 held-out TEST + final report path (review-approved).

Offline. Market-only held-out after independent review PASS.
No forecast-probability derivation. No execution / PnL. No freeze mutation.
"""

from __future__ import annotations

import hashlib
import json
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
    HypothesisStage,
    chronological_stage_split,
    load_prespecified_method_contract,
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
        pit = reason if reason != "VALID_EMPTY" else "PRICE_HISTORY_EMPTY"
    else:
        price = market_probability
        observed = decision - timedelta(hours=1)
        reason = None
        pit = "PIT_VALID"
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
        track_a_forecast_calibration=True,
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
                t0_left=index == 8,
                t0_uncensored=index != 8,
            )
        )
    return tuple(rows)


def test_preheldout_path_still_excludes_heldout_before_final_api() -> None:
    from weather_alpha.phase4.analysis import evaluate_market_only_stages

    rows = _synthetic_rows()
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    assert split.test
    payload = evaluate_market_only_stages(rows, split=split).as_dict()
    assert payload["held_out_test_evaluated"] is False
    assert "test" not in payload["stages"]
    assert payload["stages_evaluated"] == ["exploratory", "validation"]
    assert "final_conclusion" not in payload


def test_final_analysis_evaluates_heldout_separately_with_robustness() -> None:
    from weather_alpha.phase4.analysis import evaluate_phase4_final_analysis

    rows = _synthetic_rows()
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    payload = evaluate_phase4_final_analysis(rows, split=split).as_dict()

    assert payload["held_out_test_evaluated"] is True
    assert payload["stages_evaluated"] == ["exploratory", "validation", "test"]
    assert set(payload["stages"]) == {"exploratory", "validation", "test"}
    test_stage = payload["stages"]["test"]
    assert test_stage["stage"] == "test"
    assert set(test_stage["scored_event_dates"]).issubset(set(split.test))
    assert test_stage["overall"]["sample_count"] == test_stage["scored_labelled_priced_count"]
    assert "by_city" in test_stage
    assert "by_month" in test_stage
    assert "by_track" in test_stage
    assert "by_checkpoint" in test_stage
    assert "calibration" in test_stage
    assert "outcome_rate_by_market_probability_bin" in test_stage

    # Timing for held-out rows is separate from exploratory/validation timing.
    assert "held_out_timing" in payload
    held_timing = payload["held_out_timing"]
    assert "event_relative" in held_timing
    assert "market_relative_t0" in held_timing
    assert held_timing["market_relative_t0"]["role"] == "descriptive_availability_timing_only"

    robustness = payload["robustness"]
    assert robustness["predeclared_min_bin_samples"] >= 1
    assert "by_city" in robustness
    assert "by_month" in robustness
    assert "track_b_vs_track_c" in robustness
    assert "left_censored_exclusion" in robustness
    assert "probability_bins_min_samples" in robustness
    assert robustness["no_threshold_selection"] is True
    assert robustness["market_only_not_forecast_market_evidence"] is True
    left = robustness["left_censored_exclusion"]
    assert "included_all" in left
    assert "excluded_left_censored" in left
    assert left["retained_scored_count"] <= left["included_all"]["sample_count"]
    assert left["retained_row_count"] + left["excluded_row_count"] == test_stage["stage_row_count"]
    assert isinstance(left["excluded_row_count"], int)


def test_split_isolation_test_never_influences_threshold_or_split() -> None:
    from weather_alpha.phase4.analysis import (
        evaluate_market_only_stages,
        evaluate_phase4_final_analysis,
    )

    rows = _synthetic_rows()
    dates = tuple(r.event_date for r in rows)
    split = chronological_stage_split(dates)
    pre = evaluate_market_only_stages(rows, split=split).as_dict()
    final = evaluate_phase4_final_analysis(rows, split=split).as_dict()

    # Split identity is identical and predeclared — test dates never move earlier stages.
    assert final["split"] == pre["split"] == split.as_dict()
    for stage in ("exploratory", "validation"):
        assert (
            final["stages"][stage]["scored_event_dates"]
            == pre["stages"][stage]["scored_event_dates"]
        )
        assert final["stages"][stage]["overall"] == pre["stages"][stage]["overall"]
    assert set(final["stages"]["test"]["scored_event_dates"]).isdisjoint(
        set(final["stages"]["exploratory"]["scored_event_dates"])
    )
    assert set(final["stages"]["test"]["scored_event_dates"]).isdisjoint(
        set(final["stages"]["validation"]["scored_event_dates"])
    )
    # No threshold selection artifact from held-out.
    assert final["robustness"]["no_threshold_selection"] is True
    assert "selected_threshold" not in final
    assert final.get("selected_threshold") is None


def test_forecast_claims_remain_unavailable_and_conclusion_is_evidence_limited() -> None:
    from weather_alpha.phase4.analysis import evaluate_phase4_final_analysis

    rows = _synthetic_rows()
    split = chronological_stage_split(tuple(r.event_date for r in rows))
    payload = evaluate_phase4_final_analysis(rows, split=split).as_dict()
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
        assert controlled[key]["value"] is None

    track_a = payload["stages"]["test"]["by_track"]["track_a_forecast_calibration"]
    assert track_a["status"] == "UNAVAILABLE"
    assert track_a["reason"] == FORECAST_PROBABILITY_UNAVAILABLE_REASON

    conclusion = payload["final_conclusion"]
    assert conclusion["decision"] == "NO_RELIABLE_SIGNAL"
    assert conclusion["evidence_limitation"] is True
    assert conclusion["not_a_claim_forecasts_have_no_value"] is True
    assert conclusion["market_only_not_forecast_market_signal_evidence"] is True
    assert FORECAST_PROBABILITY_UNAVAILABLE_REASON in conclusion["basis"]
    assert "research_only" in conclusion
    assert conclusion["research_only"] is True
    assert conclusion["no_execution"] is True

    inventory = payload["hypothesis_inventory"]
    contract = load_prespecified_method_contract()
    assert inventory == [item.as_dict() for item in contract.hypotheses]
    assert any(item["stage"] == HypothesisStage.TEST.value for item in inventory)


def test_final_reports_two_roots_deterministic_and_path_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from weather_alpha.phase4 import reports as phase4_reports
    from weather_alpha.phase4.corpus import Phase4ResearchCorpus

    if not _REAL_CORRECTION.is_dir():
        pytest.skip("canonical frozen correction namespace absent")

    rows = _synthetic_rows()
    binding = bind_frozen_baseline(_REAL_CORRECTION)
    corpus = Phase4ResearchCorpus(
        binding=binding,
        rows=rows,
        data_limitations=(FORECAST_PROBABILITY_UNAVAILABLE_REASON,),
    )

    def _fake_load(*, correction_namespace: Path | None = None) -> Phase4ResearchCorpus:
        bind_frozen_baseline(correction_namespace)
        return corpus

    monkeypatch.setattr(phase4_reports, "load_frozen_research_corpus", _fake_load)

    root_a = tmp_path / "final_a"
    root_b = tmp_path / "final_b"
    before = _fingerprint(_REAL_CORRECTION)
    artifacts_a = phase4_reports.write_phase4_final_reports(
        output_root=root_a,
        correction_namespace=_REAL_CORRECTION,
    )
    artifacts_b = phase4_reports.write_phase4_final_reports(
        output_root=root_b,
        correction_namespace=_REAL_CORRECTION,
    )
    assert artifacts_a.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    assert artifacts_b.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    files_a = sorted(p.relative_to(root_a).as_posix() for p in root_a.rglob("*") if p.is_file())
    files_b = sorted(p.relative_to(root_b).as_posix() for p in root_b.rglob("*") if p.is_file())
    assert files_a == files_b
    assert "phase4_final.json" in files_a
    assert "phase4_final.md" in files_a
    required_csv = (
        "tables/market_only_test_overall.csv",
        "tables/market_only_test_outcome_rate_bins.csv",
        "tables/held_out_robustness.csv",
        "tables/held_out_event_relative_market_quality.csv",
        "tables/held_out_t0_descriptive_availability.csv",
        "tables/event_relative_market_quality.csv",
        "tables/t0_descriptive_availability.csv",
        "tables/qc_city_distribution.csv",
        "tables/qc_month_distribution.csv",
        "tables/qc_checkpoint_distribution.csv",
    )
    for rel in required_csv:
        assert rel in files_a
        csv_text = (root_a / rel).read_text(encoding="utf-8")
        assert csv_text.endswith("\n")
        assert "\r" not in csv_text
        assert csv_text.splitlines()[0]  # deterministic non-empty header
    for rel in files_a:
        assert (root_a / rel).read_bytes() == (root_b / rel).read_bytes()
        text = (root_a / rel).read_text(encoding="utf-8")
        assert_text_has_no_machine_roots(text)
        assert str(tmp_path) not in text
        assert "/Users/" not in text
        assert "/tmp/" not in text

    final = json.loads((root_a / "phase4_final.json").read_text(encoding="utf-8"))
    assert final["held_out_test_evaluated"] is True
    assert final["final_conclusion"]["decision"] == "NO_RELIABLE_SIGNAL"
    assert "test" in final["stages"]
    assert final["baseline"]["FREEZE_FILE_SHA256"] == PHASE4_FREEZE_FILE_SHA256
    md = (root_a / "phase4_final.md").read_text(encoding="utf-8")
    assert "NO_RELIABLE_SIGNAL" in md
    assert "evidence limitation" in md.lower() or "evidence_limitation" in md
    assert "not a claim" in md.lower()
    assert "DESCRIPTIVE_ONLY" in md or "research-only" in md.lower()
    assert FORECAST_PROBABILITY_UNAVAILABLE_REASON in md
    assert _fingerprint(_REAL_CORRECTION) == before


def test_final_pipeline_requires_baseline_bind_and_refuses_frozen_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from weather_alpha.phase4 import reports as phase4_reports

    if not _REAL_CORRECTION.is_dir():
        pytest.skip("canonical frozen correction namespace absent")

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

    phase4_reports.write_phase4_final_reports(
        output_root=tmp_path / "out",
        correction_namespace=_REAL_CORRECTION,
    )
    assert calls[0] == "bind"
    assert "load" in calls

    with pytest.raises(ValueError, match=r"frozen|historical|output"):
        phase4_reports.write_phase4_final_reports(
            output_root=_REAL_CORRECTION / "phase4_final_illegal",
            correction_namespace=_REAL_CORRECTION,
        )


def test_real_corpus_final_heldout_smoke(tmp_path: Path) -> None:
    from weather_alpha.phase4.reports import write_phase4_final_reports

    if not (_REAL_CORRECTION / "reports" / "phase35_v2_dataset_freeze.json").is_file():
        pytest.skip("canonical frozen correction namespace absent")
    before = _fingerprint(_REAL_CORRECTION)
    artifacts = write_phase4_final_reports(
        output_root=tmp_path / "phase4_final_out",
        correction_namespace=_REAL_CORRECTION,
    )
    assert artifacts.baseline_freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    final = json.loads(artifacts.final_json_path.read_text(encoding="utf-8"))
    assert final["held_out_test_evaluated"] is True
    assert final["final_conclusion"]["decision"] == "NO_RELIABLE_SIGNAL"
    assert final["stages"]["test"]["stage_row_count"] == final["held_out_test_row_count"]
    assert final["controlled_unavailable"]["incremental_information"]["status"] == "UNAVAILABLE"
    assert final["hypothesis_inventory"]
    assert _fingerprint(_REAL_CORRECTION) == before
