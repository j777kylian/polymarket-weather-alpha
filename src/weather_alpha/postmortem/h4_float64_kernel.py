"""H4 float64 metric kernel matching Phase45 JSON float serialization."""

from __future__ import annotations

import json
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from weather_alpha.phase4.metrics import (
    PHASE4_SAFE_EPSILON,
    binary_brier,
    binary_log_loss,
)
from weather_alpha.postmortem.h4_snapshot import H4ScoreSnapshotRow

__all__ = [
    "PHASE4_SAFE_EPSILON",
    "float64_json_text",
    "heldout_incremental_delta_brier_float64",
    "heldout_incremental_delta_logloss_float64",
    "to_float64_json_canonical",
]


def to_float64_json_canonical(value: Any) -> float:
    if isinstance(value, Decimal):
        result: float = json.loads(json.dumps(float(value), allow_nan=False))
        return result
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, bool) or not isinstance(parsed, (int, float)):
            raise ValueError(f"H4 float64 canonical string must encode JSON numeric, got {value!r}")
        result = json.loads(json.dumps(parsed, allow_nan=False))
        return result
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"H4 float64 canonical value must be JSON numeric, got {type(value)!r}")
    result = json.loads(json.dumps(value, allow_nan=False))
    return result


def float64_json_text(value: float) -> str:
    return json.dumps(to_float64_json_canonical(value), allow_nan=False)


def _row_predictions_float64(
    rows: Sequence[H4ScoreSnapshotRow],
) -> tuple[list[float], list[float], list[int]]:
    baseline = [to_float64_json_canonical(row.market_only_baseline_prediction) for row in rows]
    forecast = [to_float64_json_canonical(row.market_forecast_prediction) for row in rows]
    outcomes = [row.outcome for row in rows]
    return baseline, forecast, outcomes


def heldout_incremental_delta_brier_float64(rows: Sequence[H4ScoreSnapshotRow]) -> float | None:
    if not rows:
        return None
    baseline, forecast, outcomes = _row_predictions_float64(rows)
    return binary_brier(baseline, outcomes) - binary_brier(forecast, outcomes)


def heldout_incremental_delta_logloss_float64(rows: Sequence[H4ScoreSnapshotRow]) -> float | None:
    if not rows:
        return None
    baseline, forecast, outcomes = _row_predictions_float64(rows)
    return binary_log_loss(baseline, outcomes, epsilon=PHASE4_SAFE_EPSILON) - binary_log_loss(
        forecast, outcomes, epsilon=PHASE4_SAFE_EPSILON
    )
