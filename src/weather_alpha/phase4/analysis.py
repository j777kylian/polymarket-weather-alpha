"""Phase 4.3-4.5 MARKET-ONLY analysis + review-approved held-out finalization.

Forecast probability remains a controlled UNAVAILABLE limitation.
`evaluate_market_only_stages` never scores held-out TEST rows.
`evaluate_phase4_final_analysis` scores TEST only on the review-approved path.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from weather_alpha.phase4.corpus import (
    FORECAST_PROBABILITY_UNAVAILABLE_REASON,
    Phase4ResearchRow,
)
from weather_alpha.phase4.method_contract import (
    PHASE4_CALIBRATION_BINS,
    PHASE4_EVENT_TIMING_HOURS,
    ChronologicalStageSplit,
    HypothesisStage,
    assign_split_stage,
    chronological_stage_split,
    load_prespecified_method_contract,
)
from weather_alpha.phase4.metrics import (
    MetricUnavailable,
    assign_bin,
    binary_auc,
    binary_brier,
    binary_log_loss,
    expected_calibration_error,
    wilson_score_interval,
)

# Predeclared robustness filter (not tuned on held-out).
PHASE4_MIN_BIN_SAMPLES = 5
PHASE4_FINAL_CONCLUSION = "NO_RELIABLE_SIGNAL"
PHASE4_CONCLUSION_BASIS = (
    "No frozen probabilistic forecast evidence exists to evaluate the primary "
    "incremental forecast-vs-market/disagreement hypothesis "
    f"({FORECAST_PROBABILITY_UNAVAILABLE_REASON})."
)


def _unavailable(reason: str = FORECAST_PROBABILITY_UNAVAILABLE_REASON) -> dict[str, Any]:
    return {"reason": reason, "status": "UNAVAILABLE", "value": None}


def settlement_label_to_outcome(label: str) -> int:
    if label == "Yes":
        return 1
    if label == "No":
        return 0
    raise ValueError(f"unsupported settlement label {label!r}")


def market_probability_region_label(probability: float) -> str:
    index = assign_bin(probability, PHASE4_CALIBRATION_BINS)
    lo, hi = PHASE4_CALIBRATION_BINS[index]
    last = index == len(PHASE4_CALIBRATION_BINS) - 1
    return f"[{lo},{hi}]" if last else f"[{lo},{hi})"


def _metric_value(value: float | MetricUnavailable) -> dict[str, Any]:
    if isinstance(value, MetricUnavailable):
        return {"reason": value.reason, "status": "UNAVAILABLE", "value": None}
    return {"status": "OK", "value": value}


def _score_bundle(probs: list[float], outcomes: list[int]) -> dict[str, Any]:
    if not probs:
        return {
            "auc": _metric_value(MetricUnavailable(reason="auc_unavailable_empty")),
            "brier": None,
            "ece": None,
            "log_loss": None,
            "sample_count": 0,
        }
    auc = binary_auc(probs, outcomes)
    return {
        "auc": _metric_value(auc),
        "brier": binary_brier(probs, outcomes),
        "ece": expected_calibration_error(probs, outcomes, bins=PHASE4_CALIBRATION_BINS),
        "log_loss": binary_log_loss(probs, outcomes),
        "sample_count": len(probs),
    }


def _calibration_table(probs: list[float], outcomes: list[int]) -> list[dict[str, Any]]:
    buckets: list[list[tuple[float, int]]] = [[] for _ in PHASE4_CALIBRATION_BINS]
    for prob, outcome in zip(probs, outcomes, strict=True):
        buckets[assign_bin(prob, PHASE4_CALIBRATION_BINS)].append((prob, outcome))
    rows: list[dict[str, Any]] = []
    for index, ((lo, hi), bucket) in enumerate(zip(PHASE4_CALIBRATION_BINS, buckets, strict=True)):
        last = index == len(PHASE4_CALIBRATION_BINS) - 1
        label = f"[{lo},{hi}]" if last else f"[{lo},{hi})"
        n = len(bucket)
        if n == 0:
            rows.append(
                {
                    "avg_predicted": None,
                    "bin": label,
                    "outcome_rate": None,
                    "sample_count": 0,
                    "wilson_high": None,
                    "wilson_low": None,
                }
            )
            continue
        successes = sum(item[1] for item in bucket)
        avg_p = sum(item[0] for item in bucket) / n
        rate = successes / n
        low, high = wilson_score_interval(successes, n)
        rows.append(
            {
                "avg_predicted": avg_p,
                "bin": label,
                "outcome_rate": rate,
                "sample_count": n,
                "wilson_high": high,
                "wilson_low": low,
            }
        )
    return rows


def _outcome_rate_bins(probs: list[float], outcomes: list[int]) -> list[dict[str, Any]]:
    return _calibration_table(probs, outcomes)


def _stratified(
    rows: Sequence[Phase4ResearchRow],
    *,
    key_fn: Callable[[Phase4ResearchRow], str],
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[Phase4ResearchRow]] = defaultdict(list)
    for row in rows:
        groups[key_fn(row)].append(row)
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(groups):
        probs, outcomes = _extract_scored(groups[key])
        out[key] = _score_bundle(probs, outcomes)
    return out


def _extract_scored(rows: Sequence[Phase4ResearchRow]) -> tuple[list[float], list[int]]:
    probs: list[float] = []
    outcomes: list[int] = []
    for row in rows:
        if row.market_probability is None or row.settlement_label is None:
            continue
        probs.append(float(row.market_probability))
        outcomes.append(settlement_label_to_outcome(str(row.settlement_label)))
    return probs, outcomes


def _track_strata(rows: Sequence[Phase4ResearchRow]) -> dict[str, dict[str, Any]]:
    # Track A is forecast-bucket calibration only. With zero forecast probabilities it
    # must stay controlled UNAVAILABLE — never proxy market scores under that label.
    out: dict[str, dict[str, Any]] = {
        "track_a_forecast_calibration": _unavailable(FORECAST_PROBABILITY_UNAVAILABLE_REASON),
    }
    market_definitions: dict[str, Callable[[Phase4ResearchRow], bool]] = {
        "track_b_fixed_time_market_alpha": lambda r: r.track_b_fixed_time_market_alpha,
        "track_c_early_market_alpha_primary": lambda r: r.track_c_early_market_alpha_primary,
        "track_c_left_censored_cohort": lambda r: r.track_c_left_censored_cohort,
    }
    for name, predicate in market_definitions.items():
        subset = [row for row in rows if predicate(row)]
        probs, outcomes = _extract_scored(subset)
        out[name] = _score_bundle(probs, outcomes)
    return out


def _evaluate_stage(
    rows: Sequence[Phase4ResearchRow],
    *,
    stage: HypothesisStage,
) -> dict[str, Any]:
    stage_rows = list(rows)
    priced_labelled = [
        row
        for row in stage_rows
        if row.market_probability is not None and row.settlement_label is not None
    ]
    missing_market = sum(1 for row in stage_rows if row.market_probability is None)
    probs, outcomes = _extract_scored(priced_labelled)
    scored_dates = sorted({row.event_date for row in priced_labelled})
    return {
        "by_checkpoint": _stratified(
            priced_labelled,
            key_fn=lambda r: str(-int(r.checkpoint_lead_hours)),
        ),
        "by_city": _stratified(priced_labelled, key_fn=lambda r: r.city),
        "by_market_region": _stratified(
            priced_labelled,
            key_fn=lambda r: market_probability_region_label(float(r.market_probability or 0.0)),
        ),
        "by_month": _stratified(priced_labelled, key_fn=lambda r: r.event_date[:7]),
        "by_track": _track_strata(priced_labelled),
        "calibration": _calibration_table(probs, outcomes),
        "excluded_missing_market_probability": missing_market,
        "outcome_rate_by_market_probability_bin": _outcome_rate_bins(probs, outcomes),
        "overall": _score_bundle(probs, outcomes),
        "scored_event_dates": scored_dates,
        "scored_labelled_priced_count": len(priced_labelled),
        "stage": stage.value,
        "stage_row_count": len(stage_rows),
    }


def _event_relative_timing(rows: Sequence[Phase4ResearchRow]) -> dict[str, Any]:
    by_checkpoint: dict[str, list[Phase4ResearchRow]] = defaultdict(list)
    for row in rows:
        event_hour = -int(row.checkpoint_lead_hours)
        by_checkpoint[str(event_hour)].append(row)
    quality: dict[str, Any] = {}
    availability: dict[str, Any] = {}
    for hour in PHASE4_EVENT_TIMING_HOURS:
        key = str(hour)
        subset = by_checkpoint.get(key, [])
        probs, outcomes = _extract_scored(subset)
        quality[key] = _score_bundle(probs, outcomes)
        priced = sum(1 for row in subset if row.market_probability is not None)
        availability[key] = {
            "missing_count": len(subset) - priced,
            "priced_count": priced,
            "row_count": len(subset),
        }
    return {
        "availability_by_checkpoint": availability,
        "axis": "EVENT_RELATIVE_TIME",
        "event_timing_hours": list(PHASE4_EVENT_TIMING_HOURS),
        "market_quality_by_checkpoint": quality,
    }


def _t0_descriptive_timing(rows: Sequence[Phase4ResearchRow]) -> dict[str, Any]:
    return {
        "axis": "MARKET_RELATIVE_TIME",
        "role": "descriptive_availability_timing_only",
        "t0_left_censored_count": sum(1 for row in rows if row.t0_left_censored),
        "t0_uncensored_count": sum(1 for row in rows if row.t0_uncensored),
        "track_c_early_market_alpha_primary_count": sum(
            1 for row in rows if row.track_c_early_market_alpha_primary
        ),
        "track_c_left_censored_cohort_count": sum(
            1 for row in rows if row.track_c_left_censored_cohort
        ),
    }


@dataclass(frozen=True, slots=True)
class Phase4MarketOnlyAnalysis:
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


def evaluate_market_only_stages(
    rows: Sequence[Phase4ResearchRow],
    *,
    split: ChronologicalStageSplit | None = None,
) -> Phase4MarketOnlyAnalysis:
    """Score market-only baselines on exploratory + validation only."""

    row_list = list(rows)
    stage_split = split or chronological_stage_split(tuple(r.event_date for r in row_list))
    by_stage: dict[HypothesisStage, list[Phase4ResearchRow]] = {
        HypothesisStage.EXPLORATORY: [],
        HypothesisStage.VALIDATION: [],
        HypothesisStage.TEST: [],
    }
    for row in row_list:
        by_stage[assign_split_stage(row.event_date, stage_split)].append(row)

    stages: dict[str, Any] = {}
    for stage in (HypothesisStage.EXPLORATORY, HypothesisStage.VALIDATION):
        stages[stage.value] = _evaluate_stage(by_stage[stage], stage=stage)

    analysis_rows = by_stage[HypothesisStage.EXPLORATORY] + by_stage[HypothesisStage.VALIDATION]
    payload: dict[str, Any] = {
        "controlled_unavailable": {
            "abs_disagreement": _unavailable(),
            "directionality": _unavailable(),
            "forecast_market_disagreement": _unavailable(),
            "forecast_only": _unavailable(),
            "forecast_residuals": _unavailable(),
            "incremental_information": _unavailable(),
            "signed_disagreement": _unavailable(),
        },
        "held_out_test_evaluated": False,
        "held_out_test_row_count": len(by_stage[HypothesisStage.TEST]),
        "split": stage_split.as_dict(),
        "stages": stages,
        "stages_evaluated": ["exploratory", "validation"],
        "timing": {
            "event_relative": _event_relative_timing(analysis_rows),
            "market_relative_t0": _t0_descriptive_timing(analysis_rows),
        },
    }
    return Phase4MarketOnlyAnalysis(payload=payload)


def _probability_bins_min_samples(bin_rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in bin_rows:
        sample_count = int(row["sample_count"])
        item = dict(row)
        if sample_count < PHASE4_MIN_BIN_SAMPLES:
            item["reason"] = "below_predeclared_min_bin_samples"
            item["status"] = "UNAVAILABLE"
        else:
            item["status"] = "OK"
        out.append(item)
    return out


def _held_out_robustness(
    test_rows: Sequence[Phase4ResearchRow],
    test_stage: dict[str, Any],
) -> dict[str, Any]:
    retained = [
        row
        for row in test_rows
        if not row.t0_left_censored and not row.track_c_left_censored_cohort
    ]
    retained_probs, retained_outcomes = _extract_scored(retained)
    by_track = test_stage["by_track"]
    return {
        "by_city": test_stage["by_city"],
        "by_month": test_stage["by_month"],
        "left_censored_exclusion": {
            "excluded_left_censored": _score_bundle(retained_probs, retained_outcomes),
            "excluded_row_count": len(test_rows) - len(retained),
            "included_all": test_stage["overall"],
            "retained_row_count": len(retained),
            "retained_scored_count": len(retained_probs),
        },
        "market_only_not_forecast_market_evidence": True,
        "no_p_hacking": True,
        "no_threshold_selection": True,
        "predeclared_min_bin_samples": PHASE4_MIN_BIN_SAMPLES,
        "probability_bins_min_samples": _probability_bins_min_samples(
            test_stage["outcome_rate_by_market_probability_bin"]
        ),
        "track_b_vs_track_c": {
            "track_b_fixed_time_market_alpha": by_track["track_b_fixed_time_market_alpha"],
            "track_c_early_market_alpha_primary": by_track["track_c_early_market_alpha_primary"],
        },
    }


def _final_conclusion_payload() -> dict[str, Any]:
    return {
        "basis": PHASE4_CONCLUSION_BASIS,
        "decision": PHASE4_FINAL_CONCLUSION,
        "evidence_limitation": True,
        "market_only_not_forecast_market_signal_evidence": True,
        "no_execution": True,
        "not_a_claim_forecasts_have_no_value": True,
        "research_only": True,
    }


@dataclass(frozen=True, slots=True)
class Phase4FinalAnalysis:
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


def evaluate_phase4_final_analysis(
    rows: Sequence[Phase4ResearchRow],
    *,
    split: ChronologicalStageSplit | None = None,
) -> Phase4FinalAnalysis:
    """Review-approved path: market-only exploratory/validation + held-out TEST."""

    row_list = list(rows)
    stage_split = split or chronological_stage_split(tuple(r.event_date for r in row_list))
    base = evaluate_market_only_stages(row_list, split=stage_split).as_dict()

    by_stage: dict[HypothesisStage, list[Phase4ResearchRow]] = {
        HypothesisStage.EXPLORATORY: [],
        HypothesisStage.VALIDATION: [],
        HypothesisStage.TEST: [],
    }
    for row in row_list:
        by_stage[assign_split_stage(row.event_date, stage_split)].append(row)

    test_rows = by_stage[HypothesisStage.TEST]
    test_stage = _evaluate_stage(test_rows, stage=HypothesisStage.TEST)
    contract = load_prespecified_method_contract()

    payload: dict[str, Any] = {
        **base,
        "final_conclusion": _final_conclusion_payload(),
        "held_out_test_evaluated": True,
        "held_out_test_row_count": len(test_rows),
        "held_out_timing": {
            "event_relative": _event_relative_timing(test_rows),
            "market_relative_t0": _t0_descriptive_timing(test_rows),
        },
        "hypothesis_inventory": [item.as_dict() for item in contract.hypotheses],
        "robustness": _held_out_robustness(test_rows, test_stage),
        "stages": {
            **base["stages"],
            HypothesisStage.TEST.value: test_stage,
        },
        "stages_evaluated": ["exploratory", "validation", "test"],
    }
    return Phase4FinalAnalysis(payload=payload)
