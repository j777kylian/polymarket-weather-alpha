"""Postmortem stats helpers."""

from __future__ import annotations

from weather_alpha.postmortem.stats import (
    directional_hit_rate,
    pearson_correlation,
    rank_correlation,
    standardized_ols_slope_delta_on_disagreement,
)


def test_rank_correlation_average_ties() -> None:
    x = [1.0, 2.0, 2.0, 4.0]
    y = [1.0, 2.0, 2.0, 4.0]
    assert rank_correlation(x, y) == 1.0


def test_directional_hit_excludes_zero_delta() -> None:
    result = directional_hit_rate([0.1, -0.1, 0.2], [0.0, -0.1, 0.2])
    assert result.excluded_zero_delta == 1
    assert result.hits == 2
    assert result.sample_count == 2


def test_standardized_ols_slope_ok() -> None:
    d = [0.1, 0.2, -0.1, 0.3]
    market = [0.4, 0.5, 0.6, 0.45]
    delta = [0.05, 0.04, -0.02, 0.06]
    out = standardized_ols_slope_delta_on_disagreement(
        delta_market=delta,
        disagreement=d,
        current_market=market,
    )
    assert out["status"] == "OK"
    assert out["slope_standardized_disagreement"] is not None


def test_pearson_requires_two_points() -> None:
    assert pearson_correlation([1.0], [2.0]) is None
