"""Load corrected CLOB price points from frozen baseline (read-only)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
from weather_alpha.research.prices import PricePoint, is_valid_probability


def _parse_utc(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    observed = datetime.fromisoformat(str(value))
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=UTC)
    return observed.astimezone(UTC)


def parse_clob_price_points(row: dict[str, Any]) -> tuple[PricePoint, ...]:
    points: list[PricePoint] = []
    for item in row.get("points") or []:
        if not isinstance(item, dict) or item.get("observed_at") is None:
            continue
        observed = _parse_utc(str(item["observed_at"]))
        if observed is None:
            continue
        price_raw = item.get("price")
        price = None if price_raw is None else float(price_raw)
        if price is not None and not is_valid_probability(price):
            continue
        points.append(PricePoint(observed_at=observed, price=price))
    return tuple(points)


def load_corrected_clob_points_by_identity(
    correction_namespace: Path,
) -> dict[str, tuple[PricePoint, ...]]:
    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    parsed_path = view / "parsed" / "clob.json"
    rows = json.loads(parsed_path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError(f"expected clob parsed list: {parsed_path.as_posix()}")
    out: dict[str, tuple[PricePoint, ...]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        identity = str(row.get("identity") or "")
        if not identity:
            continue
        if str(row.get("price_semantics") or "") != "DESCRIPTIVE_ONLY":
            raise ValueError(f"non-descriptive clob semantics for {identity}")
        out[identity] = parse_clob_price_points(row)
    return out
