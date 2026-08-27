"""TRAIN-only empirical forecast→bucket ordinal probabilization.

Uses PIT grid local-day hourly max as the sole weather point feature, plus
safe lead/city/station/bucket-geometry/season pool keys. No market price.
No invented sigma. Probabilities are empirical frequencies in [0, 1].
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace

from weather_alpha.phase45.method_contract import (
    FORECAST_PROBABILITY_LABEL,
    PHASE45_MIN_SAMPLES_PER_POOL,
    PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
    PHASE45_POOLING_ORDER,
)
from weather_alpha.phase45.rows import Phase45ResearchRow
from weather_alpha.research.model import match_settlement_bucket
from weather_alpha.research.types import ResearchSnapshot

FEATURE_NAMES: tuple[str, ...] = (
    "point_forecast_grid_local_day_hourly_max_c",
    "checkpoint_lead_hours",
    "city",
    "station",
    "month",
    "bucket_geometry",
    "forecast_in_bucket",
)

# Pool N meets policy but requested pool|forecast_in_bucket cell is absent.
FORECAST_CONDITIONED_CELL_UNAVAILABLE_REFUSED = "FORECAST_CONDITIONED_CELL_UNAVAILABLE_REFUSED"


@dataclass(frozen=True, slots=True)
class BucketProbabilityPrediction:
    """Controlled predict outcome: probability in [0, 1] or explicit refusal."""

    probability: float | None
    missing_reason: str | None = None


def forecast_implies_token_bucket(
    family: tuple[ResearchSnapshot, ...] | list[ResearchSnapshot],
    *,
    token_id: str,
    forecast_c: float,
) -> bool:
    """True when matcher maps forecast_c to this token's bucket label.

    Rounding / C↔F conversion happen inside match_settlement_bucket only.
    """

    if not family:
        raise ValueError("family snapshots required for bucket match")
    target = next((snap for snap in family if snap.token_id == token_id), None)
    if target is None or not target.bucket_label:
        raise ValueError(f"token {token_id!r} missing from family snapshots")
    matched = match_settlement_bucket(tuple(family), float(forecast_c))
    return matched == target.bucket_label


def _bucket_geometry_key(row: Phase45ResearchRow) -> str:
    return (
        f"{row.temperature_unit}:{row.bucket_kind}:"
        f"{row.temperature_native_min}:{row.temperature_native_max}"
    )


def _pool_key(row: Phase45ResearchRow, candidate: str) -> str | None:
    if candidate == "station_month":
        return f"station_month:{row.station}:{row.month}"
    if candidate == "station":
        return f"station:{row.station}"
    if candidate == "city":
        return f"city:{row.city}"
    if candidate == "global":
        return "global"
    raise ValueError(f"unknown pooling candidate {candidate!r}")


def _outcome(row: Phase45ResearchRow) -> int:
    if row.settlement_label == "Yes":
        return 1
    if row.settlement_label == "No":
        return 0
    raise ValueError(f"unsupported settlement label {row.settlement_label!r}")


@dataclass(frozen=True, slots=True)
class _CellStats:
    yes: int
    n: int

    @property
    def rate(self) -> float | None:
        if self.n <= 0:
            return None
        return self.yes / self.n


class EmpiricalBucketOrdinalModel:
    """Empirical P(Yes | pool_key, forecast_in_bucket) fitted on TRAIN only."""

    feature_names: tuple[str, ...] = FEATURE_NAMES

    def __init__(self) -> None:
        self._cells: dict[str, dict[str, _CellStats]] = {
            candidate: {} for candidate in PHASE45_POOLING_ORDER
        }
        self._pool_n: dict[str, dict[str, int]] = {
            candidate: {} for candidate in PHASE45_POOLING_ORDER
        }
        self._fitted = False

    def fit(
        self,
        rows: list[Phase45ResearchRow] | tuple[Phase45ResearchRow, ...],
        *,
        family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    ) -> None:
        if not rows:
            raise ValueError("refusing empty TRAIN fit")
        stages = {row.stage for row in rows}
        if stages != {"train"}:
            raise ValueError(
                f"refusing non-TRAIN stages in fit: {sorted(stages)}; TRAIN-only fitting required"
            )

        tallies: dict[str, dict[str, list[int]]] = {
            candidate: defaultdict(list) for candidate in PHASE45_POOLING_ORDER
        }
        pool_counts: dict[str, dict[str, int]] = {
            candidate: defaultdict(int) for candidate in PHASE45_POOLING_ORDER
        }

        for row in rows:
            family = family_snapshots.get(row.event_family_id)
            if not family:
                continue
            try:
                in_bucket = forecast_implies_token_bucket(
                    family,
                    token_id=row.token_id,
                    forecast_c=row.point_forecast_grid_local_day_hourly_max_c,
                )
            except ValueError:
                continue
            outcome = _outcome(row)
            feature = "in" if in_bucket else "out"
            _ = (
                row.checkpoint_lead_hours,
                row.city,
                row.station,
                row.month,
                _bucket_geometry_key(row),
                row.point_forecast_grid_local_day_hourly_max_c,
            )
            for candidate in PHASE45_POOLING_ORDER:
                pool = _pool_key(row, candidate)
                if pool is None:
                    continue
                cell = f"{pool}|{feature}"
                tallies[candidate][cell].append(outcome)
                pool_counts[candidate][pool] += 1

        cells: dict[str, dict[str, _CellStats]] = {}
        for candidate in PHASE45_POOLING_ORDER:
            cells[candidate] = {}
            for cell_key, outcomes in tallies[candidate].items():
                cells[candidate][cell_key] = _CellStats(yes=sum(outcomes), n=len(outcomes))
        self._cells = cells
        self._pool_n = {candidate: dict(counts) for candidate, counts in pool_counts.items()}
        self._fitted = True

    def pool_yes_rates(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for candidate, cells in self._cells.items():
            out[candidate] = {
                key: float(stats.yes) / float(stats.n)
                for key, stats in sorted(cells.items())
                if stats.n > 0
            }
        return out

    def predict_one(
        self,
        row: Phase45ResearchRow,
        *,
        family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
        candidate: str,
        min_samples: int = PHASE45_MIN_SAMPLES_PER_POOL,
    ) -> BucketProbabilityPrediction:
        if not self._fitted:
            raise ValueError("model not fitted")
        if candidate not in PHASE45_POOLING_ORDER:
            raise ValueError(f"candidate not in frozen set: {candidate}")
        pool = _pool_key(row, candidate)
        if pool is None:
            return BucketProbabilityPrediction(probability=None, missing_reason=None)
        if self._pool_n[candidate].get(pool, 0) < min_samples:
            return BucketProbabilityPrediction(probability=None, missing_reason=None)
        family = family_snapshots.get(row.event_family_id)
        if not family:
            return BucketProbabilityPrediction(probability=None, missing_reason=None)
        try:
            in_bucket = forecast_implies_token_bucket(
                family,
                token_id=row.token_id,
                forecast_c=row.point_forecast_grid_local_day_hourly_max_c,
            )
        except ValueError:
            return BucketProbabilityPrediction(probability=None, missing_reason=None)
        feature = "in" if in_bucket else "out"
        stats = self._cells[candidate].get(f"{pool}|{feature}")
        if stats is None or stats.n <= 0:
            # Never drop forecast_in_bucket: refuse rather than P(Yes|pool).
            return BucketProbabilityPrediction(
                probability=None,
                missing_reason=FORECAST_CONDITIONED_CELL_UNAVAILABLE_REFUSED,
            )
        return BucketProbabilityPrediction(
            probability=float(stats.yes) / float(stats.n),
            missing_reason=None,
        )


def predict_probability(
    model: EmpiricalBucketOrdinalModel,
    row: Phase45ResearchRow,
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    candidate: str,
) -> float | None:
    return model.predict_one(
        row, family_snapshots=family_snapshots, candidate=candidate
    ).probability


def with_probability(
    row: Phase45ResearchRow,
    *,
    probability: float | None,
    calibration_scope_id: str | None,
    missing_reason: str | None,
) -> Phase45ResearchRow:
    if probability is not None and (probability < 0.0 or probability > 1.0):
        raise ValueError("probability must be within [0, 1]")
    return replace(
        row,
        model_derived_forecast_bucket_probability=probability,
        probability_missing_reason=missing_reason,
        calibration_scope_id=calibration_scope_id,
        probability_label=FORECAST_PROBABILITY_LABEL,
    )


def refuse_reason_for_missing_candidate() -> str:
    return PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR
