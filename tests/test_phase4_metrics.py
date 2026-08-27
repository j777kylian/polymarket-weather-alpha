"""Phase 4 deterministic metrics utilities."""

from __future__ import annotations

import math

import pytest

from weather_alpha.phase4.metrics import (
    PHASE4_SAFE_EPSILON,
    MetricUnavailable,
    assign_bin,
    binary_auc,
    binary_brier,
    binary_log_loss,
    expected_calibration_error,
    safe_clip_probability,
)


def test_safe_epsilon_is_explicit_and_finite() -> None:
    assert PHASE4_SAFE_EPSILON > 0.0
    assert PHASE4_SAFE_EPSILON < 1e-6
    assert safe_clip_probability(0.0) == PHASE4_SAFE_EPSILON
    assert safe_clip_probability(1.0) == 1.0 - PHASE4_SAFE_EPSILON
    assert safe_clip_probability(0.5) == 0.5
    with pytest.raises(ValueError):
        safe_clip_probability(-0.1)
    with pytest.raises(ValueError):
        safe_clip_probability(1.1)
    with pytest.raises(ValueError):
        safe_clip_probability(float("nan"))


def test_binary_brier_and_log_loss() -> None:
    preds = (0.1, 0.9, 0.5)
    outcomes = (0, 1, 1)
    brier = binary_brier(preds, outcomes)
    assert math.isclose(brier, ((0.1 - 0) ** 2 + (0.9 - 1) ** 2 + (0.5 - 1) ** 2) / 3)
    loss = binary_log_loss(preds, outcomes)
    assert loss > 0.0
    with pytest.raises(ValueError, match="aligned"):
        binary_brier((0.1,), (0, 1))


def test_ece_with_fixed_bins() -> None:
    probs = (0.05, 0.15, 0.55, 0.95)
    outcomes = (0, 0, 1, 1)
    bins = ((0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.0))
    ece = expected_calibration_error(probs, outcomes, bins=bins)
    assert ece >= 0.0
    assert assign_bin(0.05, bins) == 0
    assert assign_bin(0.95, bins) == 3
    with pytest.raises(ValueError, match="bin"):
        assign_bin(1.5, bins)


def test_auc_or_controlled_unavailable() -> None:
    auc = binary_auc((0.1, 0.2, 0.8, 0.9), (0, 0, 1, 1))
    assert auc == 1.0
    unavailable = binary_auc((0.2, 0.3), (1, 1))
    assert isinstance(unavailable, MetricUnavailable)
    assert unavailable.reason
    assert "single_class" in unavailable.reason or "unavailable" in unavailable.reason


def test_disagreement_bucketing_bounds() -> None:
    bins = ((float("-inf"), -0.2), (-0.2, -0.05), (-0.05, 0.05), (0.05, 0.2), (0.2, float("inf")))
    assert assign_bin(-0.5, bins) == 0
    assert assign_bin(0.0, bins) == 2
    assert assign_bin(0.5, bins) == 4
