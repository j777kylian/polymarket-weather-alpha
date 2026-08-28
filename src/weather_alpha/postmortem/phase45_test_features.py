"""Postmortem-only outcome-free Phase45 TEST feature rows (no settlement label)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from weather_alpha.config.stations import load_stations
from weather_alpha.models.timeutil import ensure_utc
from weather_alpha.phase4.baseline import FrozenBaselineBinding, bind_frozen_baseline
from weather_alpha.phase4.method_contract import ChronologicalStageSplit
from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
from weather_alpha.phase45.method_contract import FORECAST_PROBABILITY_LABEL
from weather_alpha.phase45.rows import (
    TRAINING_SCOPE_ID,
    Phase45RowError,
    _heldout_test_allowed_event_dates,
    _load_ecmwf_parsed_runs,
    _load_json_list,
    _point_forecast_for,
    _resolve_parent,
    _stage_for_date,
    assert_pit_forecast_allowed,
    load_frozen_token_geometry,
)
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID
from weather_alpha.postmortem.phase4_corpus_adapter import (
    load_frozen_research_corpus_without_settlement_binding,
)
from weather_alpha.research.types import ResearchSnapshot


@dataclass(frozen=True, slots=True)
class Phase45TestFeatureRow:
    """Outcome-free TEST feature row: ECMWF/grid geometry only, no settlement label."""

    token_id: str
    event_family_id: str
    condition_id: str | None
    city: str
    station: str
    event_date: str
    checkpoint_lead_hours: int
    decision_ts: datetime
    bucket_label: str
    bucket_kind: str
    temperature_unit: str
    temperature_native_min: float | None
    temperature_native_max: float | None
    forecast_input_id: str
    forecast_issued_at: datetime
    forecast_available_at: datetime
    forecast_run_param: str
    forecast_target_local_date: str
    forecast_model: str
    forecast_source: str
    point_forecast_grid_local_day_hourly_max_c: float
    model_derived_forecast_bucket_probability: float | None
    probability_missing_reason: str | None
    probability_label: str
    calibration_scope_id: str | None
    training_scope_id: str
    stage: str
    month: int
    track_a_forecast_calibration: bool
    t0_left_censored: bool
    t0_uncensored: bool
    track_c_left_censored_cohort: bool
    clob_identity: str
    ecmwf_identity: str
    clob_content_sha256: str | None
    ecmwf_content_sha256: str
    ecmwf_stable_raw_provenance_path: str
    gamma_stable_raw_provenance_path: str | None
    family_token_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.stage != "test":
            raise Phase45RowError("Phase45TestFeatureRow is restricted to TEST stage")
        if self.decision_ts.tzinfo is None:
            raise Phase45RowError("decision_ts must be timezone-aware")
        if self.forecast_available_at.tzinfo is None:
            raise Phase45RowError("forecast_available_at must be timezone-aware")
        if self.forecast_issued_at.tzinfo is None:
            raise Phase45RowError("forecast_issued_at must be timezone-aware")
        if self.forecast_available_at > self.decision_ts:
            raise Phase45RowError("forecast available_at must be at or before decision_ts")
        if self.forecast_input_id != FORECAST_INPUT_ID:
            raise Phase45RowError("forecast_input_id must be PIT grid local-day hourly max")
        if self.probability_label != FORECAST_PROBABILITY_LABEL:
            raise Phase45RowError("probability label must be model-derived forecast bucket")
        p = self.model_derived_forecast_bucket_probability
        if p is not None and (p < 0.0 or p > 1.0):
            raise Phase45RowError("probability must be within [0, 1]")


@dataclass(frozen=True, slots=True)
class Phase45TestFeatureCorpus:
    binding: FrozenBaselineBinding
    rows: tuple[Phase45TestFeatureRow, ...]
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]]
    data_limitations: tuple[str, ...]
    expected_test_cell_count: int
    heldout_event_date_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "binding": self.binding.as_dict(),
            "data_limitations": list(self.data_limitations),
            "expected_test_cell_count": self.expected_test_cell_count,
            "heldout_event_date_count": self.heldout_event_date_count,
            "row_count": len(self.rows),
            "stage_counts": {"test": sum(1 for row in self.rows if row.stage == "test")},
        }


def _build_scoped_test_feature_rows(
    *,
    correction_namespace: Path | None,
    allowed_event_dates: frozenset[str],
    split: ChronologicalStageSplit,
    data_limitations: tuple[str, ...],
) -> Phase45TestFeatureCorpus:
    """Build outcome-free TEST feature rows without settlement-label binding."""

    binding = bind_frozen_baseline(correction_namespace)
    phase4 = load_frozen_research_corpus_without_settlement_binding(
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
    )
    if phase4.binding.correction_namespace.resolve() != binding.correction_namespace.resolve():
        raise Phase45RowError("Phase4 corpus binding mismatch against predeclared split root")
    for base in phase4.rows:
        if base.event_date not in allowed_event_dates:
            raise Phase45RowError(
                f"Phase4 corpus leaked disallowed event_date {base.event_date!r} into test-feature"
            )
    binding = phase4.binding
    parent = _resolve_parent(binding)
    token_geometry = load_frozen_token_geometry(
        parent_ecmwf_namespace=parent,
        correction_namespace=binding.correction_namespace,
        allowed_event_dates=allowed_event_dates,
    )
    for snap in token_geometry.values():
        if snap.event_date and snap.event_date not in allowed_event_dates:
            raise Phase45RowError(
                f"geometry binding leaked disallowed event_date {snap.event_date!r}"
            )

    ecmwf_needed = {str(base.ecmwf_identity) for base in phase4.rows if base.ecmwf_identity}
    ecmwf_parsed = [
        row
        for row in _load_json_list(parent / "parsed" / "ecmwf.json")
        if isinstance(row, dict) and str(row.get("identity") or "") in ecmwf_needed
    ]
    stations_by_id = {station.station_id: station for station in load_stations()}
    parsed_runs = _load_ecmwf_parsed_runs(
        parent=parent,
        ecmwf_parsed=ecmwf_parsed,
        stations_by_id=stations_by_id,
    )
    cache: dict[tuple[str, str], tuple[float, datetime, datetime, str, str, str]] = {}

    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    families = {
        str(row["event_family_id"]): row
        for row in _load_json_list(view / "events" / "accepted.json")
        if isinstance(row, dict)
        and row.get("event_family_id")
        and str(row.get("date") or "") in allowed_event_dates
    }
    family_token_ids = {
        family_id: tuple(str(token) for token in (family.get("yes_token_ids") or []))
        for family_id, family in families.items()
    }

    rows: list[Phase45TestFeatureRow] = []
    for base in phase4.rows:
        if base.forecast_available_at is None or not base.ecmwf_identity:
            continue
        assert_pit_forecast_allowed(
            decision_ts=base.decision_ts,
            forecast_available_at=base.forecast_available_at,
        )
        geom = token_geometry.get(base.token_id)
        if geom is None:
            continue
        if not geom.bucket_kind or not geom.temperature_unit or not geom.bucket_label:
            continue
        point = _point_forecast_for(
            identity=base.ecmwf_identity,
            event_date=base.event_date,
            parsed_runs=parsed_runs,
            cache=cache,
        )
        if point is None:
            continue
        max_c, issued, available, run_param, digest, stable = point
        assert_pit_forecast_allowed(decision_ts=base.decision_ts, forecast_available_at=available)
        stage = _stage_for_date(base.event_date, split)
        if stage != "test":
            raise Phase45RowError(f"refusing non-TEST stage {stage!r} in test-feature corpus")
        tokens = family_token_ids.get(base.event_family_id) or (base.token_id,)
        rows.append(
            Phase45TestFeatureRow(
                token_id=base.token_id,
                event_family_id=base.event_family_id,
                condition_id=geom.condition_id,
                city=base.city,
                station=base.station,
                event_date=base.event_date,
                checkpoint_lead_hours=base.checkpoint_lead_hours,
                decision_ts=ensure_utc(base.decision_ts),
                bucket_label=str(geom.bucket_label),
                bucket_kind=str(geom.bucket_kind),
                temperature_unit=str(geom.temperature_unit),
                temperature_native_min=geom.temperature_native_min,
                temperature_native_max=geom.temperature_native_max,
                forecast_input_id=FORECAST_INPUT_ID,
                forecast_issued_at=issued,
                forecast_available_at=available,
                forecast_run_param=run_param,
                forecast_target_local_date=base.event_date,
                forecast_model="ecmwf_ifs",
                forecast_source="open_meteo_single_runs",
                point_forecast_grid_local_day_hourly_max_c=max_c,
                model_derived_forecast_bucket_probability=None,
                probability_missing_reason=None,
                probability_label=FORECAST_PROBABILITY_LABEL,
                calibration_scope_id=None,
                training_scope_id=TRAINING_SCOPE_ID,
                stage=stage,
                month=int(base.event_date[5:7]),
                track_a_forecast_calibration=base.track_a_forecast_calibration,
                t0_left_censored=base.t0_left_censored,
                t0_uncensored=base.t0_uncensored,
                track_c_left_censored_cohort=base.track_c_left_censored_cohort,
                clob_identity=base.clob_identity,
                ecmwf_identity=base.ecmwf_identity,
                clob_content_sha256=base.clob_content_sha256,
                ecmwf_content_sha256=digest,
                ecmwf_stable_raw_provenance_path=stable,
                gamma_stable_raw_provenance_path=(geom.raw_paths[0] if geom.raw_paths else None),
                family_token_ids=tokens,
            )
        )

    if any(row.event_date not in allowed_event_dates for row in rows):
        raise Phase45RowError("Phase45 test-feature row escaped allow-list")

    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]] = {}
    for family_id, tokens in family_token_ids.items():
        snaps = tuple(token_geometry[token] for token in tokens if token in token_geometry)
        if snaps:
            family_snapshots[family_id] = snaps

    return Phase45TestFeatureCorpus(
        binding=binding,
        rows=tuple(rows),
        family_snapshots=family_snapshots,
        data_limitations=data_limitations,
        expected_test_cell_count=sum(
            1
            for cell in _load_json_list(view / "expected_cells.json")
            if isinstance(cell, dict) and str(cell.get("date") or "") in allowed_event_dates
        ),
        heldout_event_date_count=len(allowed_event_dates),
    )


def build_phase45_test_feature_rows_from_frozen_baseline(
    *,
    correction_namespace: Path | None = None,
) -> Phase45TestFeatureCorpus:
    """Build outcome-free TEST ECMWF feature rows before settlement-label binding."""

    binding = bind_frozen_baseline(correction_namespace)
    allowed_event_dates, split, _expected_count = _heldout_test_allowed_event_dates(
        binding.correction_namespace
    )
    corpus = _build_scoped_test_feature_rows(
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
        split=split,
        data_limitations=(
            "BUCKET_OUTCOME_CALIBRATION_ONLY",
            "NO_MARKET_PRICE_AS_MODEL_INPUT",
            "NO_INVENTED_SIGMA_UNCERTAINTY",
            "GRID_NOT_EQUATED_TO_STATION",
            "TEST_FEATURE_ROWS_NO_SETTLEMENT_LABEL_BINDING",
            "PRE_HELDOUT_LABEL_BINDING_FOR_H2_PROJECTION",
        ),
    )
    if {row.stage for row in corpus.rows} - {"test"}:
        raise Phase45RowError("test-feature corpus must contain only TEST stage rows")
    return corpus


__all__ = [
    "Phase45TestFeatureCorpus",
    "Phase45TestFeatureRow",
    "build_phase45_test_feature_rows_from_frozen_baseline",
]
