"""Phase45 Stage0 target-alignment: grid input vs station bucket outcome.

Explicit model bridge only. Never equate ECMWF grid daily max with
Wunderground station daily highest temperature.

Frozen-target binding reuses Phase4's hash-bound Gamma settlement path and
validates bucket geometry via parse_gamma_market + match_settlement_bucket.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from weather_alpha.collectors.polymarket.collector import _markets_from_search
from weather_alpha.collectors.polymarket.parser import TARGET_CITIES, parse_gamma_market
from weather_alpha.phase4.corpus import (
    CorpusIntegrityError,
    _bind_token_settlement_labels,
)
from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
from weather_alpha.phase35.full_collection.ledger import AppendOnlyLedger, ResultClassification
from weather_alpha.phase35.full_collection.orchestrator import _snapshots_from_parsed
from weather_alpha.phase35.full_collection.policy import GAMMA_ENDPOINT
from weather_alpha.phase35.full_collection.provenance import probe_raw
from weather_alpha.phase35.full_collection.schedule import catalog_stations
from weather_alpha.research.model import match_settlement_bucket, round_to_settlement_degree
from weather_alpha.research.types import ResearchSnapshot

FORECAST_INPUT_ID = "PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX"
OUTCOME_ID = "WUNDERGROUND_STATION_LOCAL_DAY_HIGHEST_TEMP_BUCKET"
MODEL_BRIDGE_KIND = "EXPLICIT_MODEL_BRIDGE"

_PARSER_OUTCOME_IDENTITY = OUTCOME_ID
_NON_EQUIVALENCE = (
    "PIT ECMWF IFS gridpoint local-day hourly temperature maximum is not "
    "equivalent to Wunderground named-airport-station local-day highest "
    "temperature; any mapping requires an explicit trained model bridge."
)


class TargetAlignmentError(ValueError):
    """Raised when target identity would silently equate grid and station maxima."""


@dataclass(frozen=True, slots=True)
class TargetAlignment:
    input_id: str
    outcome_id: str
    bridge_kind: str
    equivalence_asserted: bool
    non_equivalence_statement: str
    market_target_description: str
    rounding_semantics: str
    boundary_semantics: str
    parser_cities: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "boundary_semantics": self.boundary_semantics,
            "bridge_kind": self.bridge_kind,
            "equivalence_asserted": self.equivalence_asserted,
            "input_id": self.input_id,
            "market_target_description": self.market_target_description,
            "non_equivalence_statement": self.non_equivalence_statement,
            "outcome_id": self.outcome_id,
            "parser_cities": list(self.parser_cities),
            "rounding_semantics": self.rounding_semantics,
        }


@dataclass(frozen=True, slots=True)
class FrozenTargetBinding:
    """Evidence-backed settlement/target binding from frozen Gamma raw."""

    settlement_label_source: str
    settlement_tokens_bound: int
    gamma_raw_identities_bound: int
    station_identities_bound: tuple[str, ...]
    native_unit_bucket_geometries_observed: tuple[str, ...]
    market_target_description: str
    exact_continuous_wunderground_station_realization_present: bool
    settlement_labels: dict[str, str]
    alignment: TargetAlignment

    def as_dict(self) -> dict[str, Any]:
        return {
            "exact_continuous_wunderground_station_realization_present": (
                self.exact_continuous_wunderground_station_realization_present
            ),
            "gamma_raw_identities_bound": self.gamma_raw_identities_bound,
            "market_target_description": self.market_target_description,
            "native_unit_bucket_geometries_observed": list(
                self.native_unit_bucket_geometries_observed
            ),
            "settlement_label_source": self.settlement_label_source,
            "settlement_tokens_bound": self.settlement_tokens_bound,
            "station_identities_bound": list(self.station_identities_bound),
            "target_alignment": self.alignment.as_dict(),
        }


def build_target_alignment(*, market_target_description: str | None = None) -> TargetAlignment:
    # Touch existing rounding helper so Stage0 binds to Polymarket/model semantics.
    _ = round_to_settlement_degree(0.5)
    description = market_target_description or (
        "Settlement targets must be bound from frozen Gamma raw before use; "
        "Wunderground station highest-temp bucket geometry is source-derived."
    )
    return TargetAlignment(
        input_id=FORECAST_INPUT_ID,
        outcome_id=OUTCOME_ID,
        bridge_kind=MODEL_BRIDGE_KIND,
        equivalence_asserted=False,
        non_equivalence_statement=_NON_EQUIVALENCE,
        market_target_description=description,
        rounding_semantics=(
            "native whole-degree rounding via weather_alpha.research.model."
            "round_to_settlement_degree (halves away from zero)"
        ),
        boundary_semantics=(
            "bucket boundaries and units from parse_gamma_market + "
            "match_settlement_bucket on frozen Gamma targets; fail closed "
            "on unresolved identity; open tails via below/above kinds"
        ),
        parser_cities=tuple(sorted(TARGET_CITIES)),
    )


def validate_outcome_parser_identity(
    alignment: TargetAlignment,
    *,
    claimed_outcome_id: str | None = None,
    allow_equivalence: bool = False,
) -> None:
    """Fail closed when claimed identity diverges from the Polymarket/model target."""

    if alignment.outcome_id != _PARSER_OUTCOME_IDENTITY:
        raise TargetAlignmentError(
            f"outcome identity refused: expected {_PARSER_OUTCOME_IDENTITY!r}, "
            f"got {alignment.outcome_id!r}"
        )
    if alignment.input_id != FORECAST_INPUT_ID:
        raise TargetAlignmentError(
            f"input identity refused: expected {FORECAST_INPUT_ID!r}, got {alignment.input_id!r}"
        )
    if alignment.equivalence_asserted or allow_equivalence:
        raise TargetAlignmentError(
            "refusing grid/station equivalence; only an explicit model bridge is allowed"
        )
    if alignment.bridge_kind != MODEL_BRIDGE_KIND:
        raise TargetAlignmentError(
            f"bridge kind refused: expected {MODEL_BRIDGE_KIND!r}, got {alignment.bridge_kind!r}"
        )
    claimed = claimed_outcome_id if claimed_outcome_id is not None else alignment.outcome_id
    if claimed != _PARSER_OUTCOME_IDENTITY:
        raise TargetAlignmentError(
            f"claimed outcome identity fails parser target identity: {claimed!r}"
        )
    if set(alignment.parser_cities) != set(TARGET_CITIES):
        raise TargetAlignmentError("parser city set diverges from TARGET_CITIES")


def _load_json_list(path: Path) -> list[Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TargetAlignmentError(f"unreadable json: {path.as_posix()}") from exc
    if not isinstance(payload, list):
        raise TargetAlignmentError(f"expected json list: {path.as_posix()}")
    return payload


def _geometry_key(snapshot: ResearchSnapshot) -> str | None:
    unit = snapshot.temperature_unit
    kind = snapshot.bucket_kind
    if not unit or not kind:
        return None
    lo = snapshot.temperature_native_min
    hi = snapshot.temperature_native_max
    return f"{unit}:{kind}:{lo}:{hi}"


def _assert_match_settlement_bucket_geometry(family_snaps: list[ResearchSnapshot]) -> None:
    """Validate open-tail / exact / range semantics via shared matcher on source snaps."""

    if len(family_snaps) < 1:
        raise TargetAlignmentError("refusing empty family snapshots for bucket geometry")
    unit = next((s.temperature_unit for s in family_snaps if s.temperature_unit), None)
    if unit is None:
        raise TargetAlignmentError("native temperature unit missing on source-derived targets")

    # Probe each bucket with a representative native value (Celsius input to matcher).
    for snap in family_snaps:
        kind = snap.bucket_kind
        lo = snap.temperature_native_min
        hi = snap.temperature_native_max
        if kind == "exact" and lo is not None:
            native = float(round_to_settlement_degree(lo))
        elif kind == "range" and lo is not None and hi is not None:
            native = float(round_to_settlement_degree((lo + hi) / 2.0))
        elif kind == "below" and hi is not None:
            native = float(round_to_settlement_degree(hi))
        elif kind == "above" and lo is not None:
            native = float(round_to_settlement_degree(lo))
        else:
            raise TargetAlignmentError(
                f"unresolved bucket geometry for {snap.bucket_label!r} kind={kind!r}"
            )
        if unit == "F":
            # match_settlement_bucket expects Celsius and converts when family unit is F.
            from weather_alpha.models.units import fahrenheit_to_celsius

            value_c = fahrenheit_to_celsius(native)
        else:
            value_c = native
        matched = match_settlement_bucket(tuple(family_snaps), value_c)
        if matched is None:
            raise TargetAlignmentError(
                f"match_settlement_bucket failed for source geometry {snap.bucket_label!r}"
            )


def bind_frozen_target_evidence(
    *,
    parent_ecmwf_namespace: Path,
    correction_namespace: Path,
    allowed_event_dates: frozenset[str] | None = None,
) -> FrozenTargetBinding:
    """Bind outcome identity to hash-bound frozen Gamma settlement targets.

    Reuses Phase4 ``_bind_token_settlement_labels`` for identity/hash/ownership.
    Validates bucket geometry with ``parse_gamma_market`` + ``match_settlement_bucket``.

    When ``allowed_event_dates`` is set, families and Gamma rows outside that set
    are skipped before raw settlement payload deserialization. Default None
    preserves full binding for callers that intentionally request it.
    """

    parent = parent_ecmwf_namespace
    correction = correction_namespace
    if not parent.is_dir():
        raise TargetAlignmentError(f"parent ECMWF namespace missing: {parent.as_posix()}")
    if not correction.is_dir():
        raise TargetAlignmentError(f"correction namespace missing: {correction.as_posix()}")

    view = correction / CORRECTED_AUDIT_VIEW_NAME
    families_path = view / "events" / "accepted.json"
    clob_parsed_path = view / "parsed" / "clob.json"
    if not families_path.is_file():
        raise TargetAlignmentError("frozen accepted families missing for settlement binding")
    if not clob_parsed_path.is_file():
        raise TargetAlignmentError("frozen clob parsed missing for settlement token ownership")
    families_raw = _load_json_list(families_path)
    families = [row for row in families_raw if isinstance(row, dict)]
    if allowed_event_dates is not None:
        families = [
            family for family in families if str(family.get("date") or "") in allowed_event_dates
        ]
    if not families:
        raise TargetAlignmentError("no accepted family objects for settlement binding")

    # Exact Phase4 corpus convention: require settlement only for CLOB-owned tokens.
    clob_parsed = _load_json_list(clob_parsed_path)
    clob_tokens = {
        str((row.get("params") or {}).get("market") or "")
        for row in clob_parsed
        if isinstance(row, dict) and (row.get("params") or {}).get("market")
    }
    family_tokens = {
        str(token) for family in families for token in (family.get("yes_token_ids") or [])
    }
    required_tokens = (
        clob_tokens & family_tokens if allowed_event_dates is not None else clob_tokens
    )
    if not required_tokens:
        raise TargetAlignmentError("no settlement tokens in frozen accepted families")

    gamma_path = parent / "discovery" / "gamma_summaries.json"
    if not gamma_path.is_file():
        raise TargetAlignmentError(
            f"gamma settlement provenance refused: missing discovery {gamma_path.as_posix()}"
        )

    try:
        labels = _bind_token_settlement_labels(
            parent=parent,
            families=families,
            required_token_ids=required_tokens,
            allowed_event_dates=allowed_event_dates,
        )
    except (CorpusIntegrityError, ValueError, OSError) as exc:
        raise TargetAlignmentError(f"gamma settlement provenance refused: {exc}") from exc

    gamma_rows = _load_json_list(gamma_path)
    ledger = AppendOnlyLedger(parent / "ledger.jsonl")
    stations = catalog_stations()
    retrieved_at = datetime(1970, 1, 1, tzinfo=UTC)

    station_ids: set[str] = set()
    geometries: set[str] = set()
    gamma_identities: set[str] = set()
    description_snippets: list[str] = []
    continuous_values: list[str] = []
    family_by_token: dict[str, dict[str, Any]] = {}
    for family in families:
        for token in family.get("yes_token_ids") or []:
            family_by_token[str(token)] = family

    # Group source-derived YES snapshots by event family for matcher validation.
    snaps_by_family: dict[str, list[ResearchSnapshot]] = {}

    for row in gamma_rows:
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
            # Skip before hash probe / raw load so disallowed settlement is never read.
            continue
        identity = str(row.get("identity") or "")
        digest = str(row.get("content_sha256") or "")
        stable = row.get("stable_raw_provenance_path")
        if not identity or not digest or not isinstance(stable, str) or not stable:
            raise TargetAlignmentError(f"gamma row missing identity/hash/path: {identity}")
        ledger_rows = [
            item
            for item in ledger.records_for(identity)
            if item.content_sha256 and item.stable_raw_provenance_path
        ]
        if not ledger_rows:
            raise TargetAlignmentError(f"gamma ledger provenance missing for {identity}")
        latest = ledger_rows[-1]
        if latest.content_sha256 != digest or latest.stable_raw_provenance_path != stable:
            raise TargetAlignmentError(f"gamma discovery/ledger mismatch for {identity}")
        runtime = parent / Path(stable)
        probe = probe_raw(runtime, digest)
        if not probe.exists or not probe.hash_matches:
            raise TargetAlignmentError(f"gamma raw hash digest mismatch for {identity}")
        try:
            payload = json.loads(runtime.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TargetAlignmentError(f"gamma raw unreadable for {identity}") from exc
        if not isinstance(payload, dict):
            raise TargetAlignmentError(f"gamma raw payload unreadable for {identity}")

        city = str(row["city"])
        gamma_identities.add(identity)
        for raw in _markets_from_search(payload):
            parsed = parse_gamma_market(
                raw,
                retrieved_url=GAMMA_ENDPOINT,
                retrieved_at=retrieved_at,
                raw_path=stable,
                content_sha256=digest,
            )
            desc = parsed.market.description or ""
            if desc and "wunderground" in desc.lower():
                description_snippets.append(desc.strip().replace("\n", " "))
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
                if snap.station_icao:
                    station_ids.add(str(snap.station_icao))
                geo = _geometry_key(snap)
                if geo:
                    geometries.add(geo)
                if snap.settlement_label is not None and snap.settlement_label not in {"Yes", "No"}:
                    continuous_values.append(str(snap.settlement_label))
                family_id = str(family_by_token[snap.token_id].get("event_family_id") or "")
                snaps_by_family.setdefault(family_id, []).append(snap)

    if not gamma_identities:
        raise TargetAlignmentError("no gamma raw identities bound from frozen discovery")
    if not station_ids:
        raise TargetAlignmentError("station identity missing on frozen Gamma targets")
    if not geometries:
        raise TargetAlignmentError("native unit bucket geometry missing on frozen targets")
    if continuous_values:
        raise TargetAlignmentError(
            "continuous Wunderground realization labels present; refusing bucket-only claim"
        )
    if not description_snippets:
        raise TargetAlignmentError(
            "Wunderground outcome assertion refused: source descriptions lack Wunderground"
        )

    # Validate geometry on a deterministic sample of families (all if small).
    for family_id in sorted(snaps_by_family)[:32]:
        family_snaps = snaps_by_family[family_id]
        # Deduplicate by token while preserving source order.
        by_token: dict[str, ResearchSnapshot] = {}
        for snap in family_snaps:
            by_token.setdefault(snap.token_id, snap)
        _assert_match_settlement_bucket_geometry(list(by_token.values()))

    # Source-derived description: first unique Wunderground resolution sentence.
    primary = description_snippets[0]
    if len(primary) > 360:
        primary = primary[:357] + "..."
    market_target_description = (
        f"Source-bound Gamma settlement target: {primary} "
        f"(stations={','.join(sorted(station_ids))}; "
        f"units/geometries observed={len(geometries)})"
    )

    alignment = build_target_alignment(market_target_description=market_target_description)
    validate_outcome_parser_identity(alignment)
    if alignment.input_id == alignment.outcome_id:
        raise TargetAlignmentError("refusing grid/station identity equality")

    return FrozenTargetBinding(
        settlement_label_source="GAMMA_SETTLEMENT_RAW_HASH_BOUND",
        settlement_tokens_bound=len(labels),
        gamma_raw_identities_bound=len(gamma_identities),
        station_identities_bound=tuple(sorted(station_ids)),
        native_unit_bucket_geometries_observed=tuple(sorted(geometries)),
        market_target_description=market_target_description,
        exact_continuous_wunderground_station_realization_present=False,
        settlement_labels=dict(labels),
        alignment=alignment,
    )
