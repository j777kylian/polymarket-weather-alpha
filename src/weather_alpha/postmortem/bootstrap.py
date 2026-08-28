"""Deterministic event-family clustered bootstrap for postmortem diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from weather_alpha.postmortem.method_contract import (
    POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
)

__all__ = [
    "POSTMORTEM_BOOTSTRAP_REPLICATIONS",
    "POSTMORTEM_BOOTSTRAP_SEED",
    "cluster_bootstrap_percentile_ci",
    "cluster_bootstrap_probability",
]


def _lcg(seed: int) -> Callable[[], float]:
    state = seed & 0xFFFFFFFF

    def _rand() -> float:
        nonlocal state
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        return state / 0x100000000

    return _rand


def _resample_clustered_rows(
    groups: Mapping[str, Sequence[Any]],
    *,
    replications: int,
    seed: int,
) -> list[list[Any]]:
    keys = sorted(groups)
    if not keys:
        return []
    n = len(keys)
    rand = _lcg(seed)
    samples: list[list[Any]] = []
    for _ in range(replications):
        draw: list[Any] = []
        for _ in range(n):
            key = keys[int(rand() * n) % n]
            draw.extend(groups[key])
        samples.append(draw)
    return samples


def cluster_bootstrap_percentile_ci(
    groups: Mapping[str, Sequence[Any]],
    *,
    metric_fn: Callable[[list[Any]], float | None],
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
            "n_clusters": len(keys),
            "n_replications": replications,
            "status": "UNAVAILABLE",
            "reason": "metric_unavailable_on_observed_sample",
        }
    alpha = (100 - ci_percentile) / 100.0
    lo_q = alpha / 2.0
    hi_q = 1.0 - alpha / 2.0
    boot_values: list[float] = []
    for draw in _resample_clustered_rows(groups, replications=replications, seed=seed):
        value = metric_fn(draw)
        if value is not None:
            boot_values.append(value)
    if not boot_values:
        return {
            "ci_high": None,
            "ci_low": None,
            "mean": observed,
            "n_clusters": len(keys),
            "n_replications": replications,
            "status": "UNAVAILABLE",
            "reason": "bootstrap_metric_unavailable",
        }
    boot_values.sort()
    lo_idx = max(0, int(lo_q * len(boot_values)))
    hi_idx = min(len(boot_values) - 1, int(hi_q * len(boot_values)))
    return {
        "ci_high": boot_values[hi_idx],
        "ci_low": boot_values[lo_idx],
        "mean": observed,
        "n_clusters": len(keys),
        "n_replications": replications,
        "percentile_hi_q": hi_q,
        "percentile_lo_q": lo_q,
        "status": "OK",
    }


def cluster_bootstrap_probability(
    groups: Mapping[str, Sequence[Any]],
    *,
    metric_fn: Callable[[list[Any]], float | None],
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
            "threshold": threshold,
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
            "threshold": threshold,
        }
    hits = sum(1 for value in boot_values if value > threshold)
    return {
        "n_replications": len(boot_values),
        "probability": hits / len(boot_values),
        "status": "OK",
        "threshold": threshold,
    }
