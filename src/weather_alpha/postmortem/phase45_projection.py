"""Postmortem-only TEST feature projection using frozen Phase45 train-fit model."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from weather_alpha.phase45.method_contract import (
    FORECAST_PROBABILITY_LABEL,
    PHASE45_MIN_SAMPLES_PER_POOL,
)
from weather_alpha.phase45.probabilization import (
    EmpiricalBucketOrdinalModel,
    refuse_reason_for_missing_candidate,
)
from weather_alpha.postmortem.phase45_test_features import Phase45TestFeatureRow
from weather_alpha.research.types import ResearchSnapshot


def with_test_feature_probability(
    row: Phase45TestFeatureRow,
    *,
    probability: float | None,
    calibration_scope_id: str | None,
    missing_reason: str | None,
) -> Phase45TestFeatureRow:
    if probability is not None and (probability < 0.0 or probability > 1.0):
        raise ValueError("probability must be within [0, 1]")
    return replace(
        row,
        model_derived_forecast_bucket_probability=probability,
        probability_missing_reason=missing_reason,
        calibration_scope_id=calibration_scope_id,
        probability_label=FORECAST_PROBABILITY_LABEL,
    )


def apply_selected_policy_to_test_features(
    model: EmpiricalBucketOrdinalModel,
    rows: Sequence[Phase45TestFeatureRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    selected_candidate: str,
) -> tuple[Phase45TestFeatureRow, ...]:
    out: list[Phase45TestFeatureRow] = []
    for row in rows:
        if row.stage != "test":
            continue
        pred = model.predict_one(
            row,  # type: ignore[arg-type]
            family_snapshots=family_snapshots,
            candidate=selected_candidate,
            min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
        )
        if pred.probability is None:
            out.append(
                with_test_feature_probability(
                    row,
                    probability=None,
                    calibration_scope_id=selected_candidate,
                    missing_reason=(pred.missing_reason or refuse_reason_for_missing_candidate()),
                )
            )
        else:
            out.append(
                with_test_feature_probability(
                    row,
                    probability=pred.probability,
                    calibration_scope_id=selected_candidate,
                    missing_reason=None,
                )
            )
    return tuple(out)


__all__ = [
    "apply_selected_policy_to_test_features",
    "with_test_feature_probability",
]
