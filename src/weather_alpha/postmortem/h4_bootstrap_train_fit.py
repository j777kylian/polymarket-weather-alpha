"""H4 bootstrap over fixed snapshot score rows (no refit, no Phase45 imports)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from weather_alpha.postmortem.constants import (
    H4_BRIER_PRACTICAL_THRESHOLD,
    H4_TARGET_DELTA_BRIER,
    H4_TARGET_DELTA_LOGLOSS,
    PHASE45_FROZEN_SELECTED_POLICY,
    POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
)
from weather_alpha.postmortem.h4_float64_kernel import (
    float64_json_text,
    heldout_incremental_delta_brier_float64,
    heldout_incremental_delta_logloss_float64,
    to_float64_json_canonical,
)
from weather_alpha.postmortem.h4_snapshot import H4ScoreSnapshotRow

__all__ = [
    "PHASE45_FROZEN_SELECTED_POLICY",
    "assert_frozen_city_pooling_policy",
    "bootstrap_incremental_metrics",
]


def assert_frozen_city_pooling_policy(selected_candidate: str) -> None:
    if selected_candidate != PHASE45_FROZEN_SELECTED_POLICY:
        raise ValueError(
            "H4 requires frozen Phase45 selected pooling policy "
            f"{PHASE45_FROZEN_SELECTED_POLICY!r}, got {selected_candidate!r}"
        )


def _lcg(seed: int) -> Callable[[], float]:
    state = seed & 0xFFFFFFFF

    def _rand() -> float:
        nonlocal state
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        return state / 0x100000000

    return _rand


def _resample_clustered_rows(
    groups: Mapping[str, Sequence[H4ScoreSnapshotRow]],
    *,
    replications: int,
    seed: int,
) -> list[list[H4ScoreSnapshotRow]]:
    keys = sorted(groups)
    if not keys:
        return []
    n = len(keys)
    rand = _lcg(seed)
    samples: list[list[H4ScoreSnapshotRow]] = []
    for _ in range(replications):
        draw: list[H4ScoreSnapshotRow] = []
        for _ in range(n):
            key = keys[int(rand() * n) % n]
            draw.extend(groups[key])
        samples.append(draw)
    return samples


def _float64_percentile(sorted_values: Sequence[float], quantile: float) -> float:
    if not sorted_values:
        raise ValueError("percentile requires non-empty values")
    if quantile < 0.0 or quantile > 1.0:
        raise ValueError("quantile must be within [0, 1]")
    index = int(quantile * len(sorted_values))
    if index >= len(sorted_values):
        index = len(sorted_values) - 1
    return sorted_values[index]


def _cluster_bootstrap_percentile_ci(
    groups: Mapping[str, Sequence[H4ScoreSnapshotRow]],
    *,
    metric_fn: Callable[[list[H4ScoreSnapshotRow]], float | None],
    replications: int = POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    seed: int = POSTMORTEM_BOOTSTRAP_SEED,
    ci_percentile: int = POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
) -> dict[str, Any]:
    keys = sorted(groups)
    if not keys or any(not groups[key] for key in keys):
        return {
            "ci_high": None,
            "ci_low": None,
            "mean": None,
            "median": None,
            "n_clusters": len(keys),
            "n_replications": replications,
            "status": "UNAVAILABLE",
            "reason": "empty_or_incomplete_clusters",
        }
    flat = [item for key in keys for item in groups[key]]
    observed = metric_fn(list(flat))
    if observed is None:
        return {
            "ci_high": None,
            "ci_low": None,
            "mean": None,
            "median": None,
            "n_clusters": len(keys),
            "n_replications": replications,
            "status": "UNAVAILABLE",
            "reason": "metric_unavailable_on_observed_sample",
        }
    alpha = (100 - ci_percentile) / 100
    lo_q = alpha / 2
    hi_q = 1.0 - alpha / 2
    boot_values: list[float] = []
    for draw in _resample_clustered_rows(groups, replications=replications, seed=seed):
        value = metric_fn(draw)
        if value is not None:
            boot_values.append(value)
    if not boot_values:
        return {
            "ci_high": None,
            "ci_low": None,
            "mean": float64_json_text(observed),
            "median": None,
            "n_clusters": len(keys),
            "n_replications": replications,
            "status": "UNAVAILABLE",
            "reason": "bootstrap_metric_unavailable",
        }
    boot_values.sort()
    return {
        "ci_high": float64_json_text(_float64_percentile(boot_values, hi_q)),
        "ci_low": float64_json_text(_float64_percentile(boot_values, lo_q)),
        "mean": float64_json_text(observed),
        "median": float64_json_text(_float64_percentile(boot_values, 0.5)),
        "n_clusters": len(keys),
        "n_replications": replications,
        "percentile_hi_q": float64_json_text(hi_q),
        "percentile_lo_q": float64_json_text(lo_q),
        "status": "OK",
    }


def _cluster_bootstrap_probability(
    groups: Mapping[str, Sequence[H4ScoreSnapshotRow]],
    *,
    metric_fn: Callable[[list[H4ScoreSnapshotRow]], float | None],
    threshold: float,
    replications: int = POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    seed: int = POSTMORTEM_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    keys = sorted(groups)
    if not keys:
        return {
            "probability": None,
            "status": "UNAVAILABLE",
            "reason": "empty_clusters",
            "threshold": float64_json_text(threshold),
        }
    boot_values: list[float] = []
    for draw in _resample_clustered_rows(groups, replications=replications, seed=seed):
        value = metric_fn(draw)
        if value is not None:
            boot_values.append(value)
    if not boot_values:
        return {
            "probability": None,
            "status": "UNAVAILABLE",
            "reason": "bootstrap_metric_unavailable",
            "threshold": float64_json_text(threshold),
        }
    hits = sum(1 for value in boot_values if value > threshold)
    probability = hits / len(boot_values)
    return {
        "n_replications": len(boot_values),
        "probability": float64_json_text(probability),
        "status": "OK",
        "threshold": float64_json_text(threshold),
    }


def bootstrap_incremental_metrics(
    heldout_groups: Mapping[str, Sequence[H4ScoreSnapshotRow]],
) -> dict[str, Any]:
    practical_threshold = to_float64_json_canonical(H4_BRIER_PRACTICAL_THRESHOLD)

    def _brier(rows: list[H4ScoreSnapshotRow]) -> float | None:
        return heldout_incremental_delta_brier_float64(rows)

    def _logloss(rows: list[H4ScoreSnapshotRow]) -> float | None:
        return heldout_incremental_delta_logloss_float64(rows)

    brier_ci = _cluster_bootstrap_percentile_ci(heldout_groups, metric_fn=_brier)
    logloss_ci = _cluster_bootstrap_percentile_ci(heldout_groups, metric_fn=_logloss)
    p_gt_0 = _cluster_bootstrap_probability(
        heldout_groups,
        metric_fn=_brier,
        threshold=0.0,
    )
    p_gt_thr = _cluster_bootstrap_probability(
        heldout_groups,
        metric_fn=_brier,
        threshold=practical_threshold,
    )
    return {
        H4_TARGET_DELTA_BRIER: {
            "bootstrap_ci": brier_ci,
            "P_delta_greater_than_0": p_gt_0,
            "P_delta_greater_than_practical_threshold": p_gt_thr,
        },
        H4_TARGET_DELTA_LOGLOSS: {
            "bootstrap_ci": logloss_ci,
        },
    }
