"""H4 snapshot reader and canonical delta verification (stdlib + postmortem only)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from weather_alpha.postmortem.constants import (
    DEFAULT_PHASE45_REPORT_ROOT,
    H4_TARGET_DELTA_BRIER,
    H4_TARGET_DELTA_LOGLOSS,
)
from weather_alpha.postmortem.h4_float64_kernel import (
    float64_json_text,
    heldout_incremental_delta_brier_float64,
    heldout_incremental_delta_logloss_float64,
    to_float64_json_canonical,
)
from weather_alpha.postmortem.h4_numerical_contract import (
    assert_phase45_artifact_identity,
    load_pinned_phase45_final_float64_deltas,
)
from weather_alpha.postmortem.h4_snapshot import H4ScoreSnapshotRow, score_snapshot_row_from_dict

H4_SNAPSHOT_MATERIALIZER_NAME = "materialize_postmortem_source_snapshots"
H4_FLOAT64_REPRODUCTION_INVARIANT = "H4_SNAPSHOT_POINT_DELTA_FLOAT64_JSON_EXACT_EQUALITY"


@dataclass(frozen=True, slots=True)
class H4Float64ReproductionRefusal(ValueError):
    diagnostic: dict[str, Any]

    def __str__(self) -> str:
        return str(self.diagnostic.get("message", self.diagnostic))


# ponytail: backward-compatible alias for existing tests/callers
H4PointDeltaInvariantRefusal = H4Float64ReproductionRefusal


def _float64_reproduction_conflict_diagnostic(
    *,
    metric_key: str,
    canonical_float64: float,
    snapshot_point_float64: float,
) -> dict[str, Any]:
    return {
        "status": "NOT_ESTABLISHED",
        "invariant": H4_FLOAT64_REPRODUCTION_INVARIANT,
        "protocol_conflict": {
            "canonical_source": "PHASE45_FINAL_JSON_FLOAT64",
            "snapshot_source": "FLOAT64_ROW_RECOMPUTATION",
            "metric_key": metric_key,
            "canonical_float64_json": float64_json_text(canonical_float64),
            "snapshot_point_float64_json": float64_json_text(snapshot_point_float64),
            "exact_json_equality": float64_json_text(snapshot_point_float64)
            == float64_json_text(canonical_float64),
        },
        "message": (
            f"H4 refused: NOT_ESTABLISHED {metric_key!r} float64 reproduction conflict "
            f"(canonical={float64_json_text(canonical_float64)} "
            f"snapshot={float64_json_text(snapshot_point_float64)}; "
            "exact float64 JSON equality required)"
        ),
    }


def _canonical_metric_float64_map(payload: Mapping[str, Any]) -> dict[str, float]:
    deltas = ((payload.get("forecast_market_analysis") or {}).get("incremental") or {}).get(
        "deltas"
    )
    if not isinstance(deltas, dict):
        raise ValueError("pinned Phase45 final artifact missing incremental deltas")
    out: dict[str, float] = {}
    for key in (H4_TARGET_DELTA_BRIER, H4_TARGET_DELTA_LOGLOSS):
        if key not in deltas:
            raise ValueError(f"pinned Phase45 final artifact missing canonical metric {key!r}")
        out[key] = to_float64_json_canonical(deltas[key])
    return out


def load_pinned_phase45_final_canonical_deltas(
    *,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> dict[str, float]:
    return load_pinned_phase45_final_float64_deltas(phase45_report_root=phase45_report_root)


def assert_canonical_heldout_deltas_match_pinned_phase45_final(
    canonical_heldout_deltas: Mapping[str, Any],
    *,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> dict[str, float]:
    assert_phase45_artifact_identity(phase45_report_root=phase45_report_root)
    pinned = load_pinned_phase45_final_float64_deltas(phase45_report_root=phase45_report_root)
    for key, expected in pinned.items():
        if key not in canonical_heldout_deltas:
            raise ValueError(f"H4 refused: canonical heldout deltas missing {key!r}")
        observed = to_float64_json_canonical(canonical_heldout_deltas[key])
        if float64_json_text(observed) != float64_json_text(expected):
            raise ValueError(
                f"H4 refused: canonical metric {key!r} mismatch against pinned Phase45 final "
                f"(expected={float64_json_text(expected)} observed={float64_json_text(observed)})"
            )
    return pinned


def build_h4_decimal_comparison_report(
    rows: Sequence[H4ScoreSnapshotRow],
    canonical_heldout_deltas: Mapping[str, Any],
) -> dict[str, Any]:
    from weather_alpha.postmortem.h4_snapshot import (
        heldout_incremental_delta_brier,
        heldout_incremental_delta_logloss,
    )

    metrics = {
        H4_TARGET_DELTA_BRIER: heldout_incremental_delta_brier(rows),
        H4_TARGET_DELTA_LOGLOSS: heldout_incremental_delta_logloss(rows),
    }
    report: dict[str, Any] = {"metrics": {}}
    for key, decimal_point in metrics.items():
        if decimal_point is None or key not in canonical_heldout_deltas:
            continue
        canonical_float64 = to_float64_json_canonical(canonical_heldout_deltas[key])
        report["metrics"][key] = {
            "canonical_float64_json": float64_json_text(canonical_float64),
            "decimal_point": str(decimal_point),
            "decimal_minus_canonical_float64": str(decimal_point - Decimal(str(canonical_float64))),
        }
    return report


def load_h4_score_snapshot_payload(path: Path) -> dict[str, Any]:
    payload = json.loads(
        path.read_text(encoding="utf-8"),
        parse_float=Decimal,
    )
    if not isinstance(payload, dict):
        raise ValueError(f"H4 snapshot payload must be object: {path.as_posix()}")
    return payload


def load_h4_score_snapshot_rows(
    payload: Mapping[str, Any],
) -> tuple[H4ScoreSnapshotRow, ...]:
    rows_payload = payload.get("heldout_score_rows")
    if not isinstance(rows_payload, list) or not rows_payload:
        raise ValueError("H4 snapshot payload missing non-empty heldout_score_rows")
    return tuple(score_snapshot_row_from_dict(row) for row in rows_payload)


def load_h4_score_snapshot_bundle(
    path: Path,
    *,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> tuple[tuple[H4ScoreSnapshotRow, ...], dict[str, Any], int, str]:
    assert_phase45_artifact_identity(phase45_report_root=phase45_report_root)
    payload = load_h4_score_snapshot_payload(path)
    rows = load_h4_score_snapshot_rows(payload)
    canonical = payload.get("canonical_heldout_deltas")
    if not isinstance(canonical, dict):
        raise ValueError("H4 snapshot payload missing canonical_heldout_deltas")
    assert_canonical_heldout_deltas_match_pinned_phase45_final(
        canonical,
        phase45_report_root=phase45_report_root,
    )
    count = payload.get("comparable_labelled_priced_count")
    if count is None:
        raise ValueError("H4 snapshot payload missing comparable_labelled_priced_count")
    selected = str(payload.get("frozen_selected_candidate") or "")
    if not selected:
        raise ValueError("H4 snapshot payload missing frozen_selected_candidate")
    return rows, dict(canonical), int(count), selected


def verify_h4_float64_point_deltas_match_canonical(
    rows: Sequence[H4ScoreSnapshotRow],
    canonical_heldout_deltas: Mapping[str, Any],
) -> None:
    point_brier = heldout_incremental_delta_brier_float64(rows)
    point_logloss = heldout_incremental_delta_logloss_float64(rows)
    if point_brier is not None and canonical_heldout_deltas.get(H4_TARGET_DELTA_BRIER) is not None:
        canonical_brier = to_float64_json_canonical(canonical_heldout_deltas[H4_TARGET_DELTA_BRIER])
        if float64_json_text(point_brier) != float64_json_text(canonical_brier):
            raise H4Float64ReproductionRefusal(
                _float64_reproduction_conflict_diagnostic(
                    metric_key=H4_TARGET_DELTA_BRIER,
                    canonical_float64=canonical_brier,
                    snapshot_point_float64=point_brier,
                )
            )
    if (
        point_logloss is not None
        and canonical_heldout_deltas.get(H4_TARGET_DELTA_LOGLOSS) is not None
    ):
        canonical_logloss = to_float64_json_canonical(
            canonical_heldout_deltas[H4_TARGET_DELTA_LOGLOSS]
        )
        if float64_json_text(point_logloss) != float64_json_text(canonical_logloss):
            raise H4Float64ReproductionRefusal(
                _float64_reproduction_conflict_diagnostic(
                    metric_key=H4_TARGET_DELTA_LOGLOSS,
                    canonical_float64=canonical_logloss,
                    snapshot_point_float64=point_logloss,
                )
            )


def verify_h4_point_deltas_match_canonical(
    rows: Sequence[H4ScoreSnapshotRow],
    canonical_heldout_deltas: Mapping[str, Any],
) -> None:
    verify_h4_float64_point_deltas_match_canonical(rows, canonical_heldout_deltas)
