"""H2: corrected-overlay-only descriptive repricing diagnostic."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from weather_alpha.phase4.method_contract import PHASE4_DISAGREEMENT_BINS
from weather_alpha.phase4.metrics import assign_bin
from weather_alpha.phase45.rows import Phase45ResearchRow
from weather_alpha.postmortem.bootstrap import cluster_bootstrap_percentile_ci
from weather_alpha.postmortem.method_contract import POSTMORTEM_H2_HORIZON_HOURS
from weather_alpha.postmortem.phase45_test_features import Phase45TestFeatureRow
from weather_alpha.postmortem.pricing import select_current_and_forward_prices
from weather_alpha.postmortem.stats import (
    directional_hit_rate,
    pearson_correlation,
    rank_correlation,
    standardized_ols_slope_delta_on_disagreement,
)
from weather_alpha.research.prices import PricePoint

PHASE45_FROZEN_SELECTED_POLICY = "city"


@dataclass(frozen=True, slots=True)
class H2OutcomeFreeRepricingRow:
    """Outcome-free repricing input; settlement labels are intentionally omitted."""

    token_id: str
    event_family_id: str
    city: str
    event_date: str
    checkpoint_lead_hours: int
    decision_ts: datetime
    clob_identity: str
    forecast_probability: float
    stage: str

    def __post_init__(self) -> None:
        if self.stage != "test":
            raise ValueError("H2 repricing population is restricted to Phase45 TEST rows")


@dataclass(frozen=True, slots=True)
class RepricingObservation:
    token_id: str
    event_family_id: str
    city: str
    event_date: str
    checkpoint_lead_hours: int
    decision_ts: datetime
    horizon_hours: int
    forecast_probability: float
    current_market: float
    forward_market: float
    disagreement: float
    delta_market: float
    market_relative_elapsed_hours: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_lead_hours": self.checkpoint_lead_hours,
            "city": self.city,
            "current_market": self.current_market,
            "decision_ts": self.decision_ts.isoformat(),
            "delta_market": self.delta_market,
            "disagreement": self.disagreement,
            "event_date": self.event_date,
            "event_family_id": self.event_family_id,
            "forecast_probability": self.forecast_probability,
            "forward_market": self.forward_market,
            "horizon_hours": self.horizon_hours,
            "market_relative_elapsed_hours": self.market_relative_elapsed_hours,
            "token_id": self.token_id,
        }


def _to_outcome_free_repricing_row(row: Phase45ResearchRow) -> H2OutcomeFreeRepricingRow | None:
    if row.stage != "test":
        return None
    probability = row.model_derived_forecast_bucket_probability
    if probability is None:
        return None
    return H2OutcomeFreeRepricingRow(
        token_id=row.token_id,
        event_family_id=row.event_family_id,
        city=row.city,
        event_date=row.event_date,
        checkpoint_lead_hours=row.checkpoint_lead_hours,
        decision_ts=row.decision_ts,
        clob_identity=row.clob_identity,
        forecast_probability=float(probability),
        stage=row.stage,
    )


def _to_outcome_free_repricing_row_from_test_feature(
    row: Phase45TestFeatureRow,
) -> H2OutcomeFreeRepricingRow | None:
    if row.stage != "test":
        return None
    probability = row.model_derived_forecast_bucket_probability
    if probability is None:
        return None
    return H2OutcomeFreeRepricingRow(
        token_id=row.token_id,
        event_family_id=row.event_family_id,
        city=row.city,
        event_date=row.event_date,
        checkpoint_lead_hours=row.checkpoint_lead_hours,
        decision_ts=row.decision_ts,
        clob_identity=row.clob_identity,
        forecast_probability=float(probability),
        stage=row.stage,
    )


def map_outcome_free_repricing_rows(
    scored_test_rows: Sequence[Phase45ResearchRow | Phase45TestFeatureRow],
) -> tuple[H2OutcomeFreeRepricingRow, ...]:
    """Map snapshot TEST projections to outcome-free repricing rows (no label fields)."""

    out: list[H2OutcomeFreeRepricingRow] = []
    for row in scored_test_rows:
        if row.stage != "test":
            continue
        if isinstance(row, Phase45TestFeatureRow):
            mapped = _to_outcome_free_repricing_row_from_test_feature(row)
        else:
            mapped = _to_outcome_free_repricing_row(row)
        if mapped is not None:
            out.append(mapped)
    return tuple(out)


def assert_h2_input_has_no_settlement_fields(
    repricing_rows: Sequence[H2OutcomeFreeRepricingRow | Mapping[str, Any]],
) -> None:
    for row in repricing_rows:
        if isinstance(row, Mapping):
            forbidden = [key for key in row if "settlement" in str(key).lower()]
            if forbidden:
                raise ValueError(f"H2 input exposes settlement fields: {sorted(forbidden)!r}")
        elif hasattr(row, "settlement_label"):
            raise ValueError("H2 input must not expose settlement_label")


def build_repricing_observations(
    rows: Sequence[H2OutcomeFreeRepricingRow],
    *,
    clob_points_by_identity: Mapping[str, tuple[PricePoint, ...]],
    horizon_hours: int,
) -> tuple[RepricingObservation, ...]:
    out: list[RepricingObservation] = []
    for row in rows:
        if row.stage != "test":
            continue
        points = clob_points_by_identity.get(row.clob_identity)
        if not points:
            continue
        selected = select_current_and_forward_prices(
            points,
            decision_ts=row.decision_ts,
            horizon_hours=horizon_hours,
        )
        if selected["missing_reason"] is not None:
            continue
        current_raw = selected["current_price"]
        forward_raw = selected["forward_price"]
        forward_obs_raw = selected["forward_observed_at"]
        if (
            current_raw is None
            or forward_raw is None
            or forward_obs_raw is None
            or not isinstance(current_raw, (int, float))
            or not isinstance(forward_raw, (int, float))
        ):
            continue
        current = float(current_raw)
        forward = float(forward_raw)
        forward_obs = datetime.fromisoformat(str(forward_obs_raw))
        elapsed = (forward_obs - row.decision_ts).total_seconds() / 3600.0
        disagreement = float(row.forecast_probability) - current
        out.append(
            RepricingObservation(
                token_id=row.token_id,
                event_family_id=row.event_family_id,
                city=row.city,
                event_date=row.event_date,
                checkpoint_lead_hours=row.checkpoint_lead_hours,
                decision_ts=row.decision_ts,
                horizon_hours=horizon_hours,
                forecast_probability=float(row.forecast_probability),
                current_market=current,
                forward_market=forward,
                disagreement=disagreement,
                delta_market=forward - current,
                market_relative_elapsed_hours=elapsed,
            )
        )
    return tuple(out)


def _groups_by_family(
    observations: Sequence[RepricingObservation],
) -> dict[str, list[RepricingObservation]]:
    groups: dict[str, list[RepricingObservation]] = defaultdict(list)
    for obs in observations:
        groups[obs.event_family_id].append(obs)
    return dict(groups)


def _metric_block(observations: Sequence[RepricingObservation]) -> dict[str, Any]:
    if not observations:
        return {
            "directional_hit": {"status": "UNAVAILABLE", "reason": "empty_sample"},
            "disagreement_bins": [],
            "ols_standardized_slope": {"status": "UNAVAILABLE", "reason": "empty_sample"},
            "pearson_disagreement_delta": None,
            "rank_disagreement_delta": None,
            "sample_count": 0,
            "slope_bootstrap_ci": {"status": "UNAVAILABLE", "reason": "empty_sample"},
        }
    d_vals = [obs.disagreement for obs in observations]
    delta_vals = [obs.delta_market for obs in observations]
    current_vals = [obs.current_market for obs in observations]
    groups = _groups_by_family(observations)

    def _slope_metric(rows: list[RepricingObservation]) -> float | None:
        result = standardized_ols_slope_delta_on_disagreement(
            delta_market=[r.delta_market for r in rows],
            disagreement=[r.disagreement for r in rows],
            current_market=[r.current_market for r in rows],
        )
        if result["status"] != "OK":
            return None
        return float(result["slope_standardized_disagreement"])

    slope = standardized_ols_slope_delta_on_disagreement(
        delta_market=delta_vals,
        disagreement=d_vals,
        current_market=current_vals,
    )
    slope_ci = cluster_bootstrap_percentile_ci(
        groups,
        metric_fn=_slope_metric,
    )
    directional = directional_hit_rate(d_vals, delta_vals)
    directional_ci = cluster_bootstrap_percentile_ci(
        groups,
        metric_fn=lambda rows: (
            directional_hit_rate(
                [r.disagreement for r in rows],
                [r.delta_market for r in rows],
            ).hit_rate
        ),
    )
    bin_rows: list[dict[str, Any]] = []
    for index, (lo, hi) in enumerate(PHASE4_DISAGREEMENT_BINS):
        lo_s = "-inf" if lo == float("-inf") else str(lo)
        hi_s = "+inf" if hi == float("inf") else str(hi)
        last = index == len(PHASE4_DISAGREEMENT_BINS) - 1
        bucket = [
            obs
            for obs in observations
            if assign_bin(obs.disagreement, PHASE4_DISAGREEMENT_BINS) == index
        ]
        label = f"[{lo_s},{hi_s}]" if last else f"[{lo_s},{hi_s})"
        hit = directional_hit_rate(
            [obs.disagreement for obs in bucket],
            [obs.delta_market for obs in bucket],
        )
        bin_rows.append(
            {
                "bin": label,
                "directional_hit": hit.as_dict(),
                "sample_count": len(bucket),
            }
        )
    return {
        "directional_hit": directional.as_dict(),
        "directional_hit_cluster_lower_ci": directional_ci.get("ci_low"),
        "disagreement_bins": bin_rows,
        "ols_standardized_slope": slope,
        "pearson_disagreement_delta": pearson_correlation(d_vals, delta_vals),
        "rank_disagreement_delta": rank_correlation(d_vals, delta_vals),
        "sample_count": len(observations),
        "slope_bootstrap_ci": slope_ci,
    }


def _horizon_supported(metrics: Mapping[str, Any]) -> bool | None:
    slope = metrics.get("ols_standardized_slope") or {}
    if slope.get("status") != "OK":
        return None
    slope_val = slope.get("slope_standardized_disagreement")
    if slope_val is None or slope_val <= 0.0:
        return False
    ci = metrics.get("slope_bootstrap_ci") or {}
    if ci.get("status") != "OK":
        return None
    ci_low = ci.get("ci_low")
    if not isinstance(ci_low, (int, float)) or ci_low <= 0.0:
        return False
    lower = metrics.get("directional_hit_cluster_lower_ci")
    return not (lower is None or lower <= 0.5)


def evaluate_h2_market_repricing(
    *,
    repricing_rows: Sequence[H2OutcomeFreeRepricingRow],
    clob_points_by_identity: Mapping[str, tuple[PricePoint, ...]],
    probability_provenance: Mapping[str, Any],
) -> dict[str, Any]:
    test_rows = tuple(row for row in repricing_rows if row.stage == "test")
    by_horizon: dict[str, Any] = {}
    supported_flags: dict[int, bool | None] = {}
    for horizon in POSTMORTEM_H2_HORIZON_HOURS:
        observations = build_repricing_observations(
            test_rows,
            clob_points_by_identity=clob_points_by_identity,
            horizon_hours=horizon,
        )
        overall = _metric_block(observations)
        event_relative: dict[str, Any] = {}
        for checkpoint in sorted({obs.checkpoint_lead_hours for obs in observations}):
            subset = [obs for obs in observations if obs.checkpoint_lead_hours == checkpoint]
            event_relative[str(checkpoint)] = _metric_block(subset)
        market_relative: dict[str, Any] = {}
        for obs in observations:
            key = f"{obs.market_relative_elapsed_hours:.3f}"
            market_relative.setdefault(key, []).append(obs)
        market_relative_metrics = {
            key: _metric_block(tuple(items)) for key, items in sorted(market_relative.items())
        }
        supported = _horizon_supported(overall)
        supported_flags[horizon] = supported
        by_horizon[str(horizon)] = {
            "event_relative": {
                "axis": "EVENT_RELATIVE_CHECKPOINT",
                "by_checkpoint": event_relative,
            },
            "market_relative": {
                "axis": "MARKET_RELATIVE_ELAPSED_HOURS",
                "by_elapsed_hours": market_relative_metrics,
            },
            "overall": overall,
            "paired_row_count": len(observations),
        }

    positive_horizons = [h for h, flag in supported_flags.items() if flag is True]
    negative_horizons = [h for h, flag in supported_flags.items() if flag is False]
    undefined_horizons = [h for h, flag in supported_flags.items() if flag is None]
    directions = {
        h: supported_flags[h] for h in POSTMORTEM_H2_HORIZON_HOURS if supported_flags[h] is not None
    }
    unique_dirs = {flag for flag in directions.values()}
    consistent = len(unique_dirs) <= 1 and len(positive_horizons) >= 2
    h2_supported = consistent and len(positive_horizons) >= 2 and True in unique_dirs

    return {
        "clob_overlay": "CORRECTED_DESCRIPTIVE_ONLY",
        "horizons": by_horizon,
        "methodology": {
            "current_price_rule": "latest_valid_corrected_clob_point_observed_at_lte_decision_ts",
            "forward_price_rule": (
                "earliest_valid_corrected_clob_point_observed_at_gte_decision_ts_plus_h"
            ),
            "no_forward_fill": True,
            "no_settlement_labels_used": True,
            "price_semantics": "DESCRIPTIVE_ONLY",
        },
        "population": {
            "diagnostic_population": probability_provenance.get(
                "diagnostic_population", "PHASE45_TEST_ONLY"
            ),
            "stage_scope": "test",
        },
        "probability_provenance": dict(probability_provenance),
        "supported": h2_supported,
        "supported_horizons": positive_horizons,
        "unsupported_horizons": negative_horizons,
        "undefined_horizons": undefined_horizons,
        "consistent_direction_across_supported_horizons": consistent,
    }
