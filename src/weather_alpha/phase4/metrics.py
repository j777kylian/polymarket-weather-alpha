"""Phase 4 deterministic metrics. Explicit epsilon; no silent coercion."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite, log

PHASE4_SAFE_EPSILON = 1e-12


@dataclass(frozen=True, slots=True)
class MetricUnavailable:
    reason: str


def safe_clip_probability(value: float, *, epsilon: float = PHASE4_SAFE_EPSILON) -> float:
    if not isfinite(value):
        raise ValueError("probability must be finite")
    if value < 0.0 or value > 1.0:
        raise ValueError("probability must be within [0, 1]")
    if epsilon <= 0.0 or epsilon >= 0.5:
        raise ValueError("epsilon must be in (0, 0.5)")
    if value < epsilon:
        return epsilon
    if value > 1.0 - epsilon:
        return 1.0 - epsilon
    return value


def _align_binary(
    predicted: Sequence[float],
    outcomes: Sequence[int],
) -> None:
    if len(predicted) != len(outcomes) or not predicted:
        raise ValueError("predicted and outcomes must be non-empty and aligned")
    for outcome in outcomes:
        if outcome not in (0, 1):
            raise ValueError("outcomes must be binary 0/1")


def binary_brier(predicted: Sequence[float], outcomes: Sequence[int]) -> float:
    _align_binary(predicted, outcomes)
    total = 0.0
    for prob, outcome in zip(predicted, outcomes, strict=True):
        if not isfinite(prob) or prob < 0.0 or prob > 1.0:
            raise ValueError("predicted probabilities must be finite and in [0, 1]")
        total += (prob - float(outcome)) ** 2
    return total / len(predicted)


def binary_log_loss(
    predicted: Sequence[float],
    outcomes: Sequence[int],
    *,
    epsilon: float = PHASE4_SAFE_EPSILON,
) -> float:
    _align_binary(predicted, outcomes)
    total = 0.0
    for prob, outcome in zip(predicted, outcomes, strict=True):
        clipped = safe_clip_probability(prob, epsilon=epsilon)
        if outcome == 1:
            total += -log(clipped)
        else:
            total += -log(1.0 - clipped)
    return total / len(predicted)


def assign_bin(value: float, bins: Sequence[tuple[float, float]]) -> int:
    if not bins:
        raise ValueError("bins must be non-empty")
    for index, (lo, hi) in enumerate(bins):
        last = index == len(bins) - 1
        if last:
            if lo <= value <= hi or (hi == float("inf") and value >= lo):
                return index
            if lo == float("-inf") and value <= hi:
                return index
        elif lo <= value < hi:
            return index
    raise ValueError(f"value {value!r} falls outside bins")


def expected_calibration_error(
    probabilities: Sequence[float],
    outcomes: Sequence[int],
    *,
    bins: Sequence[tuple[float, float]],
) -> float:
    _align_binary(probabilities, outcomes)
    if not bins:
        raise ValueError("bins must be non-empty")
    bucket_probs: list[list[float]] = [[] for _ in bins]
    bucket_outcomes: list[list[int]] = [[] for _ in bins]
    for prob, outcome in zip(probabilities, outcomes, strict=True):
        if not isfinite(prob) or prob < 0.0 or prob > 1.0:
            raise ValueError("probabilities must be finite and in [0, 1]")
        index = assign_bin(prob, bins)
        bucket_probs[index].append(prob)
        bucket_outcomes[index].append(outcome)
    n = len(probabilities)
    ece = 0.0
    for probs, ys in zip(bucket_probs, bucket_outcomes, strict=True):
        if not probs:
            continue
        avg_p = sum(probs) / len(probs)
        avg_y = sum(ys) / len(ys)
        ece += (len(probs) / n) * abs(avg_p - avg_y)
    return ece


def binary_auc(
    scores: Sequence[float],
    outcomes: Sequence[int],
) -> float | MetricUnavailable:
    _align_binary(scores, outcomes)
    positives = [score for score, outcome in zip(scores, outcomes, strict=True) if outcome == 1]
    negatives = [score for score, outcome in zip(scores, outcomes, strict=True) if outcome == 0]
    if not positives or not negatives:
        return MetricUnavailable(reason="auc_unavailable_single_class")
    # Mann-Whitney U / Wilcoxon-Mann-Whitney AUC.
    lt = 0.0
    eq = 0.0
    for pos in positives:
        for neg in negatives:
            if pos > neg:
                lt += 1.0
            elif pos == neg:
                eq += 1.0
    return (lt + 0.5 * eq) / (len(positives) * len(negatives))


# Exact z for two-sided 95% normal interval (deterministic; not looked up at runtime).
WILSON_Z_95 = 1.959963984540054


def wilson_score_interval(
    successes: int,
    n: int,
    *,
    z: float = WILSON_Z_95,
) -> tuple[float, float]:
    """Deterministic Wilson score interval for a binomial proportion."""

    if n <= 0:
        raise ValueError("n must be positive")
    if successes < 0 or successes > n:
        raise ValueError("successes must be in [0, n]")
    if z <= 0.0 or not isfinite(z):
        raise ValueError("z must be finite and positive")
    p_hat = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p_hat + z2 / (2.0 * n)) / denom
    margin = (z * ((p_hat * (1.0 - p_hat) + z2 / (4.0 * n)) / n) ** 0.5) / denom
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    return (low, high)
