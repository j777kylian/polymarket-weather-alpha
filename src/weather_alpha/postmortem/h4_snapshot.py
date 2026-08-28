"""H4 score snapshot rows: fixed TRAIN-fitted comparator predictions (no refit)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from weather_alpha.postmortem.constants import H4_SAFE_EPSILON

__all__ = [
    "H4ScoreSnapshotRow",
    "heldout_incremental_delta_brier",
    "heldout_incremental_delta_logloss",
    "mean_binary_brier",
    "mean_binary_log_loss",
    "point_binary_brier",
    "score_snapshot_row_as_dict",
    "score_snapshot_row_from_dict",
    "to_h4_decimal",
]


def to_h4_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"H4 numeric field must be JSON numeric, got {type(value)!r}")
    return Decimal(str(value))


def _clip_probability(value: Decimal, *, epsilon: Decimal = H4_SAFE_EPSILON) -> Decimal:
    if value < Decimal("0") or value > Decimal("1"):
        raise ValueError("probability must be within [0, 1]")
    if epsilon <= Decimal("0") or epsilon >= Decimal("0.5"):
        raise ValueError("epsilon must be in (0, 0.5)")
    if value < epsilon:
        return epsilon
    if value > Decimal("1") - epsilon:
        return Decimal("1") - epsilon
    return value


def point_binary_brier(*, probability: Decimal, outcome: int) -> Decimal:
    if outcome not in (0, 1):
        raise ValueError("outcomes must be binary 0/1")
    y = Decimal(outcome)
    return (probability - y) ** 2


def mean_binary_brier(
    predicted: Sequence[Decimal],
    outcomes: Sequence[int],
) -> Decimal:
    if len(predicted) != len(outcomes) or not predicted:
        raise ValueError("predicted and outcomes must be non-empty and aligned")
    total = Decimal("0")
    for probability, outcome in zip(predicted, outcomes, strict=True):
        total += point_binary_brier(probability=probability, outcome=outcome)
    return total / Decimal(len(predicted))


def mean_binary_log_loss(
    predicted: Sequence[Decimal],
    outcomes: Sequence[int],
    *,
    epsilon: Decimal = H4_SAFE_EPSILON,
) -> Decimal:
    if len(predicted) != len(outcomes) or not predicted:
        raise ValueError("predicted and outcomes must be non-empty and aligned")
    total = Decimal("0")
    for probability, outcome in zip(predicted, outcomes, strict=True):
        clipped = _clip_probability(probability, epsilon=epsilon)
        y = Decimal(outcome)
        total += -(y * clipped.ln() + (Decimal("1") - y) * (Decimal("1") - clipped).ln())
    return total / Decimal(len(predicted))


@dataclass(frozen=True, slots=True)
class H4ScoreSnapshotRow:
    event_family_id: str
    outcome: int
    market_probability: Decimal
    forecast_probability: Decimal
    market_only_baseline_prediction: Decimal
    market_forecast_prediction: Decimal

    def __post_init__(self) -> None:
        for field_name in (
            "market_probability",
            "forecast_probability",
            "market_only_baseline_prediction",
            "market_forecast_prediction",
        ):
            object.__setattr__(self, field_name, to_h4_decimal(getattr(self, field_name)))

    def scoring_inputs(self) -> dict[str, Any]:
        return {
            "market_only_baseline_probability": str(self.market_only_baseline_prediction),
            "market_plus_forecast_probability": str(self.market_forecast_prediction),
            "outcome": self.outcome,
        }


def score_snapshot_row_as_dict(row: H4ScoreSnapshotRow) -> dict[str, Any]:
    return {
        "event_family_id": row.event_family_id,
        "forecast_probability": str(row.forecast_probability),
        "market_forecast_prediction": str(row.market_forecast_prediction),
        "market_only_baseline_prediction": str(row.market_only_baseline_prediction),
        "market_probability": str(row.market_probability),
        "outcome": row.outcome,
        "scoring_inputs": row.scoring_inputs(),
    }


def score_snapshot_row_from_dict(payload: Mapping[str, Any]) -> H4ScoreSnapshotRow:
    return H4ScoreSnapshotRow(
        event_family_id=str(payload["event_family_id"]),
        outcome=int(payload["outcome"]),
        market_probability=to_h4_decimal(payload["market_probability"]),
        forecast_probability=to_h4_decimal(payload["forecast_probability"]),
        market_only_baseline_prediction=to_h4_decimal(payload["market_only_baseline_prediction"]),
        market_forecast_prediction=to_h4_decimal(payload["market_forecast_prediction"]),
    )


def heldout_incremental_delta_brier(rows: Sequence[H4ScoreSnapshotRow]) -> Decimal | None:
    if not rows:
        return None
    baseline_probs = [row.market_only_baseline_prediction for row in rows]
    forecast_probs = [row.market_forecast_prediction for row in rows]
    outcomes = [row.outcome for row in rows]
    return mean_binary_brier(baseline_probs, outcomes) - mean_binary_brier(forecast_probs, outcomes)


def heldout_incremental_delta_logloss(rows: Sequence[H4ScoreSnapshotRow]) -> Decimal | None:
    if not rows:
        return None
    baseline_probs = [row.market_only_baseline_prediction for row in rows]
    forecast_probs = [row.market_forecast_prediction for row in rows]
    outcomes = [row.outcome for row in rows]
    return mean_binary_log_loss(baseline_probs, outcomes) - mean_binary_log_loss(
        forecast_probs, outcomes
    )
