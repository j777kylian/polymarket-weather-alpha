"""Phase45 canonical research rows for C bucket/ordinal probabilization.

Point forecast is PIT ECMWF grid local-day hourly max only. Never equated to
Wunderground station settlement maxima. No market-price fields on the row.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from weather_alpha.collectors.polymarket.collector import _markets_from_search
from weather_alpha.collectors.polymarket.parser import parse_gamma_market
from weather_alpha.config.stations import Station, load_stations
from weather_alpha.models.timeutil import ensure_utc
from weather_alpha.phase4.baseline import FrozenBaselineBinding, bind_frozen_baseline
from weather_alpha.phase4.corpus import load_frozen_research_corpus
from weather_alpha.phase4.method_contract import ChronologicalStageSplit
from weather_alpha.phase4.method_contract import chronological_stage_split as phase4_split
from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
from weather_alpha.phase35.full_collection.ledger import AppendOnlyLedger, ResultClassification
from weather_alpha.phase35.full_collection.orchestrator import _snapshots_from_parsed
from weather_alpha.phase35.full_collection.policy import GAMMA_ENDPOINT
from weather_alpha.phase35.full_collection.provenance import probe_raw
from weather_alpha.phase35.full_collection.schedule import catalog_stations
from weather_alpha.phase45.method_contract import FORECAST_PROBABILITY_LABEL
from weather_alpha.phase45.method_contract import chronological_stage_split as phase45_split
from weather_alpha.phase45.target_alignment import FORECAST_INPUT_ID, OUTCOME_ID
from weather_alpha.research.single_run import parse_single_run_forecast, predicted_daily_max
from weather_alpha.research.types import ResearchSnapshot

# Exact Phase4 helper identity (train/val/test dates).
assert phase45_split is phase4_split

TRAINING_SCOPE_ID = "TRAIN_PHASE4_EXPLORATORY_SPLIT"
PREHELDOUT_STAGES = frozenset({"train", "validation"})


class Phase45RowError(ValueError):
    """Raised when a Phase45 row would violate PIT/identity/target invariants."""


@dataclass(frozen=True, slots=True)
class Phase45ResearchRow:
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
    settlement_label: str
    settlement_target_definition: str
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
        if self.settlement_target_definition != OUTCOME_ID:
            raise Phase45RowError("settlement target must be Wunderground station bucket")
        if self.probability_label != FORECAST_PROBABILITY_LABEL:
            raise Phase45RowError("probability label must be model-derived forecast bucket")
        if self.stage not in {"train", "validation", "test"}:
            raise Phase45RowError(f"unknown stage {self.stage!r}")
        if self.settlement_label not in {"Yes", "No"}:
            raise Phase45RowError("settlement_label must be Yes/No")
        p = self.model_derived_forecast_bucket_probability
        if p is not None and (p < 0.0 or p > 1.0):
            raise Phase45RowError("probability must be within [0, 1]")

    def as_dict(self) -> dict[str, Any]:
        return {
            "bucket_kind": self.bucket_kind,
            "bucket_label": self.bucket_label,
            "calibration_scope_id": self.calibration_scope_id,
            "checkpoint_lead_hours": self.checkpoint_lead_hours,
            "city": self.city,
            "clob_content_sha256": self.clob_content_sha256,
            "clob_identity": self.clob_identity,
            "condition_id": self.condition_id,
            "decision_ts": self.decision_ts.isoformat(),
            "ecmwf_content_sha256": self.ecmwf_content_sha256,
            "ecmwf_identity": self.ecmwf_identity,
            "ecmwf_stable_raw_provenance_path": self.ecmwf_stable_raw_provenance_path,
            "event_date": self.event_date,
            "event_family_id": self.event_family_id,
            "family_token_ids": list(self.family_token_ids),
            "forecast_available_at": self.forecast_available_at.isoformat(),
            "forecast_input_id": self.forecast_input_id,
            "forecast_issued_at": self.forecast_issued_at.isoformat(),
            "forecast_model": self.forecast_model,
            "forecast_run_param": self.forecast_run_param,
            "forecast_source": self.forecast_source,
            "forecast_target_local_date": self.forecast_target_local_date,
            "gamma_stable_raw_provenance_path": self.gamma_stable_raw_provenance_path,
            "model_derived_forecast_bucket_probability": (
                self.model_derived_forecast_bucket_probability
            ),
            "month": self.month,
            "point_forecast_grid_local_day_hourly_max_c": (
                self.point_forecast_grid_local_day_hourly_max_c
            ),
            "probability_label": self.probability_label,
            "probability_missing_reason": self.probability_missing_reason,
            "settlement_label": self.settlement_label,
            "settlement_target_definition": self.settlement_target_definition,
            "stage": self.stage,
            "station": self.station,
            "t0_left_censored": self.t0_left_censored,
            "t0_uncensored": self.t0_uncensored,
            "temperature_native_max": self.temperature_native_max,
            "temperature_native_min": self.temperature_native_min,
            "temperature_unit": self.temperature_unit,
            "token_id": self.token_id,
            "track_a_forecast_calibration": self.track_a_forecast_calibration,
            "track_c_left_censored_cohort": self.track_c_left_censored_cohort,
            "training_scope_id": self.training_scope_id,
        }


@dataclass(frozen=True, slots=True)
class Phase45RowCorpus:
    binding: FrozenBaselineBinding
    rows: tuple[Phase45ResearchRow, ...]
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]]
    data_limitations: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "binding": self.binding.as_dict(),
            "data_limitations": list(self.data_limitations),
            "row_count": len(self.rows),
            "stage_counts": {
                stage: sum(1 for row in self.rows if row.stage == stage)
                for stage in ("train", "validation", "test")
            },
        }


@dataclass(frozen=True, slots=True)
class Phase45HeldoutCorpus:
    binding: FrozenBaselineBinding
    rows: tuple[Phase45ResearchRow, ...]
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]]
    data_limitations: tuple[str, ...]
    expected_test_cell_count: int
    heldout_event_date_count: int
    authorize_heldout_evaluation: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "authorize_heldout_evaluation": self.authorize_heldout_evaluation,
            "binding": self.binding.as_dict(),
            "data_limitations": list(self.data_limitations),
            "expected_test_cell_count": self.expected_test_cell_count,
            "heldout_event_date_count": self.heldout_event_date_count,
            "row_count": len(self.rows),
            "stage_counts": {"test": sum(1 for row in self.rows if row.stage == "test")},
        }


def assert_pit_forecast_allowed(
    *,
    decision_ts: datetime,
    forecast_available_at: datetime,
) -> None:
    decision = ensure_utc(decision_ts)
    available = ensure_utc(forecast_available_at)
    if available > decision:
        raise Phase45RowError(
            f"ECMWF available_at after decision_ts; PIT refused ({available} > {decision})"
        )


def _stage_for_date(event_date: str, split: ChronologicalStageSplit) -> str:
    if event_date in split.exploratory:
        return "train"
    if event_date in split.validation:
        return "validation"
    if event_date in split.test:
        return "test"
    raise Phase45RowError(f"event_date {event_date!r} not in chronological split")


def _chronological_split_from_namespace(
    correction_namespace: Path,
) -> ChronologicalStageSplit:
    """Derive Phase4 chronological split from expected-cell date metadata only."""

    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected_path = view / "expected_cells.json"
    if not expected_path.is_file():
        raise Phase45RowError(f"missing expected cells for split: {expected_path.as_posix()}")
    expected = _load_json_list(expected_path)
    dates = tuple(
        sorted(
            {
                str(cell.get("date") or "")
                for cell in expected
                if isinstance(cell, dict) and cell.get("date")
            }
        )
    )
    if not dates:
        raise Phase45RowError("expected cells missing event dates for chronological split")
    return phase45_split(dates)


def _train_validation_allowed_event_dates(
    correction_namespace: Path,
) -> tuple[frozenset[str], ChronologicalStageSplit]:
    """Derive TRAIN+VALIDATION dates from the fixed Phase4 chronological contract.

    Reads expected-cell date metadata only — no settlement-label access.
    """

    split = _chronological_split_from_namespace(correction_namespace)
    allowed = frozenset(split.exploratory) | frozenset(split.validation)
    if not allowed:
        raise Phase45RowError("TRAIN+VALIDATION allow-list empty from chronological split")
    return allowed, split


def _heldout_test_allowed_event_dates(
    correction_namespace: Path,
) -> tuple[frozenset[str], ChronologicalStageSplit, int]:
    """Derive held-out TEST dates + expected cell count (authorization-gated caller)."""

    split = _chronological_split_from_namespace(correction_namespace)
    allowed = frozenset(split.test)
    if not allowed:
        raise Phase45RowError("held-out TEST allow-list empty from chronological split")
    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = _load_json_list(view / "expected_cells.json")
    expected_count = sum(
        1 for cell in expected if isinstance(cell, dict) and str(cell.get("date") or "") in allowed
    )
    return allowed, split, expected_count


def _load_json_list(path: Path) -> list[Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise Phase45RowError(f"expected json list: {path.as_posix()}")
    return payload


def _resolve_parent(binding: FrozenBaselineBinding) -> Path:
    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = Path.cwd() / parent
    if not parent.is_dir():
        raise Phase45RowError(f"parent ECMWF namespace missing: {parent.as_posix()}")
    return parent


def load_frozen_token_geometry(
    *,
    parent_ecmwf_namespace: Path,
    correction_namespace: Path,
    allowed_event_dates: frozenset[str] | None = None,
) -> dict[str, ResearchSnapshot]:
    """Bind token_id -> source-derived Gamma ResearchSnapshot (bucket geometry).

    When ``allowed_event_dates`` is set, Gamma rows outside that set are skipped
    before raw payload deserialization (no test settlement labels on pre-heldout).
    """

    parent = parent_ecmwf_namespace
    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    families_path = view / "events" / "accepted.json"
    gamma_path = parent / "discovery" / "gamma_summaries.json"
    if not families_path.is_file():
        raise Phase45RowError("frozen accepted families missing for geometry binding")
    if not gamma_path.is_file():
        raise Phase45RowError("gamma discovery missing for geometry binding")

    families = [row for row in _load_json_list(families_path) if isinstance(row, dict)]
    if allowed_event_dates is not None:
        families = [
            family for family in families if str(family.get("date") or "") in allowed_event_dates
        ]
    family_by_token: dict[str, dict[str, Any]] = {}
    for family in families:
        for token in family.get("yes_token_ids") or []:
            family_by_token[str(token)] = family

    ledger = AppendOnlyLedger(parent / "ledger.jsonl")
    stations = catalog_stations()
    retrieved_at = datetime(1970, 1, 1, tzinfo=UTC)
    by_token: dict[str, ResearchSnapshot] = {}

    for row in _load_json_list(gamma_path):
        if not isinstance(row, dict):
            continue
        classification = str(row.get("classification") or "")
        if classification not in {
            ResultClassification.SUCCESS.value,
            ResultClassification.VALID_EMPTY.value,
            ResultClassification.SKIPPED_ALREADY_COMPLETE.value,
        }:
            continue
        if row.get("semantic_class") not in {"schema_valid_eligible", "valid_empty"}:
            continue
        day = str(row.get("date") or "")
        if allowed_event_dates is not None and day not in allowed_event_dates:
            continue
        identity = str(row.get("identity") or "")
        digest = str(row.get("content_sha256") or "")
        stable = row.get("stable_raw_provenance_path")
        if not identity or not digest or not isinstance(stable, str) or not stable:
            raise Phase45RowError(f"gamma row missing identity/hash/path: {identity}")
        ledger_rows = [
            item
            for item in ledger.records_for(identity)
            if item.content_sha256 and item.stable_raw_provenance_path
        ]
        if not ledger_rows:
            raise Phase45RowError(f"gamma ledger provenance missing for {identity}")
        latest = ledger_rows[-1]
        if latest.content_sha256 != digest or latest.stable_raw_provenance_path != stable:
            raise Phase45RowError(f"gamma discovery/ledger mismatch for {identity}")
        runtime = parent / Path(stable)
        probe = probe_raw(runtime, digest)
        if not probe.exists or not probe.hash_matches:
            raise Phase45RowError(f"gamma raw hash digest mismatch for {identity}")
        try:
            payload = json.loads(runtime.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise Phase45RowError(f"gamma raw unreadable for {identity}") from exc
        if not isinstance(payload, dict):
            raise Phase45RowError(f"gamma raw payload unreadable for {identity}")
        city = str(row["city"])
        for raw in _markets_from_search(payload):
            parsed = parse_gamma_market(
                raw,
                retrieved_url=GAMMA_ENDPOINT,
                retrieved_at=retrieved_at,
                raw_path=stable,
                content_sha256=digest,
            )
            built, _quarantined = _snapshots_from_parsed(
                parsed,
                city=city,
                day=day,
                stations=stations,
                stable_path=stable,
                digest=digest,
            )
            for snap in built:
                if snap.token_id not in family_by_token:
                    continue
                if snap.token_id not in by_token:
                    by_token[snap.token_id] = snap
    if not by_token:
        raise Phase45RowError("no token geometries bound from frozen Gamma raw")
    return by_token


def _load_ecmwf_parsed_runs(
    *,
    parent: Path,
    ecmwf_parsed: list[dict[str, Any]],
    stations_by_id: dict[str, Station],
) -> dict[str, tuple[Any, datetime, datetime, str, str, str]]:
    parsed_runs: dict[str, tuple[Any, datetime, datetime, str, str, str]] = {}
    for row in ecmwf_parsed:
        identity = str(row.get("identity") or "")
        if not identity or str(row.get("classification") or "") != "SUCCESS":
            continue
        digest = str(row.get("content_sha256") or "")
        stable = row.get("stable_raw_provenance_path")
        if not digest or not isinstance(stable, str) or not stable:
            continue
        station_id = identity.split(":")[1] if ":" in identity else ""
        station = stations_by_id.get(station_id)
        if station is None:
            continue
        runtime = parent / Path(stable)
        probe = probe_raw(runtime, digest)
        if not probe.exists or not probe.hash_matches:
            raise Phase45RowError(f"ECMWF raw digest mismatch for {identity}")
        payload = json.loads(runtime.read_text(encoding="utf-8"))
        issued = ensure_utc(datetime.fromisoformat(str(row["issued_at"])))
        available = ensure_utc(datetime.fromisoformat(str(row["available_at"])))
        parsed = parse_single_run_forecast(
            payload,
            station=station,
            issued_at=issued,
            request_url="offline://frozen-ecmwf",
        )
        parsed_runs[identity] = (
            parsed,
            available,
            issued,
            str(row.get("run_param") or ""),
            digest,
            stable,
        )
    return parsed_runs


def _point_forecast_for(
    *,
    identity: str,
    event_date: str,
    parsed_runs: dict[str, tuple[Any, datetime, datetime, str, str, str]],
    cache: dict[tuple[str, str], tuple[float, datetime, datetime, str, str, str]],
) -> tuple[float, datetime, datetime, str, str, str] | None:
    key = (identity, event_date)
    hit = cache.get(key)
    if hit is not None:
        return hit
    packed = parsed_runs.get(identity)
    if packed is None:
        return None
    parsed, available, issued, run_param, digest, stable = packed
    daily = predicted_daily_max(parsed, event_date=event_date)
    if daily is None:
        return None
    value = (
        float(daily.value_c),
        issued,
        available,
        run_param,
        digest,
        stable,
    )
    cache[key] = value
    return value


def _build_scoped_phase45_rows(
    *,
    correction_namespace: Path | None,
    allowed_event_dates: frozenset[str],
    split: ChronologicalStageSplit,
    allowed_stages: frozenset[str],
    data_limitations: tuple[str, ...],
    refuse_test_leak_label: str,
) -> Phase45RowCorpus:
    """Shared scoped Phase45 row builder. Caller owns date/stage authorization."""

    binding = bind_frozen_baseline(correction_namespace)
    phase4 = load_frozen_research_corpus(
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
    )
    if phase4.binding.correction_namespace.resolve() != binding.correction_namespace.resolve():
        raise Phase45RowError("Phase4 corpus binding mismatch against predeclared split root")
    for base in phase4.rows:
        if base.event_date not in allowed_event_dates:
            raise Phase45RowError(
                f"Phase4 corpus leaked disallowed event_date {base.event_date!r} into "
                f"{refuse_test_leak_label}"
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

    if frozenset(row.event_date for row in phase4.rows) - allowed_event_dates:
        raise Phase45RowError(f"Phase45 row dates escaped {refuse_test_leak_label} allow-list")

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

    rows: list[Phase45ResearchRow] = []
    for base in phase4.rows:
        if not base.track_a_forecast_calibration:
            continue
        if base.settlement_label not in {"Yes", "No"}:
            continue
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
        if stage not in allowed_stages:
            raise Phase45RowError(
                f"refusing stage {stage!r} outside allowed {sorted(allowed_stages)}"
            )
        tokens = family_token_ids.get(base.event_family_id) or (base.token_id,)
        rows.append(
            Phase45ResearchRow(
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
                settlement_label=base.settlement_label,
                settlement_target_definition=OUTCOME_ID,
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
        raise Phase45RowError(f"Phase45 row escaped {refuse_test_leak_label} allow-list")
    if any(row.stage not in allowed_stages for row in rows):
        raise Phase45RowError(f"Phase45 row stage escaped allowed stages {sorted(allowed_stages)}")

    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]] = {}
    for family_id, tokens in family_token_ids.items():
        snaps = tuple(token_geometry[token] for token in tokens if token in token_geometry)
        if snaps:
            family_snapshots[family_id] = snaps

    return Phase45RowCorpus(
        binding=binding,
        rows=tuple(rows),
        family_snapshots=family_snapshots,
        data_limitations=data_limitations,
    )


def build_phase45_rows_from_frozen_baseline(
    *,
    correction_namespace: Path | None = None,
) -> Phase45RowCorpus:
    """Build eligible Phase45 TRAIN+VALIDATION rows from the immutable freeze.

    Derives allowed event dates from Phase4 chronological split metadata before
    any settlement-label binding. Never deserializes held-out TEST settlement.
    """

    binding = bind_frozen_baseline(correction_namespace)
    allowed_event_dates, split = _train_validation_allowed_event_dates(binding.correction_namespace)
    corpus = _build_scoped_phase45_rows(
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
        split=split,
        allowed_stages=PREHELDOUT_STAGES,
        data_limitations=(
            "BUCKET_OUTCOME_CALIBRATION_ONLY",
            "NO_MARKET_PRICE_AS_MODEL_INPUT",
            "NO_INVENTED_SIGMA_UNCERTAINTY",
            "GRID_NOT_EQUATED_TO_STATION",
            "NO_HELD_OUT_EVALUATION_IN_PROBABILIZATION_PASS",
            "PREHELDOUT_TEST_SETTLEMENT_LABELS_ABSENT",
        ),
        refuse_test_leak_label="pre-heldout",
    )
    if any(row.stage == "test" for row in corpus.rows):
        raise Phase45RowError("TEST rows must be absent from pre-heldout Phase45 corpus")
    return corpus


def build_phase45_heldout_rows_from_frozen_baseline(
    *,
    correction_namespace: Path | None = None,
    authorize_heldout_evaluation: bool = False,
) -> Phase45HeldoutCorpus:
    """Build eligible Phase45 TEST rows after explicit held-out authorization.

    Scoped provenance: only TEST dates bind settlement/Gamma/ECMWF digests.
    Does not fit models or select pooling policy.
    """

    if not authorize_heldout_evaluation:
        raise Phase45RowError(
            "refusing held-out TEST settlement binding without authorize_heldout_evaluation=True"
        )
    binding = bind_frozen_baseline(correction_namespace)
    allowed_event_dates, split, expected_count = _heldout_test_allowed_event_dates(
        binding.correction_namespace
    )
    corpus = _build_scoped_phase45_rows(
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
        split=split,
        allowed_stages=frozenset({"test"}),
        data_limitations=(
            "BUCKET_OUTCOME_CALIBRATION_ONLY",
            "NO_MARKET_PRICE_AS_MODEL_INPUT",
            "NO_INVENTED_SIGMA_UNCERTAINTY",
            "GRID_NOT_EQUATED_TO_STATION",
            "HELDOUT_EVALUATION_AUTHORIZED",
            "NO_POSTTEST_RETUNING",
        ),
        refuse_test_leak_label="held-out",
    )
    if {row.stage for row in corpus.rows} - {"test"}:
        raise Phase45RowError("held-out corpus must contain only TEST stage rows")
    return Phase45HeldoutCorpus(
        binding=corpus.binding,
        rows=corpus.rows,
        family_snapshots=corpus.family_snapshots,
        data_limitations=corpus.data_limitations,
        expected_test_cell_count=expected_count,
        heldout_event_date_count=len(allowed_event_dates),
        authorize_heldout_evaluation=True,
    )
