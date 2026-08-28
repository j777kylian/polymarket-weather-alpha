"""Corrected CLOB overlay price selection for postmortem H2."""

from __future__ import annotations

from datetime import datetime, timedelta

from weather_alpha.research.prices import (
    PricePoint,
    is_valid_probability,
    select_price_at_or_before,
)


def select_current_and_forward_prices(
    points: tuple[PricePoint, ...] | list[PricePoint],
    *,
    decision_ts: datetime,
    horizon_hours: int,
) -> dict[str, object]:
    current = select_price_at_or_before(points, decision_ts)
    forward_cutoff = decision_ts + timedelta(hours=horizon_hours)
    forward, forward_index = _select_forward(points, forward_cutoff)
    return {
        "current_price": None if current is None else current.price,
        "current_observed_at": None if current is None else current.observed_at.isoformat(),
        "forward_price": None if forward is None else forward.price,
        "forward_observed_at": None if forward is None else forward.observed_at.isoformat(),
        "forward_point_index": forward_index,
        "horizon_hours": horizon_hours,
        "missing_reason": _missing_reason(current, forward),
    }


def _select_forward(
    points: tuple[PricePoint, ...] | list[PricePoint],
    cutoff_ts: datetime,
) -> tuple[PricePoint | None, int | None]:
    eligible: list[tuple[int, PricePoint]] = []
    for index, point in enumerate(points):
        if point.observed_at >= cutoff_ts and is_valid_probability(point.price):
            eligible.append((index, point))
    if not eligible:
        return None, None
    index, point = min(
        eligible,
        key=lambda item: (
            item[1].observed_at,
            float(item[1].price if item[1].price is not None else 0.0),
            item[0],
        ),
    )
    return point, index


def _missing_reason(current: PricePoint | None, forward: PricePoint | None) -> str | None:
    if current is None and forward is None:
        return "CURRENT_AND_FORWARD_MISSING"
    if current is None:
        return "CURRENT_MISSING"
    if forward is None:
        return "FORWARD_MISSING"
    return None
