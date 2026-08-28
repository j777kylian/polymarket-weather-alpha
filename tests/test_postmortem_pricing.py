"""Postmortem corrected CLOB price selection."""

from __future__ import annotations

from datetime import UTC, datetime

from weather_alpha.postmortem.pricing import select_current_and_forward_prices
from weather_alpha.research.prices import PricePoint


def test_forward_selects_earliest_valid_at_or_after_horizon() -> None:
    decision = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    points = (
        PricePoint(observed_at=datetime(2026, 3, 1, 11, 0, tzinfo=UTC), price=0.4),
        PricePoint(observed_at=datetime(2026, 3, 1, 13, 30, tzinfo=UTC), price=0.45),
        PricePoint(observed_at=datetime(2026, 3, 1, 13, 45, tzinfo=UTC), price=0.44),
    )
    out = select_current_and_forward_prices(points, decision_ts=decision, horizon_hours=1)
    assert out["current_price"] == 0.4
    assert out["forward_price"] == 0.45
    assert out["missing_reason"] is None


def test_no_forward_fill_when_forward_missing() -> None:
    decision = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    points = (PricePoint(observed_at=datetime(2026, 3, 1, 11, 0, tzinfo=UTC), price=0.4),)
    out = select_current_and_forward_prices(points, decision_ts=decision, horizon_hours=6)
    assert out["forward_price"] is None
    assert out["missing_reason"] == "FORWARD_MISSING"
