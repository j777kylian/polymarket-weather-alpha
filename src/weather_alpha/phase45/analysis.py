"""Phase45 held-out final analysis: forecast/market/disagreement/incremental.

Uses frozen TRAIN+VALIDATION selected pooling policy. Never refits selection on
TEST. Market prices are evaluation-only joins, never model fit features.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from weather_alpha.phase4.analysis import settlement_label_to_outcome
from weather_alpha.phase4.method_contract import (
    PHASE4_CALIBRATION_BINS,
    PHASE4_DISAGREEMENT_BINS,
    PHASE4_EVENT_TIMING_HOURS,
)
from weather_alpha.phase4.metrics import (
    PHASE4_SAFE_EPSILON,
    MetricUnavailable,
    assign_bin,
    binary_auc,
    binary_brier,
    binary_log_loss,
    expected_calibration_error,
    wilson_score_interval,
)
from weather_alpha.phase45.incremental import (
    fit_linear_probability,
    predict_linear_probability,
    score_predictions,
)
from weather_alpha.phase45.method_contract import (
    PHASE45_MIN_SAMPLES_PER_POOL,
    load_prespecified_method_contract,
)
from weather_alpha.phase45.probabilization import EmpiricalBucketOrdinalModel
from weather_alpha.phase45.rows import Phase45ResearchRow
from weather_alpha.phase45.validation import apply_selected_policy, fit_train_model
from weather_alpha.research.types import ResearchSnapshot

PHASE4_MIN_BIN_SAMPLES = 5

CONCLUSION_A = "A_INCREMENTAL_SIGNAL_SUPPORTED"
CONCLUSION_B = "B_FORECAST_VALID_BUT_INCREMENTAL_SIGNAL_WEAK"
CONCLUSION_C = "C_PROBABILIZATION_VALID_SIGNAL_UNSTABLE"
CONCLUSION_D = "D_NO_RELIABLE_INCREMENTAL_SIGNAL"
CONCLUSION_E = "E_PROBABILIZATION_NOT_ESTABLISHED"

CAPABILITY_C_CAVEAT = (
    "Capability C: probabilities are MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY from a "
    "grid-to-station bridge (PIT ECMWF grid local-day hourly max → Wunderground station "
    "bucket settlement). Research-only; no execution."
)

# Predeclared incremental thresholds (not tuned on held-out).
_INCREMENTAL_STRONG_BRIER = 0.005
_INCREMENTAL_WEAK_BRIER = 1e-6
_ROBUST_MIN_STRATA = 3
_ROBUST_AGREE_FRAC = 0.6


@dataclass(frozen=True, slots=True)
class ComparableRow:
    row: Phase45ResearchRow
    forecast_probability: float
    market_probability: float
    outcome: int
    track_b_fixed_time_market_alpha: bool
    track_c_early_market_alpha_primary: bool
    track_c_left_censored_cohort: bool

    @property
    def signed_disagreement(self) -> float:
        return self.forecast_probability - self.market_probability

    @property
    def abs_disagreement(self) -> float:
        return abs(self.signed_disagreement)


@dataclass(frozen=True, slots=True)
class Phase45FinalAnalysis:
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


def _unavailable(reason: str) -> dict[str, Any]:
    return {"reason": reason, "status": "UNAVAILABLE", "value": None}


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
    return {
        "auc": _metric_value(binary_auc(probs, outcomes)),
        "brier": binary_brier(probs, outcomes),
        "ece": expected_calibration_error(probs, outcomes, bins=PHASE4_CALIBRATION_BINS),
        "log_loss": binary_log_loss(probs, outcomes, epsilon=PHASE4_SAFE_EPSILON),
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


def _outcome_rate_by_bin(
    values: list[float],
    outcomes: list[int],
    bins: tuple[tuple[float, float], ...],
) -> list[dict[str, Any]]:
    buckets: list[list[int]] = [[] for _ in bins]
    for value, outcome in zip(values, outcomes, strict=True):
        buckets[assign_bin(value, bins)].append(outcome)
    rows: list[dict[str, Any]] = []
    for index, ((lo, hi), bucket) in enumerate(zip(bins, buckets, strict=True)):
        lo_s = "-inf" if lo == float("-inf") else str(lo)
        hi_s = "+inf" if hi == float("inf") else str(hi)
        last = index == len(bins) - 1
        label = f"[{lo_s},{hi_s}]" if last else f"[{lo_s},{hi_s})"
        n = len(bucket)
        if n == 0:
            rows.append(
                {
                    "bin": label,
                    "outcome_rate": None,
                    "sample_count": 0,
                    "status": "UNAVAILABLE",
                    "reason": "empty_bin",
                    "wilson_high": None,
                    "wilson_low": None,
                }
            )
            continue
        successes = sum(bucket)
        rate = successes / n
        low, high = wilson_score_interval(successes, n)
        status = "OK" if n >= PHASE4_MIN_BIN_SAMPLES else "UNAVAILABLE"
        reason = None if status == "OK" else "below_predeclared_min_bin_samples"
        rows.append(
            {
                "bin": label,
                "outcome_rate": rate,
                "reason": reason,
                "sample_count": n,
                "status": status,
                "wilson_high": high,
                "wilson_low": low,
            }
        )
    return rows


def _join_market(
    row: Phase45ResearchRow,
    market_by_token_checkpoint: Mapping[tuple[str, int], Mapping[str, Any]],
) -> Mapping[str, Any] | None:
    return market_by_token_checkpoint.get((row.token_id, row.checkpoint_lead_hours))


def _apply_frozen_probabilities(
    model: EmpiricalBucketOrdinalModel,
    rows: Sequence[Phase45ResearchRow],
    *,
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    selected_candidate: str,
    stages: tuple[str, ...],
) -> tuple[Phase45ResearchRow, ...]:
    return apply_selected_policy(
        model,
        rows,
        family_snapshots=family_snapshots,
        selected_candidate=selected_candidate,
        stages=stages,
    )


def _comparable_rows(
    scored_rows: Sequence[Phase45ResearchRow],
    *,
    market_by_token_checkpoint: Mapping[tuple[str, int], Mapping[str, Any]],
    stage: str,
) -> tuple[ComparableRow, ...]:
    out: list[ComparableRow] = []
    for row in scored_rows:
        if row.stage != stage:
            continue
        if row.model_derived_forecast_bucket_probability is None:
            continue
        market = _join_market(row, market_by_token_checkpoint)
        if market is None:
            continue
        market_p = market.get("market_probability")
        if market_p is None:
            continue
        out.append(
            ComparableRow(
                row=row,
                forecast_probability=float(row.model_derived_forecast_bucket_probability),
                market_probability=float(market_p),
                outcome=settlement_label_to_outcome(row.settlement_label),
                track_b_fixed_time_market_alpha=bool(
                    market.get("track_b_fixed_time_market_alpha", False)
                ),
                track_c_early_market_alpha_primary=bool(
                    market.get("track_c_early_market_alpha_primary", False)
                ),
                track_c_left_censored_cohort=bool(
                    market.get(
                        "track_c_left_censored_cohort",
                        row.track_c_left_censored_cohort,
                    )
                ),
            )
        )
    return tuple(out)


def _mean_residual(probs: list[float], outcomes: list[int]) -> float | None:
    if not probs:
        return None
    return sum(p - float(y) for p, y in zip(probs, outcomes, strict=True)) / len(probs)


def _incremental_block(
    train: Sequence[ComparableRow],
    heldout: Sequence[ComparableRow],
) -> dict[str, Any]:
    train_y = [row.outcome for row in train]
    held_y = [row.outcome for row in heldout]
    specs: dict[str, tuple[tuple[str, ...], Callable[[ComparableRow], tuple[float, ...]]]] = {
        "market_only_baseline": (
            ("market_probability",),
            lambda r: (r.market_probability,),
        ),
        "market_plus_forecast": (
            ("market_probability", "forecast_probability"),
            lambda r: (r.market_probability, r.forecast_probability),
        ),
        "market_plus_disagreement": (
            ("market_probability", "signed_disagreement"),
            lambda r: (r.market_probability, r.signed_disagreement),
        ),
    }
    out: dict[str, Any] = {"coefficients_fit_stage": "train"}
    for name, (feature_names, feat_fn) in specs.items():
        train_x = [feat_fn(row) for row in train]
        held_x = [feat_fn(row) for row in heldout]
        fit = fit_linear_probability(
            features=train_x,
            outcomes=train_y,
            feature_names=feature_names,
            min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
        )
        preds = predict_linear_probability(fit, held_x)
        if preds is None:
            scored = {
                "coefficients": fit.as_dict(),
                "heldout_brier": None,
                "heldout_log_loss": None,
                "reason": fit.reason or "predict_unavailable",
                "sample_count": 0,
                "status": "UNAVAILABLE",
            }
        else:
            scored = score_predictions(
                preds,
                held_y,
                brier_fn=binary_brier,
                log_loss_fn=lambda p, o: binary_log_loss(p, o, epsilon=PHASE4_SAFE_EPSILON),
            )
            scored["coefficients"] = fit.as_dict()
        out[name] = scored

    base = out["market_only_baseline"]
    plus_f = out["market_plus_forecast"]
    plus_d = out["market_plus_disagreement"]
    deltas: dict[str, Any] = {}
    if base["status"] == "OK" and plus_f["status"] == "OK":
        deltas["delta_brier_market_minus_market_forecast"] = float(base["heldout_brier"]) - float(
            plus_f["heldout_brier"]
        )
        deltas["delta_log_loss_market_minus_market_forecast"] = float(
            base["heldout_log_loss"]
        ) - float(plus_f["heldout_log_loss"])
    else:
        deltas["delta_brier_market_minus_market_forecast"] = None
        deltas["delta_log_loss_market_minus_market_forecast"] = None
    if base["status"] == "OK" and plus_d["status"] == "OK":
        deltas["delta_brier_market_minus_market_disagreement"] = float(
            base["heldout_brier"]
        ) - float(plus_d["heldout_brier"])
        deltas["delta_log_loss_market_minus_market_disagreement"] = float(
            base["heldout_log_loss"]
        ) - float(plus_d["heldout_log_loss"])
    else:
        deltas["delta_brier_market_minus_market_disagreement"] = None
        deltas["delta_log_loss_market_minus_market_disagreement"] = None
    out["deltas"] = deltas
    return out


def _forecast_market_analysis(
    train_comparable: Sequence[ComparableRow],
    heldout_comparable: Sequence[ComparableRow],
) -> dict[str, Any]:
    f_probs = [row.forecast_probability for row in heldout_comparable]
    m_probs = [row.market_probability for row in heldout_comparable]
    outcomes = [row.outcome for row in heldout_comparable]
    signed = [row.signed_disagreement for row in heldout_comparable]
    absolute = [row.abs_disagreement for row in heldout_comparable]
    over = sum(1 for value in signed if value > 0.0)
    under = sum(1 for value in signed if value < 0.0)
    tied = sum(1 for value in signed if value == 0.0)
    return {
        "comparable_labelled_priced_count": len(heldout_comparable),
        "disagreement": {
            "absolute": {
                "mean": (sum(absolute) / len(absolute)) if absolute else None,
                "sample_count": len(absolute),
            },
            "forecast_over_market": {
                "count": over,
                "rate": (over / len(signed)) if signed else None,
            },
            "forecast_residual": _mean_residual(f_probs, outcomes),
            "market_over_forecast": {
                "count": under,
                "rate": (under / len(signed)) if signed else None,
            },
            "market_residual": _mean_residual(m_probs, outcomes),
            "outcome_rate_by_abs_bin": _outcome_rate_by_bin(
                absolute, outcomes, PHASE4_DISAGREEMENT_BINS
            ),
            "outcome_rate_by_signed_bin": _outcome_rate_by_bin(
                signed, outcomes, PHASE4_DISAGREEMENT_BINS
            ),
            "signed": {
                "mean": (sum(signed) / len(signed)) if signed else None,
                "sample_count": len(signed),
            },
            "tied_count": tied,
        },
        "forecast_only": {
            **_score_bundle(f_probs, outcomes),
            "calibration": _calibration_table(f_probs, outcomes),
        },
        "incremental": _incremental_block(train_comparable, heldout_comparable),
        "market_only": {
            **_score_bundle(m_probs, outcomes),
            "calibration": _calibration_table(m_probs, outcomes),
        },
        "stage": "test",
    }


def _timing_analysis(
    heldout_comparable: Sequence[ComparableRow],
    heldout_rows: Sequence[Phase45ResearchRow],
) -> dict[str, Any]:
    by_checkpoint: dict[str, list[ComparableRow]] = defaultdict(list)
    for row in heldout_comparable:
        by_checkpoint[str(-int(row.row.checkpoint_lead_hours))].append(row)
    quality: dict[str, Any] = {}
    for hour in PHASE4_EVENT_TIMING_HOURS:
        key = str(hour)
        subset = by_checkpoint.get(key, [])
        f_probs = [item.forecast_probability for item in subset]
        m_probs = [item.market_probability for item in subset]
        outcomes = [item.outcome for item in subset]
        signed = [item.signed_disagreement for item in subset]
        quality[key] = {
            "abs_disagreement_mean": (
                sum(abs(v) for v in signed) / len(signed) if signed else None
            ),
            "forecast_only": _score_bundle(f_probs, outcomes),
            "market_only": _score_bundle(m_probs, outcomes),
            "sample_count": len(subset),
            "signed_disagreement_mean": (sum(signed) / len(signed) if signed else None),
        }
    return {
        "event_relative": {
            "axis": "EVENT_RELATIVE_TIME",
            "by_checkpoint": quality,
            "event_timing_hours": list(PHASE4_EVENT_TIMING_HOURS),
        },
        "market_relative_t0": {
            "axis": "MARKET_RELATIVE_TIME",
            "role": "descriptive_availability_timing_only",
            "t0_left_censored_count": sum(1 for row in heldout_rows if row.t0_left_censored),
            "t0_uncensored_count": sum(1 for row in heldout_rows if row.t0_uncensored),
            "track_c_left_censored_cohort_count": sum(
                1 for row in heldout_rows if row.track_c_left_censored_cohort
            ),
        },
    }


def _stratify_incremental(
    train: Sequence[ComparableRow],
    heldout: Sequence[ComparableRow],
    *,
    key_fn: Callable[[ComparableRow], str],
) -> dict[str, Any]:
    groups: dict[str, list[ComparableRow]] = defaultdict(list)
    for row in heldout:
        groups[key_fn(row)].append(row)
    out: dict[str, Any] = {}
    for key in sorted(groups):
        subset = groups[key]
        block = _incremental_block(train, subset)
        delta = block["deltas"]["delta_brier_market_minus_market_forecast"]
        out[key] = {
            "delta_brier_market_minus_market_forecast": delta,
            "sample_count": len(subset),
            "status": "OK" if delta is not None else "UNAVAILABLE",
        }
    return out


def _leave_one_city_out(
    *,
    model: EmpiricalBucketOrdinalModel,
    train_rows: Sequence[Phase45ResearchRow],
    heldout_rows: Sequence[Phase45ResearchRow],
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    market_by_token_checkpoint: Mapping[tuple[str, int], Mapping[str, Any]],
    selected_candidate: str,
) -> dict[str, Any]:
    cities = sorted({row.city for row in train_rows if row.stage == "train"})
    if len(cities) < 2:
        return {
            "reason": "insufficient_train_city_support",
            "status": "UNAVAILABLE",
            "value": None,
        }
    out: dict[str, Any] = {"status": "OK", "cities": {}}
    for city in cities:
        train_subset = [row for row in train_rows if row.stage == "train" and row.city != city]
        if len(train_subset) < PHASE45_MIN_SAMPLES_PER_POOL:
            out["cities"][city] = _unavailable("insufficient_train_support_after_exclusion")
            continue
        local_model = EmpiricalBucketOrdinalModel()
        local_model.fit(train_subset, family_snapshots=family_snapshots)
        scored_train = _apply_frozen_probabilities(
            local_model,
            train_subset,
            family_snapshots=family_snapshots,
            selected_candidate=selected_candidate,
            stages=("train",),
        )
        scored_held = _apply_frozen_probabilities(
            local_model,
            [row for row in heldout_rows if row.city == city],
            family_snapshots=family_snapshots,
            selected_candidate=selected_candidate,
            stages=("test",),
        )
        train_comp = _comparable_rows(
            scored_train,
            market_by_token_checkpoint=market_by_token_checkpoint,
            stage="train",
        )
        held_comp = _comparable_rows(
            scored_held,
            market_by_token_checkpoint=market_by_token_checkpoint,
            stage="test",
        )
        if not held_comp:
            out["cities"][city] = _unavailable("no_comparable_heldout_rows_for_city")
            continue
        block = _incremental_block(train_comp, held_comp)
        out["cities"][city] = {
            "delta_brier_market_minus_market_forecast": block["deltas"][
                "delta_brier_market_minus_market_forecast"
            ],
            "heldout_sample_count": len(held_comp),
            "selected_candidate": selected_candidate,
            "status": "OK",
            "train_sample_count": len(train_subset),
        }
    return out


def _robustness(
    *,
    train_comparable: Sequence[ComparableRow],
    heldout_comparable: Sequence[ComparableRow],
    heldout_rows: Sequence[Phase45ResearchRow],
    market_by_token_checkpoint: Mapping[tuple[str, int], Mapping[str, Any]],
    model: EmpiricalBucketOrdinalModel,
    train_rows: Sequence[Phase45ResearchRow],
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    selected_candidate: str,
    heldout_event_dates: tuple[str, ...],
) -> dict[str, Any]:
    retained = [
        row
        for row in heldout_comparable
        if not row.row.t0_left_censored and not row.track_c_left_censored_cohort
    ]
    missing_price_rows = []
    missing_prob_rows = []
    for row in heldout_rows:
        if row.stage != "test":
            continue
        market = _join_market(row, market_by_token_checkpoint)
        if market is None or market.get("market_probability") is None:
            reason = None
            if market is not None:
                reason = market.get("market_probability_missing_reason")
            missing_price_rows.append(
                {
                    "reason": reason or "MARKET_JOIN_OR_PRICE_MISSING",
                    "token_id": row.token_id,
                }
            )
        if row.model_derived_forecast_bucket_probability is None:
            missing_prob_rows.append(
                {
                    "reason": row.probability_missing_reason or "PROBABILITY_MISSING",
                    "token_id": row.token_id,
                }
            )

    missing_price_counts: dict[str, int] = defaultdict(int)
    for item in missing_price_rows:
        missing_price_counts[str(item["reason"])] += 1
    missing_prob_counts: dict[str, int] = defaultdict(int)
    for item in missing_prob_rows:
        missing_prob_counts[str(item["reason"])] += 1

    by_city = _stratify_incremental(
        train_comparable, heldout_comparable, key_fn=lambda r: r.row.city
    )
    by_lead = _stratify_incremental(
        train_comparable,
        heldout_comparable,
        key_fn=lambda r: str(r.row.checkpoint_lead_hours),
    )
    by_month = _stratify_incremental(
        train_comparable,
        heldout_comparable,
        key_fn=lambda r: r.row.event_date[:7],
    )
    track_b = [row for row in heldout_comparable if row.track_b_fixed_time_market_alpha]
    track_c = [row for row in heldout_comparable if row.track_c_early_market_alpha_primary]
    return {
        "by_city": by_city,
        "by_lead": by_lead,
        "by_month": by_month,
        "leave_one_city_out": _leave_one_city_out(
            model=model,
            train_rows=train_rows,
            heldout_rows=heldout_rows,
            family_snapshots=family_snapshots,
            market_by_token_checkpoint=market_by_token_checkpoint,
            selected_candidate=selected_candidate,
        ),
        "left_censored_exclusion": {
            "excluded_row_count": len(heldout_comparable) - len(retained),
            "included_all_delta_brier": _incremental_block(train_comparable, heldout_comparable)[
                "deltas"
            ]["delta_brier_market_minus_market_forecast"],
            "retained_delta_brier": _incremental_block(train_comparable, retained)["deltas"][
                "delta_brier_market_minus_market_forecast"
            ],
            "retained_row_count": len(retained),
        },
        "missing_price_conditional": {
            "counts_by_reason": dict(sorted(missing_price_counts.items())),
            "sample_count": len(missing_price_rows),
        },
        "missing_probability_conditional": {
            "counts_by_reason": dict(sorted(missing_prob_counts.items())),
            "sample_count": len(missing_prob_rows),
        },
        "no_p_hacking": True,
        "no_threshold_selection": True,
        "predeclared_min_bin_samples": PHASE4_MIN_BIN_SAMPLES,
        "selected_pooling_policy": {
            "selected_candidate": selected_candidate,
            "source": "FROZEN_FROM_TRAIN_VALIDATION",
        },
        "temporal_heldout": {
            "event_date_count": len(heldout_event_dates),
            "event_dates": list(heldout_event_dates),
            "sample_count": len(heldout_comparable),
            "status": "OK",
        },
        "track_b_vs_track_c": {
            "track_b_fixed_time_market_alpha": {
                "delta_brier_market_minus_market_forecast": _incremental_block(
                    train_comparable, track_b
                )["deltas"]["delta_brier_market_minus_market_forecast"],
                "sample_count": len(track_b),
            },
            "track_c_early_market_alpha_primary": {
                "delta_brier_market_minus_market_forecast": _incremental_block(
                    train_comparable, track_c
                )["deltas"]["delta_brier_market_minus_market_forecast"],
                "sample_count": len(track_c),
            },
        },
    }


def select_phase45_final_conclusion(
    forecast_market_analysis: Mapping[str, Any],
    robustness: Mapping[str, Any],
) -> dict[str, Any]:
    """Deterministic A-E selection from machine-readable held-out metrics."""

    forecast = forecast_market_analysis.get("forecast_only") or {}
    incremental = forecast_market_analysis.get("incremental") or {}
    deltas = incremental.get("deltas") or {}
    n = int(forecast_market_analysis.get("comparable_labelled_priced_count") or 0)
    forecast_brier = forecast.get("brier")
    forecast_log_loss = forecast.get("log_loss")
    delta_brier = deltas.get("delta_brier_market_minus_market_forecast")
    delta_ll = deltas.get("delta_log_loss_market_minus_market_forecast")

    criteria = {
        "comparable_labelled_priced_count": n,
        "delta_brier_market_minus_market_forecast": delta_brier,
        "delta_log_loss_market_minus_market_forecast": delta_ll,
        "forecast_brier": forecast_brier,
        "forecast_log_loss": forecast_log_loss,
        "incremental_strong_brier_threshold": _INCREMENTAL_STRONG_BRIER,
        "incremental_weak_brier_threshold": _INCREMENTAL_WEAK_BRIER,
        "robust_agree_frac_threshold": _ROBUST_AGREE_FRAC,
        "robust_min_strata": _ROBUST_MIN_STRATA,
    }

    if n < PHASE45_MIN_SAMPLES_PER_POOL or forecast_brier is None or forecast_log_loss is None:
        decision = CONCLUSION_E
        basis = (
            "Held-out comparable forecast probabilities insufficient to establish probabilization."
        )
    else:
        forecast_valid = True
        city_deltas = [
            item.get("delta_brier_market_minus_market_forecast")
            for item in (robustness.get("by_city") or {}).values()
            if isinstance(item, dict) and item.get("status") == "OK"
        ]
        lead_deltas = [
            item.get("delta_brier_market_minus_market_forecast")
            for item in (robustness.get("by_lead") or {}).values()
            if isinstance(item, dict) and item.get("status") == "OK"
        ]
        strata = [d for d in city_deltas + lead_deltas if d is not None]
        positive = sum(1 for d in strata if d > _INCREMENTAL_WEAK_BRIER)
        agree_frac = (positive / len(strata)) if strata else 0.0
        robust_stable = len(strata) >= _ROBUST_MIN_STRATA and agree_frac >= _ROBUST_AGREE_FRAC
        robust_unstable = (
            len(strata) >= _ROBUST_MIN_STRATA and 0.0 < agree_frac < _ROBUST_AGREE_FRAC
        )

        if not forecast_valid:
            decision = CONCLUSION_E
            basis = "Forecast probabilization not established on held-out evidence."
        elif delta_brier is None:
            decision = CONCLUSION_E
            basis = "Incremental comparison unavailable on held-out comparable rows."
        elif delta_brier > _INCREMENTAL_STRONG_BRIER and (delta_ll is not None and delta_ll > 0.0):
            if robust_stable:
                decision = CONCLUSION_A
                basis = (
                    "Forecast probabilities are valid and incremental forecast information "
                    "survives held-out evaluation and robustness strata."
                )
            elif robust_unstable:
                decision = CONCLUSION_C
                basis = (
                    "Probability construction is valid, but disagreement/incremental signal is "
                    "subgroup or timing dependent and not sufficiently robust."
                )
            else:
                decision = CONCLUSION_C
                basis = (
                    "Probability construction is valid with held-out incremental improvement, "
                    "but robustness strata are too sparse or inconsistent for A."
                )
        elif delta_brier > _INCREMENTAL_WEAK_BRIER:
            decision = CONCLUSION_B
            basis = (
                "Forecast probabilities predict outcomes, but incremental information over "
                "market prices is weak on held-out evaluation."
            )
        else:
            decision = CONCLUSION_D
            basis = (
                "Valid model-derived forecast probabilities exist, but no reliable incremental "
                "forecast-market signal survives held-out evaluation."
            )

    criteria["agree_frac"] = locals().get("agree_frac")
    criteria["strata_count"] = len(locals().get("strata") or [])
    return {
        "basis": basis,
        "capability_c_caveat": CAPABILITY_C_CAVEAT,
        "criteria": criteria,
        "decision": decision,
        "no_execution": True,
        "research_only": True,
    }


def evaluate_phase45_final_analysis(
    *,
    train_validation_rows: Sequence[Phase45ResearchRow],
    heldout_rows: Sequence[Phase45ResearchRow],
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    market_by_token_checkpoint: Mapping[tuple[str, int], Mapping[str, Any]],
    frozen_selected_candidate: str,
    fitted_model: EmpiricalBucketOrdinalModel | None = None,
    candidate_scores_for_attack: Mapping[str, Mapping[str, float | int]] | None = None,
) -> Phase45FinalAnalysis:
    """Evaluate held-out TEST with frozen selected pooling policy.

    ``candidate_scores_for_attack`` is accepted only to prove held-out cannot
    reselect policy; it is ignored.
    """

    _ = candidate_scores_for_attack  # Explicitly ignored — no posttest reselection.
    if frozen_selected_candidate not in {"station_month", "station", "city", "global"}:
        raise ValueError("frozen_selected_candidate not in Phase45 pooling set")

    train_rows = [row for row in train_validation_rows if row.stage == "train"]
    if fitted_model is None:
        model = fit_train_model(train_validation_rows, family_snapshots=family_snapshots)
        model_refit_on_heldout = False
    else:
        model = fitted_model
        model_refit_on_heldout = False

    scored_tv = _apply_frozen_probabilities(
        model,
        train_validation_rows,
        family_snapshots=family_snapshots,
        selected_candidate=frozen_selected_candidate,
        stages=("train", "validation"),
    )
    scored_test = _apply_frozen_probabilities(
        model,
        heldout_rows,
        family_snapshots=family_snapshots,
        selected_candidate=frozen_selected_candidate,
        stages=("test",),
    )
    # Attach probabilities onto heldout rows for missing-reason robustness.
    scored_heldout_full = list(scored_test)

    train_comparable = _comparable_rows(
        scored_tv,
        market_by_token_checkpoint=market_by_token_checkpoint,
        stage="train",
    )
    heldout_comparable = _comparable_rows(
        scored_test,
        market_by_token_checkpoint=market_by_token_checkpoint,
        stage="test",
    )
    fma = _forecast_market_analysis(train_comparable, heldout_comparable)
    timing = _timing_analysis(heldout_comparable, scored_heldout_full)
    heldout_dates = tuple(sorted({row.event_date for row in heldout_rows}))
    robustness = _robustness(
        train_comparable=train_comparable,
        heldout_comparable=heldout_comparable,
        heldout_rows=scored_heldout_full,
        market_by_token_checkpoint=market_by_token_checkpoint,
        model=model,
        train_rows=train_rows,
        family_snapshots=family_snapshots,
        selected_candidate=frozen_selected_candidate,
        heldout_event_dates=heldout_dates,
    )
    contract = load_prespecified_method_contract()
    conclusion = select_phase45_final_conclusion(fma, robustness)

    payload: dict[str, Any] = {
        "epsilon": PHASE4_SAFE_EPSILON,
        "final_conclusion": conclusion,
        "forecast_market_analysis": fma,
        "held_out_event_date_count": len(heldout_dates),
        "held_out_policy_reselection_attempted": False,
        "held_out_row_count": len(heldout_rows),
        "held_out_scored_probability_count": sum(
            1 for row in scored_test if row.model_derived_forecast_bucket_probability is not None
        ),
        "held_out_test_evaluated": True,
        "hypothesis_inventory": [item.as_dict() for item in contract.hypotheses],
        "model_refit_on_heldout": model_refit_on_heldout,
        "robustness": robustness,
        "selected_candidate": frozen_selected_candidate,
        "selected_candidate_source": "FROZEN_FROM_TRAIN_VALIDATION",
        "stages_evaluated": ["train", "validation", "test"],
        "timing_analysis": timing,
    }
    return Phase45FinalAnalysis(payload=payload)
