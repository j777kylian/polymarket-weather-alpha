"""TRAIN fit + VALIDATION-only pooling selection for Phase45 C.

Never scores held-out TEST. Never uses validation/test labels during fit.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from weather_alpha.phase4.analysis import settlement_label_to_outcome
from weather_alpha.phase4.method_contract import PHASE4_CALIBRATION_BINS
from weather_alpha.phase4.metrics import (
    PHASE4_SAFE_EPSILON,
    assign_bin,
    binary_brier,
    binary_log_loss,
    expected_calibration_error,
    wilson_score_interval,
)
from weather_alpha.phase45.method_contract import (
    PHASE45_MIN_SAMPLES_PER_POOL,
    PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
    PHASE45_POOLING_ORDER,
    select_validation_pooling_candidate,
)
from weather_alpha.phase45.probabilization import (
    EmpiricalBucketOrdinalModel,
    refuse_reason_for_missing_candidate,
    with_probability,
)
from weather_alpha.phase45.rows import Phase45ResearchRow
from weather_alpha.research.types import ResearchSnapshot


def fit_train_model(
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
) -> EmpiricalBucketOrdinalModel:
    train = [row for row in rows if row.stage == "train"]
    model = EmpiricalBucketOrdinalModel()
    model.fit(train, family_snapshots=family_snapshots)
    return model


def _score_pairs(
    model: EmpiricalBucketOrdinalModel,
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    candidate: str,
    stage: str,
) -> tuple[list[float], list[int]]:
    probs: list[float] = []
    outcomes: list[int] = []
    for row in rows:
        if row.stage != stage:
            continue
        pred = model.predict_one(
            row,
            family_snapshots=family_snapshots,
            candidate=candidate,
            min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
        )
        if pred.probability is None:
            continue
        probs.append(pred.probability)
        outcomes.append(settlement_label_to_outcome(row.settlement_label))
    return probs, outcomes


def evaluate_candidates_on_validation(
    model: EmpiricalBucketOrdinalModel,
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
) -> dict[str, dict[str, float | int]]:
    scores: dict[str, dict[str, float | int]] = {}
    for candidate in PHASE45_POOLING_ORDER:
        probs, outcomes = _score_pairs(
            model,
            rows,
            family_snapshots=family_snapshots,
            candidate=candidate,
            stage="validation",
        )
        n = len(probs)
        if n == 0:
            scores[candidate] = {"n": 0, "logloss": float("inf"), "brier": float("inf")}
            continue
        scores[candidate] = {
            "n": n,
            "logloss": binary_log_loss(probs, outcomes, epsilon=PHASE4_SAFE_EPSILON),
            "brier": binary_brier(probs, outcomes),
        }
    return scores


def select_and_freeze_policy(candidate_scores: dict[str, dict[str, float | int]]) -> str:
    return select_validation_pooling_candidate(
        candidate_scores=candidate_scores,
        candidate_set=PHASE45_POOLING_ORDER,
        min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
    )


def apply_selected_policy(
    model: EmpiricalBucketOrdinalModel,
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    selected_candidate: str,
    stages: tuple[str, ...] = ("train", "validation"),
) -> tuple[Phase45ResearchRow, ...]:
    allowed = set(stages)
    out: list[Phase45ResearchRow] = []
    for row in rows:
        if row.stage not in allowed:
            continue
        pred = model.predict_one(
            row,
            family_snapshots=family_snapshots,
            candidate=selected_candidate,
            min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
        )
        if pred.probability is None:
            out.append(
                with_probability(
                    row,
                    probability=None,
                    calibration_scope_id=selected_candidate,
                    missing_reason=(pred.missing_reason or refuse_reason_for_missing_candidate()),
                )
            )
        else:
            out.append(
                with_probability(
                    row,
                    probability=pred.probability,
                    calibration_scope_id=selected_candidate,
                    missing_reason=None,
                )
            )
    return tuple(out)


def _calibration_bins(probs: list[float], outcomes: list[int]) -> list[dict[str, Any]]:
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


def score_stage(
    model: EmpiricalBucketOrdinalModel,
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    candidate: str,
    stage: str,
) -> dict[str, Any]:
    probs, outcomes = _score_pairs(
        model,
        rows,
        family_snapshots=family_snapshots,
        candidate=candidate,
        stage=stage,
    )
    eligible = sum(1 for row in rows if row.stage == stage)
    covered = len(probs)
    if not probs:
        return {
            "brier": None,
            "coverage": 0.0,
            "ece": None,
            "eligible_row_count": eligible,
            "log_loss": None,
            "probability_bins": _calibration_bins([], []),
            "scored_row_count": 0,
        }
    return {
        "brier": binary_brier(probs, outcomes),
        "coverage": covered / eligible if eligible else 0.0,
        "ece": expected_calibration_error(probs, outcomes, bins=PHASE4_CALIBRATION_BINS),
        "eligible_row_count": eligible,
        "log_loss": binary_log_loss(probs, outcomes, epsilon=PHASE4_SAFE_EPSILON),
        "probability_bins": _calibration_bins(probs, outcomes),
        "scored_row_count": covered,
    }


def run_train_validation_probabilization(
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
) -> dict[str, Any]:
    model = fit_train_model(rows, family_snapshots=family_snapshots)
    candidate_scores = evaluate_candidates_on_validation(
        model, rows, family_snapshots=family_snapshots
    )
    selected = select_and_freeze_policy(candidate_scores)
    scored_rows = apply_selected_policy(
        model,
        rows,
        family_snapshots=family_snapshots,
        selected_candidate=selected,
        stages=("train", "validation"),
    )
    stages = {
        "train": score_stage(
            model, rows, family_snapshots=family_snapshots, candidate=selected, stage="train"
        ),
        "validation": score_stage(
            model,
            rows,
            family_snapshots=family_snapshots,
            candidate=selected,
            stage="validation",
        ),
    }
    return {
        "candidate_scores": candidate_scores,
        "held_out_disagreement_metrics": None,
        "held_out_forecast_metrics": None,
        "held_out_market_metrics": None,
        "held_out_test_evaluated": False,
        "model_family": (
            "TRAIN_ONLY_EMPIRICAL_FORECAST_ERROR_TO_BUCKET_ORDINAL_WITH_HIERARCHICAL_POOLING"
        ),
        "no_eligible_candidate_behavior": PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
        "scored_rows": scored_rows,
        "selected_candidate": selected,
        "stages": stages,
        "stages_evaluated": ["train", "validation"],
    }
