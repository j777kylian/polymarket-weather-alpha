"""Postmortem descriptive statistics: correlation, directional hit, OLS slope."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite, sqrt
from typing import Any

from weather_alpha.phase45.incremental import _solve_linear_system


@dataclass(frozen=True, slots=True)
class DirectionalHitResult:
    hit_rate: float | None
    hits: int
    misses: int
    excluded_zero_delta: int
    excluded_zero_disagreement: int
    sample_count: int
    status: str
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "excluded_zero_delta": self.excluded_zero_delta,
            "excluded_zero_disagreement": self.excluded_zero_disagreement,
            "hit_rate": self.hit_rate,
            "hits": self.hits,
            "misses": self.misses,
            "reason": self.reason,
            "sample_count": self.sample_count,
            "status": self.status,
        }


def pearson_correlation(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) != len(y) or len(x) < 2:
        return None
    mx = sum(x) / len(x)
    my = sum(y) / len(y)
    num = 0.0
    dx2 = 0.0
    dy2 = 0.0
    for xi, yi in zip(x, y, strict=True):
        if not isfinite(xi) or not isfinite(yi):
            return None
        dx = xi - mx
        dy = yi - my
        num += dx * dy
        dx2 += dx * dx
        dy2 += dy * dy
    if dx2 <= 0.0 or dy2 <= 0.0:
        return None
    return num / sqrt(dx2 * dy2)


def _average_ranks(values: Sequence[float]) -> list[float]:
    indexed = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg = (i + j + 2) / 2.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg
        i = j + 1
    return ranks


def rank_correlation(x: Sequence[float], y: Sequence[float]) -> float | None:
    if len(x) != len(y) or len(x) < 2:
        return None
    return pearson_correlation(_average_ranks(list(x)), _average_ranks(list(y)))


def directional_hit_rate(
    disagreement: Sequence[float],
    delta_market: Sequence[float],
) -> DirectionalHitResult:
    if len(disagreement) != len(delta_market):
        raise ValueError("disagreement and delta_market length mismatch")
    hits = misses = excluded_zero_delta = excluded_zero_disagreement = 0
    for d, delta in zip(disagreement, delta_market, strict=True):
        if delta == 0.0:
            excluded_zero_delta += 1
            continue
        if d == 0.0:
            excluded_zero_disagreement += 1
            continue
        if (d > 0.0 and delta > 0.0) or (d < 0.0 and delta < 0.0):
            hits += 1
        else:
            misses += 1
    n = hits + misses
    if n == 0:
        return DirectionalHitResult(
            hit_rate=None,
            hits=0,
            misses=0,
            excluded_zero_delta=excluded_zero_delta,
            excluded_zero_disagreement=excluded_zero_disagreement,
            sample_count=0,
            status="UNAVAILABLE",
            reason="no_nonzero_pairs",
        )
    return DirectionalHitResult(
        hit_rate=hits / n,
        hits=hits,
        misses=misses,
        excluded_zero_delta=excluded_zero_delta,
        excluded_zero_disagreement=excluded_zero_disagreement,
        sample_count=n,
        status="OK",
    )


def standardized_ols_slope_delta_on_disagreement(
    *,
    delta_market: Sequence[float],
    disagreement: Sequence[float],
    current_market: Sequence[float],
) -> dict[str, Any]:
    """OLS delta_market ~ disagreement + current_market (+ intercept); slope on standardized D."""

    n = len(delta_market)
    if n != len(disagreement) or n != len(current_market) or n < 3:
        return {
            "slope_standardized_disagreement": None,
            "status": "UNAVAILABLE",
            "reason": "insufficient_samples",
        }
    d_vals = [float(v) for v in disagreement]
    mean_d = sum(d_vals) / n
    var_d = sum((v - mean_d) ** 2 for v in d_vals)
    if var_d <= 0.0:
        return {
            "slope_standardized_disagreement": None,
            "status": "UNAVAILABLE",
            "reason": "zero_disagreement_variance",
        }
    sd_d = sqrt(var_d / n)
    if sd_d <= 0.0:
        return {
            "slope_standardized_disagreement": None,
            "status": "UNAVAILABLE",
            "reason": "zero_disagreement_scale",
        }
    z_d = [(v - mean_d) / sd_d for v in d_vals]
    k = 3
    xtx = [[0.0 for _ in range(k)] for _ in range(k)]
    xty = [0.0 for _ in range(k)]
    for z, mkt, y in zip(z_d, current_market, delta_market, strict=True):
        x = (1.0, float(z), float(mkt))
        for i in range(k):
            xty[i] += x[i] * float(y)
            for j in range(k):
                xtx[i][j] += x[i] * x[j]
    beta = _solve_linear_system(xtx, xty)
    if beta is None:
        return {
            "slope_standardized_disagreement": None,
            "status": "UNAVAILABLE",
            "reason": "singular_or_numerically_inadequate_design",
        }
    return {
        "coefficients": {
            "current_market": beta[2],
            "disagreement_standardized": beta[1],
            "intercept": beta[0],
        },
        "slope_standardized_disagreement": beta[1],
        "status": "OK",
    }
