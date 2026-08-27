"""Phase 4.2 characterization / QC tables.

Deterministic descriptive counts only. Does not invent forecast probabilities.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from weather_alpha.phase4.corpus import (
    FORECAST_PROBABILITY_UNAVAILABLE_REASON,
    Phase4ResearchRow,
)
from weather_alpha.phase4.method_contract import PHASE4_CALIBRATION_BINS
from weather_alpha.phase4.metrics import assign_bin

# PIT taxonomy keys reported explicitly (including zero counts when absent).
_PIT_TAXONOMY_KEYS = (
    "ACTUAL_FUTURE_LEAKAGE",
    "NO_PRE_DECISION_PRICE",
    "PRICE_HISTORY_EMPTY",
    "PROVIDER_FAILURE",
    "SCHEMA_FAILURE",
    "UNRESOLVED_CORRECTION_REQUIRED",
    "PIT_VALID",
)

_CANONICAL_MISSING_REASONS = frozenset(
    {
        "ACTUAL_FUTURE_LEAKAGE",
        "NO_PRE_DECISION_PRICE",
        "PRICE_HISTORY_EMPTY",
        "VALID_EMPTY",
        "PROVIDER_FAILURE",
        "SCHEMA_FAILURE",
        "UNRESOLVED_CORRECTION_REQUIRED",
    }
)


def _unavailable(reason: str = FORECAST_PROBABILITY_UNAVAILABLE_REASON) -> dict[str, Any]:
    return {"reason": reason, "status": "UNAVAILABLE", "value": None}


def _sorted_count_map(counter: Counter[str]) -> dict[str, int]:
    return {key: counter[key] for key in sorted(counter)}


def _month_key(event_date: str) -> str:
    return event_date[:7]


@dataclass(frozen=True, slots=True)
class Phase4QcReport:
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return dict(self.payload)


def build_phase4_qc(rows: Sequence[Phase4ResearchRow]) -> Phase4QcReport:
    """Build deterministic QC tables for a Phase 4 research corpus."""

    row_list = list(rows)
    n = len(row_list)
    city_counts: Counter[str] = Counter()
    month_counts: Counter[str] = Counter()
    checkpoint_counts: Counter[str] = Counter()
    settlement_counts: Counter[str] = Counter()
    missing_counts: Counter[str] = Counter()
    pit_counts: Counter[str] = Counter()
    market_bin_counts: Counter[str] = Counter()
    event_families: set[str] = set()
    tokens: set[str] = set()
    priced = 0
    settlement_labelled = 0
    forecast_scored = 0
    market_scorable = 0
    track_a = 0
    track_b = 0
    track_c = 0
    track_c_left = 0
    t0_left = 0
    t0_uncensored = 0
    history_present = 0
    valid_empty = 0

    for row in row_list:
        city_counts[row.city] += 1
        month_counts[_month_key(row.event_date)] += 1
        checkpoint_counts[str(row.checkpoint_lead_hours)] += 1
        event_families.add(row.event_family_id)
        tokens.add(row.token_id)
        pit_counts[row.pit_classification] += 1
        if row.settlement_label is None:
            settlement_counts["MISSING"] += 1
        else:
            settlement_counts[str(row.settlement_label)] += 1
            settlement_labelled += 1
        if row.forecast_probability is not None:
            forecast_scored += 1
        if row.market_probability is None:
            reason = row.market_probability_missing_reason or "UNKNOWN"
            missing_counts[reason] += 1
            if reason == "VALID_EMPTY":
                valid_empty += 1
        else:
            priced += 1
            history_present += 1
            index = assign_bin(row.market_probability, PHASE4_CALIBRATION_BINS)
            lo, hi = PHASE4_CALIBRATION_BINS[index]
            last = index == len(PHASE4_CALIBRATION_BINS) - 1
            label = f"[{lo},{hi}]" if last else f"[{lo},{hi})"
            market_bin_counts[label] += 1
            if row.settlement_label is not None:
                market_scorable += 1
        if row.track_a_forecast_calibration:
            track_a += 1
        if row.track_b_fixed_time_market_alpha:
            track_b += 1
        if row.track_c_early_market_alpha_primary:
            track_c += 1
        if row.track_c_left_censored_cohort:
            track_c_left += 1
        if row.t0_left_censored:
            t0_left += 1
        if row.t0_uncensored:
            t0_uncensored += 1

    missing_total = sum(missing_counts.values())
    pit_taxonomy = {key: pit_counts.get(key, 0) for key in _PIT_TAXONOMY_KEYS}
    for key, value in sorted(pit_counts.items()):
        if key not in pit_taxonomy:
            pit_taxonomy[key] = value
    pit_taxonomy_sum = sum(pit_taxonomy.values())

    taxonomy_other = {
        key: value
        for key, value in sorted(missing_counts.items())
        if key not in _CANONICAL_MISSING_REASONS
    }

    # Usable for market/forecast scoring = priced + settlement-labelled only.
    usable_analytical = market_scorable
    reconciliation = {
        "checkpoint_sum": sum(checkpoint_counts.values()),
        "city_sum": sum(city_counts.values()),
        "corpus_row_count": n,
        "forecast_probability_scored_rows": forecast_scored,
        "market_observable_rows": priced,
        "market_scorable_rows": market_scorable,
        "missing_plus_priced": missing_total + priced,
        "month_sum": sum(month_counts.values()),
        "ok": (
            sum(city_counts.values()) == n
            and sum(month_counts.values()) == n
            and sum(checkpoint_counts.values()) == n
            and missing_total + priced == n
            and sum(settlement_counts.values()) == n
            and pit_taxonomy_sum == n
            and settlement_labelled + settlement_counts.get("MISSING", 0) == n
            and forecast_scored == 0
            and market_scorable <= priced
            and market_scorable <= settlement_labelled
            and usable_analytical == market_scorable
        ),
        "pit_taxonomy_sum": pit_taxonomy_sum,
        "row_count": n,
        "settlement_labelled_rows": settlement_labelled,
        "settlement_sum": sum(settlement_counts.values()),
    }

    payload: dict[str, Any] = {
        "accepted_event_family_count": len(event_families),
        "censoring_counts": {
            "t0_left_censored": t0_left,
            "t0_uncensored": t0_uncensored,
            "track_c_left_censored_cohort": track_c_left,
        },
        "checkpoint_distribution": _sorted_count_map(checkpoint_counts),
        "city_distribution": _sorted_count_map(city_counts),
        "corpus_row_count": n,
        "disagreement_by_checkpoint": _unavailable(),
        "disagreement_by_city": _unavailable(),
        "disagreement_distribution": _unavailable(),
        "forecast_probability_distribution": _unavailable(),
        "forecast_probability_scored_rows": forecast_scored,
        "market_history_missing_taxonomy": {
            "ACTUAL_FUTURE_LEAKAGE": pit_taxonomy["ACTUAL_FUTURE_LEAKAGE"],
            "NO_PRE_DECISION_PRICE": pit_taxonomy["NO_PRE_DECISION_PRICE"],
            "PRICE_HISTORY_EMPTY": pit_taxonomy["PRICE_HISTORY_EMPTY"],
            "VALID_EMPTY": valid_empty,
            "PROVIDER_FAILURE": pit_taxonomy["PROVIDER_FAILURE"],
            "SCHEMA_FAILURE": pit_taxonomy["SCHEMA_FAILURE"],
            "other": taxonomy_other,
            "priced_rows": priced,
            "history_present_selected_price": history_present,
        },
        "market_observable_rows": priced,
        "market_probability_distribution": _sorted_count_map(market_bin_counts),
        "market_scorable_rows": market_scorable,
        "month_distribution": _sorted_count_map(month_counts),
        "pit_taxonomy": pit_taxonomy,
        "reconciliation": reconciliation,
        "row_count": n,
        "settlement_labelled_rows": settlement_labelled,
        "settlement_outcome_balance": _sorted_count_map(settlement_counts),
        "token_count": len(tokens),
        "track_counts": {
            "track_a_forecast_calibration": track_a,
            "track_b_fixed_time_market_alpha": track_b,
            "track_c_early_market_alpha_primary": track_c,
            "track_c_left_censored_cohort": track_c_left,
        },
        "usable_analytical_rows": usable_analytical,
    }
    return Phase4QcReport(payload=payload)
