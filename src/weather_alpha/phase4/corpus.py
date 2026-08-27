"""Phase 4.1 frozen research corpus loader.

Builds descriptive research rows from the immutable Phase35B V2 freeze binding.
Does not invent forecast bucket probabilities from ECMWF temperatures.
Never mutates historical evidence. No fills, PnL, or execution semantics.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from weather_alpha.collectors.polymarket.collector import _markets_from_search
from weather_alpha.collectors.polymarket.parser import parse_gamma_market
from weather_alpha.phase4.baseline import FrozenBaselineBinding, bind_frozen_baseline
from weather_alpha.phase35.checkpoints import decision_timestamp
from weather_alpha.phase35.full_collection.correction_recovery import (
    CorrectionOverlayService,
    _assert_merged_clob_identity_coherence,
    _assert_namespace_raw_digests,
    _assert_observation_source_files,
    _bind_parent_ecmwf_namespace,
    _resolve_and_validate_merged_clob_provenance,
)
from weather_alpha.phase35.full_collection.freeze import (
    CORRECTED_AUDIT_VIEW_NAME,
    _canonical_sha256,
    _corrected_overlay_canonical_hash,
    _corrected_overlay_view_index_sha256,
    _file_sha256_path,
    _raw_overlay_index_hash,
)
from weather_alpha.phase35.full_collection.ledger import AppendOnlyLedger, ResultClassification
from weather_alpha.phase35.full_collection.orchestrator import (
    _load_stable_raw,
    _snapshots_from_parsed,
)
from weather_alpha.phase35.full_collection.policy import (
    GAMMA_ENDPOINT,
    RECOVERY_RAW_STORAGE_NAMESPACE,
)
from weather_alpha.phase35.full_collection.provenance import probe_raw
from weather_alpha.phase35.full_collection.schedule import catalog_stations
from weather_alpha.phase35.full_collection.v2_protocol import (
    FIXED_CHECKPOINT_HOURS,
    PitClassification,
    classify_market_pit,
    derive_t0_axis,
    derive_track_eligibility,
    market_relative_targets,
)
from weather_alpha.research.prices import PricePoint, select_price_at_or_before

FORECAST_PROBABILITY_UNAVAILABLE_REASON = (
    "FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY"
)
SETTLEMENT_LABEL_UNAVAILABLE_REASON = (
    "SETTLEMENT_LABEL_UNAVAILABLE_IN_FROZEN_ACCEPTED_FAMILY_RECORD"
)


class CorpusIntegrityError(ValueError):
    """Raised when a Phase 4 research row would violate PIT or identity invariants."""


def assert_token_owned_by_family(family: dict[str, Any], token_id: str) -> None:
    owned = {str(item) for item in (family.get("yes_token_ids") or [])}
    if str(token_id) not in owned:
        raise CorpusIntegrityError(
            f"token {token_id!r} is not owned by event family {family.get('event_family_id')!r}"
        )


def _assert_settlement_identity_aligned(
    *,
    family: dict[str, Any],
    token_id: str,
    condition_id: str,
) -> None:
    assert_token_owned_by_family(family, token_id)
    members = {str(item) for item in (family.get("member_condition_ids") or [])}
    if str(condition_id) not in members:
        raise CorpusIntegrityError(
            f"settlement condition {condition_id!r} is not owned by event family "
            f"{family.get('event_family_id')!r}"
        )


def _merge_token_settlement_label(
    labels: dict[str, str],
    *,
    token_id: str,
    label: str,
) -> None:
    prior = labels.get(token_id)
    if prior is None:
        labels[token_id] = label
        return
    if prior != label:
        raise CorpusIntegrityError(
            f"conflicting settlement labels for token {token_id!r}: {prior!r} vs {label!r}"
        )


def _require_settlement_label(
    *,
    token_id: str,
    event_family_id: str,
    labels: dict[str, str],
    family_has_settlement: bool,
) -> str:
    label = labels.get(token_id)
    if label is None:
        raise CorpusIntegrityError(
            f"missing settlement label for token {token_id!r} in event family {event_family_id!r}"
        )
    if not family_has_settlement:
        raise CorpusIntegrityError(
            f"settlement label present but family {event_family_id!r} has_settlement=false"
        )
    return label


def _recompute_corrected_overlay_view_index(view: Path) -> str:
    return _corrected_overlay_view_index_sha256(view)


def _recompute_materialized_view_index(
    *,
    correction_namespace: Path,
    first_recovery_namespace: Path,
    expected_provenance_digest: str,
) -> str:
    """Rematerialize offline and return the freeze-contract materialized view index."""

    with tempfile.TemporaryDirectory(prefix="phase4-materialize-") as tmp:
        destination = Path(tmp) / CORRECTED_AUDIT_VIEW_NAME
        CorrectionOverlayService(
            first_recovery_namespace=first_recovery_namespace,
            correction_namespace=correction_namespace,
        ).materialize_corrected_audit_view(destination=destination)
        wrong_path = destination / "correction_overlay" / "wrong_evidence_preserved.json"
        wrong_payload = _load_json_object(wrong_path)
        overlay_identities = {
            str(item) for item in (wrong_payload.get("overlay_identities") or []) if item
        }
        clob_parsed = _load_json_list(destination / "parsed" / "clob.json")
        clob_map = _load_json_object(destination / "plans" / "clob_cell_map.json")
        bindings = _resolve_and_validate_merged_clob_provenance(
            clob_parsed=clob_parsed,
            clob_map=clob_map,
            overlay_identities=overlay_identities,
            first_recovery_namespace=first_recovery_namespace,
            correction_namespace=correction_namespace,
        )
        provenance_digest = _canonical_sha256(
            [
                {
                    "identity": identity,
                    "source_kind": bindings[identity].source_kind.value,
                }
                for identity in sorted(bindings)
            ]
        )
        if provenance_digest != expected_provenance_digest:
            raise CorpusIntegrityError(
                "MATERIALIZED_CLOB_PROVENANCE_DIGEST mismatch against freeze artifact"
            )
        return _corrected_overlay_view_index_sha256(destination)


def _build_one_to_one_cell_identity_map(
    clob_map: dict[str, Any],
) -> tuple[dict[tuple[str, int], str], dict[str, set[str]]]:
    cell_to_identity: dict[tuple[str, int], str] = {}
    identity_to_families: dict[str, set[str]] = {}
    for identity, cells in clob_map.items():
        if not isinstance(cells, list):
            raise CorpusIntegrityError(f"clob cell map identity {identity!r} is not a list")
        for cell in cells:
            if not isinstance(cell, dict):
                raise CorpusIntegrityError("clob cell map contains non-object cell")
            family_id = str(cell.get("event_family_id") or "")
            checkpoint = int(cell.get("checkpoint") or 0)
            if not family_id or not checkpoint:
                raise CorpusIntegrityError("clob cell map entry missing family/checkpoint")
            key = (family_id, checkpoint)
            prior = cell_to_identity.get(key)
            if prior is not None and prior != str(identity):
                raise CorpusIntegrityError(
                    f"non-one-to-one clob cell map for {family_id!r} checkpoint {checkpoint}: "
                    f"{prior!r} vs {identity!r}"
                )
            cell_to_identity[key] = str(identity)
            identity_to_families.setdefault(str(identity), set()).add(family_id)
    return cell_to_identity, identity_to_families


@dataclass(frozen=True, slots=True)
class Phase4ResearchRow:
    token_id: str
    event_family_id: str
    city: str
    station: str
    event_date: str
    checkpoint_lead_hours: int
    decision_ts: datetime
    settlement_present: bool
    settlement_label: str | None
    forecast_available_at: datetime | None
    forecast_probability: float | None
    forecast_probability_missing_reason: str | None
    market_price: float | None
    market_price_observed_at: datetime | None
    market_probability: float | None
    market_probability_missing_reason: str | None
    price_semantics: str
    track_a_forecast_calibration: bool
    track_b_fixed_time_market_alpha: bool
    track_c_early_market_alpha_primary: bool
    track_c_left_censored_cohort: bool
    t0_left_censored: bool
    t0_uncensored: bool
    clob_identity: str
    ecmwf_identity: str | None
    clob_content_sha256: str | None
    ecmwf_content_sha256: str | None
    pit_classification: str
    settlement_label_missing_reason: str | None = SETTLEMENT_LABEL_UNAVAILABLE_REASON

    def __post_init__(self) -> None:
        if self.decision_ts.tzinfo is None:
            raise CorpusIntegrityError("decision_ts must be timezone-aware")
        if self.forecast_available_at is not None:
            if self.forecast_available_at.tzinfo is None:
                raise CorpusIntegrityError("forecast available_at must be timezone-aware")
            if self.forecast_available_at > self.decision_ts:
                raise CorpusIntegrityError("forecast available_at must be at or before decision_ts")
        if self.market_price is not None:
            if self.market_price_observed_at is None:
                raise CorpusIntegrityError("market_price requires observed_at")
            if self.market_price_observed_at.tzinfo is None:
                raise CorpusIntegrityError("price observed_at must be timezone-aware")
            if self.market_price_observed_at > self.decision_ts:
                raise CorpusIntegrityError("price observed_at must be at or before decision_ts")
            if self.market_probability != self.market_price:
                raise CorpusIntegrityError(
                    "market_probability must equal descriptive market_price when present"
                )
            if self.market_probability_missing_reason is not None:
                raise CorpusIntegrityError(
                    "market_probability_missing_reason must be None when price present"
                )
        else:
            if self.market_probability is not None:
                raise CorpusIntegrityError(
                    "market_probability must stay missing when no selected price"
                )
            if not self.market_probability_missing_reason:
                raise CorpusIntegrityError(
                    "missing market price requires an explicit missing reason"
                )
        if self.forecast_probability is not None:
            raise CorpusIntegrityError(
                "forecast_probability must not be fabricated from temperature-only ECMWF"
            )
        if self.forecast_probability_missing_reason != FORECAST_PROBABILITY_UNAVAILABLE_REASON:
            raise CorpusIntegrityError(
                "forecast_probability_missing_reason must record the Phase4 data limitation"
            )
        if self.price_semantics != "DESCRIPTIVE_ONLY":
            raise CorpusIntegrityError("historical CLOB prices remain DESCRIPTIVE_ONLY")
        if self.checkpoint_lead_hours not in FIXED_CHECKPOINT_HOURS:
            raise CorpusIntegrityError("checkpoint_lead_hours is not a registered checkpoint")
        if self.settlement_label is not None:
            if self.settlement_label_missing_reason is not None:
                raise CorpusIntegrityError(
                    "settlement_label_missing_reason must be None when label present"
                )
            if not self.settlement_present:
                raise CorpusIntegrityError("settlement_present must be True when label present")
        elif not self.settlement_label_missing_reason:
            raise CorpusIntegrityError(
                "missing settlement label requires an explicit missing reason"
            )

    def as_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_lead_hours": self.checkpoint_lead_hours,
            "city": self.city,
            "clob_content_sha256": self.clob_content_sha256,
            "clob_identity": self.clob_identity,
            "decision_ts": self.decision_ts.isoformat(),
            "ecmwf_content_sha256": self.ecmwf_content_sha256,
            "ecmwf_identity": self.ecmwf_identity,
            "event_date": self.event_date,
            "event_family_id": self.event_family_id,
            "forecast_available_at": None
            if self.forecast_available_at is None
            else self.forecast_available_at.isoformat(),
            "forecast_probability": self.forecast_probability,
            "forecast_probability_missing_reason": self.forecast_probability_missing_reason,
            "market_price": self.market_price,
            "market_price_observed_at": None
            if self.market_price_observed_at is None
            else self.market_price_observed_at.isoformat(),
            "market_probability": self.market_probability,
            "market_probability_missing_reason": self.market_probability_missing_reason,
            "pit_classification": self.pit_classification,
            "price_semantics": self.price_semantics,
            "settlement_label": self.settlement_label,
            "settlement_label_missing_reason": self.settlement_label_missing_reason,
            "settlement_present": self.settlement_present,
            "station": self.station,
            "t0_left_censored": self.t0_left_censored,
            "t0_uncensored": self.t0_uncensored,
            "token_id": self.token_id,
            "track_a_forecast_calibration": self.track_a_forecast_calibration,
            "track_b_fixed_time_market_alpha": self.track_b_fixed_time_market_alpha,
            "track_c_early_market_alpha_primary": self.track_c_early_market_alpha_primary,
            "track_c_left_censored_cohort": self.track_c_left_censored_cohort,
        }


@dataclass(frozen=True, slots=True)
class Phase4ResearchCorpus:
    binding: FrozenBaselineBinding
    rows: tuple[Phase4ResearchRow, ...]
    data_limitations: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "binding": self.binding.as_dict(),
            "data_limitations": list(self.data_limitations),
            "row_count": len(self.rows),
            "rows": [row.as_dict() for row in self.rows],
        }


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise CorpusIntegrityError(f"expected json list at {path.as_posix()}")
    return [row for row in payload if isinstance(row, dict)]


def _load_json_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise CorpusIntegrityError(f"expected json object at {path.as_posix()}")
    return payload


def _parse_utc(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    observed = datetime.fromisoformat(str(value))
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=UTC)
    return observed.astimezone(UTC)


def _parse_price_points(row: dict[str, Any]) -> list[PricePoint]:
    points: list[PricePoint] = []
    for item in row.get("points") or []:
        if not isinstance(item, dict) or item.get("observed_at") is None:
            continue
        observed = _parse_utc(str(item["observed_at"]))
        if observed is None:
            continue
        price_raw = item.get("price")
        price = None if price_raw is None else float(price_raw)
        points.append(PricePoint(observed_at=observed, price=price))
    return points


def _event_midnight_utc(family: dict[str, Any]) -> datetime:
    year, month, day = (int(part) for part in str(family["date"]).split("-"))
    local = datetime(year, month, day, 0, 0, tzinfo=ZoneInfo(str(family["timezone_name"])))
    return local.astimezone(UTC)


def _missing_market_reason(
    *,
    classification: PitClassification,
    clob_row: dict[str, Any] | None,
) -> str:
    if classification is PitClassification.PRICE_HISTORY_EMPTY:
        if clob_row is not None and str(clob_row.get("classification") or "") == "VALID_EMPTY":
            return "VALID_EMPTY"
        return PitClassification.PRICE_HISTORY_EMPTY.value
    return classification.value


def _require_freeze_sha(payload: dict[str, Any], field: str) -> str:
    value = str(payload.get(field) or "").strip()
    if len(value) != 64:
        raise CorpusIntegrityError(f"freeze missing/invalid {field}")
    return value


def _validate_freeze_recorded_source_bindings(
    binding: FrozenBaselineBinding,
) -> Path:
    """Validate freeze-recorded view/parent/provenance bindings before reading inputs."""

    payload = binding.freeze_payload
    correction_namespace = binding.correction_namespace
    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    if not view.is_dir():
        raise CorpusIntegrityError(f"missing corrected audit view: {view.as_posix()}")

    expected_corrected_index = _require_freeze_sha(payload, "CORRECTED_OVERLAY_VIEW_INDEX_SHA256")
    actual_corrected_index = _recompute_corrected_overlay_view_index(view)
    if actual_corrected_index != expected_corrected_index:
        raise CorpusIntegrityError(
            "CORRECTED_OVERLAY_VIEW_INDEX_SHA256 mismatch against freeze artifact"
        )

    expected_canonical = _require_freeze_sha(payload, "CORRECTED_OVERLAY_CANONICAL_HASH")
    if _corrected_overlay_canonical_hash(view) != expected_canonical:
        raise CorpusIntegrityError(
            "CORRECTED_OVERLAY_CANONICAL_HASH mismatch against freeze artifact"
        )

    wrong_evidence = view / "correction_overlay" / "wrong_evidence_preserved.json"
    if not wrong_evidence.is_file():
        raise CorpusIntegrityError("missing freeze-recorded wrong_evidence_preserved.json")
    expected_preservation = _require_freeze_sha(payload, "PRESERVATION_EVIDENCE_HASH")
    if _file_sha256_path(wrong_evidence) != expected_preservation:
        raise CorpusIntegrityError("PRESERVATION_EVIDENCE_HASH mismatch against freeze artifact")
    expected_wrong_file = _require_freeze_sha(payload, "WRONG_EVIDENCE_PRESERVED_FILE_SHA256")
    if _file_sha256_path(wrong_evidence) != expected_wrong_file:
        raise CorpusIntegrityError(
            "WRONG_EVIDENCE_PRESERVED_FILE_SHA256 mismatch against freeze artifact"
        )

    expected_raw_index_file = _require_freeze_sha(payload, "RAW_OVERLAY_INDEX_FILE_SHA256")
    ledger_path = correction_namespace / "ledger.jsonl"
    if not ledger_path.is_file():
        raise CorpusIntegrityError("missing correction ledger.jsonl")
    if _file_sha256_path(ledger_path) != expected_raw_index_file:
        raise CorpusIntegrityError("RAW_OVERLAY_INDEX_FILE_SHA256 mismatch against freeze artifact")
    expected_raw_index = _require_freeze_sha(payload, "RAW_OVERLAY_INDEX_HASH")
    if _raw_overlay_index_hash(correction_namespace) != expected_raw_index:
        raise CorpusIntegrityError("RAW_OVERLAY_INDEX_HASH mismatch against freeze artifact")

    first_recovery_id = str(payload.get("FIRST_RECOVERY_COLLECTION_ID") or "").strip()
    if not first_recovery_id:
        raise CorpusIntegrityError("freeze missing FIRST_RECOVERY_COLLECTION_ID")
    first_recovery_namespace = Path(RECOVERY_RAW_STORAGE_NAMESPACE) / first_recovery_id
    if not first_recovery_namespace.is_dir():
        raise CorpusIntegrityError(
            f"first recovery namespace missing: {first_recovery_namespace.as_posix()}"
        )

    parent = _bind_parent_ecmwf_namespace(
        correction_namespace=correction_namespace,
        first_recovery_namespace=first_recovery_namespace,
    )
    expected_parent = str(payload.get("PARENT_ECMWF_NAMESPACE") or "").strip()
    if not expected_parent:
        raise CorpusIntegrityError("freeze missing PARENT_ECMWF_NAMESPACE")
    if (
        parent.as_posix() != expected_parent
        and str(parent) != expected_parent
        and parent.resolve() != Path(expected_parent).resolve()
    ):
        raise CorpusIntegrityError(
            f"parent ECMWF namespace mismatch: expected {expected_parent!r}, got {parent}"
        )
    expected_parent_id = str(payload.get("PARENT_ECMWF_COLLECTION_ID") or "").strip()
    if expected_parent_id and parent.name != expected_parent_id:
        raise CorpusIntegrityError(
            f"parent ECMWF collection id mismatch: expected {expected_parent_id!r}"
        )

    try:
        _assert_observation_source_files(
            parent_ecmwf_namespace=parent,
            correction_namespace=correction_namespace,
            first_recovery_namespace=first_recovery_namespace,
        )
    except ValueError as exc:
        raise CorpusIntegrityError(str(exc)) from exc

    expected_materialized_index = _require_freeze_sha(payload, "MATERIALIZED_VIEW_INDEX_SHA256")
    expected_provenance = _require_freeze_sha(payload, "MATERIALIZED_CLOB_PROVENANCE_DIGEST")
    actual_materialized_index = _recompute_materialized_view_index(
        correction_namespace=correction_namespace,
        first_recovery_namespace=first_recovery_namespace,
        expected_provenance_digest=expected_provenance,
    )
    if actual_materialized_index != expected_materialized_index:
        raise CorpusIntegrityError(
            "MATERIALIZED_VIEW_INDEX_SHA256 mismatch against freeze artifact"
        )

    return parent


def _bind_token_settlement_labels(
    *,
    parent: Path,
    families: list[dict[str, Any]],
    required_token_ids: set[str],
    allowed_event_dates: frozenset[str] | None = None,
) -> dict[str, str]:
    """Build token→settlement labels from hash-bound frozen Gamma raw evidence.

    When ``allowed_event_dates`` is set, Gamma rows outside that set are skipped
    before raw settlement payload deserialization. Default None preserves full
    Phase4 corpus behavior.
    """

    family_by_token: dict[str, dict[str, Any]] = {}
    for family in families:
        for token in family.get("yes_token_ids") or []:
            token_id = str(token)
            prior = family_by_token.get(token_id)
            if prior is not None and id(prior) != id(family):
                raise CorpusIntegrityError(f"token {token_id!r} owned by multiple event families")
            family_by_token[token_id] = family

    gamma_path = parent / "discovery" / "gamma_summaries.json"
    if not gamma_path.is_file():
        raise CorpusIntegrityError(f"missing parent gamma discovery: {gamma_path.as_posix()}")
    gamma_rows = _load_json_list(gamma_path)
    ledger = AppendOnlyLedger(parent / "ledger.jsonl")
    stations = catalog_stations()
    labels: dict[str, str] = {}
    retrieved_at = datetime(1970, 1, 1, tzinfo=UTC)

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
            raise CorpusIntegrityError(
                f"gamma discovery row missing identity/hash/path: {identity}"
            )
        ledger_rows = [
            item
            for item in ledger.records_for(identity)
            if item.content_sha256 and item.stable_raw_provenance_path
        ]
        if not ledger_rows:
            raise CorpusIntegrityError(f"gamma ledger provenance missing for {identity}")
        latest = ledger_rows[-1]
        if latest.content_sha256 != digest:
            raise CorpusIntegrityError(
                f"gamma discovery/ledger content_sha256 mismatch for {identity}"
            )
        if latest.stable_raw_provenance_path != stable:
            raise CorpusIntegrityError(
                f"gamma discovery/ledger stable path mismatch for {identity}"
            )
        runtime = parent / Path(stable)
        probe = probe_raw(runtime, digest)
        if not probe.exists or not probe.hash_matches:
            raise CorpusIntegrityError(f"gamma raw hash digest mismatch for {identity}")
        payload = _load_stable_raw(parent, stable)
        if not isinstance(payload, dict):
            raise CorpusIntegrityError(f"gamma raw payload unreadable for {identity}")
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
                token_id = str(snap.token_id)
                if token_id not in family_by_token:
                    continue
                if snap.settlement_label is None:
                    continue
                family = family_by_token[token_id]
                _assert_settlement_identity_aligned(
                    family=family,
                    token_id=token_id,
                    condition_id=str(snap.condition_id),
                )
                _merge_token_settlement_label(
                    labels,
                    token_id=token_id,
                    label=str(snap.settlement_label),
                )

    for token_id in sorted(required_token_ids):
        owned_family = family_by_token.get(token_id)
        if owned_family is None:
            raise CorpusIntegrityError(f"corpus token {token_id!r} missing family ownership")
        _require_settlement_label(
            token_id=token_id,
            event_family_id=str(owned_family.get("event_family_id") or ""),
            labels=labels,
            family_has_settlement=bool(owned_family.get("has_settlement")),
        )
    return labels


def load_frozen_research_corpus(
    *,
    correction_namespace: Path | None = None,
    allowed_event_dates: frozenset[str] | None = None,
) -> Phase4ResearchCorpus:
    """Load Phase 4 research rows from the immutable freeze binding.

    Requires direct baseline SHA/provenance validation plus freeze-recorded
    corrected/materialized view index and parent source bindings.
    Refuses alternate roots. Settlement labels come only from frozen Gamma raw.

    When ``allowed_event_dates`` is provided, only expected cells / families on
    those dates are constructed, and settlement binding skips Gamma raw outside
    the set before deserialization. ECMWF raw digest/ledger validation is also
    constrained to run identities referenced by the scoped expected cells before
    any digest map/list construction. Default None retains full Phase4 behavior.
    """

    binding = bind_frozen_baseline(correction_namespace)
    try:
        parent = _validate_freeze_recorded_source_bindings(binding)
    except ValueError as exc:
        if isinstance(exc, CorpusIntegrityError):
            raise
        raise CorpusIntegrityError(str(exc)) from exc

    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    families = _load_json_list(view / "events" / "accepted.json")
    expected = _load_json_list(view / "expected_cells.json")
    clob_map = _load_json_object(view / "plans" / "clob_cell_map.json")
    clob_parsed = _load_json_list(view / "parsed" / "clob.json")

    if allowed_event_dates is not None:
        allowed = frozenset(allowed_event_dates)
        expected = [
            cell
            for cell in expected
            if isinstance(cell, dict) and str(cell.get("date") or "") in allowed
        ]
        families = [
            family
            for family in families
            if isinstance(family, dict) and str(family.get("date") or "") in allowed
        ]

    if not parent.is_dir():
        raise CorpusIntegrityError(f"parent ECMWF namespace missing: {parent}")
    ecmwf_parsed_all = _load_json_list(parent / "parsed" / "ecmwf.json")
    ecmwf_map_all = _load_json_object(parent / "plans" / "ecmwf_cell_map.json")
    ecmwf_ledger = AppendOnlyLedger(parent / "ledger.jsonl")

    # Derive scoped ECMWF run identities from expected cells/families before any
    # digest binding, map construction, or ledger validation.
    if allowed_event_dates is not None:
        family_by_id_for_scope = {
            str(row["event_family_id"]): row
            for row in families
            if isinstance(row, dict) and row.get("event_family_id")
        }
        scoped_ecmwf_ids: set[str] = set()
        for cell in expected:
            run_cycle = cell.get("ecmwf_run_cycle")
            if not run_cycle:
                continue
            family = family_by_id_for_scope.get(str(cell.get("event_family_id") or ""))
            station = str(cell.get("station") or (family or {}).get("station") or "")
            scoped_ecmwf_ids.add(f"ecmwf:{station}:{run_cycle}")
        ecmwf_parsed = [
            row
            for row in ecmwf_parsed_all
            if isinstance(row, dict) and str(row.get("identity") or "") in scoped_ecmwf_ids
        ]
        ecmwf_ids = {str(row.get("identity") or "") for row in ecmwf_parsed if row.get("identity")}
        ecmwf_map = {
            key: value for key, value in ecmwf_map_all.items() if str(key) in scoped_ecmwf_ids
        }
    else:
        ecmwf_parsed = ecmwf_parsed_all
        ecmwf_map = ecmwf_map_all
        ecmwf_ids = {str(row.get("identity") or "") for row in ecmwf_parsed if row.get("identity")}

    try:
        _assert_namespace_raw_digests(
            namespace=parent,
            ledger=ecmwf_ledger,
            identities=ecmwf_ids,
            label="parent ECMWF",
        )
        _assert_merged_clob_identity_coherence(clob_parsed=clob_parsed, clob_map=clob_map)
    except ValueError as exc:
        raise CorpusIntegrityError(str(exc)) from exc

    # Parent ECMWF cell map must remain one-to-one for identities referenced by expected cells.
    ecmwf_cell_to: dict[tuple[str, int], str] = {}
    for identity, cells in ecmwf_map.items():
        if not isinstance(cells, list):
            continue
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            family_id = str(cell.get("event_family_id") or "")
            checkpoint = int(cell.get("checkpoint") or 0)
            if not family_id or not checkpoint:
                continue
            key = (family_id, checkpoint)
            prior = ecmwf_cell_to.get(key)
            if prior is not None and prior != str(identity):
                raise CorpusIntegrityError(
                    f"non-one-to-one parent ECMWF cell map for {family_id!r} checkpoint {checkpoint}"
                )
            ecmwf_cell_to[key] = str(identity)

    family_by_id = {str(row["event_family_id"]): row for row in families}
    parsed_by_identity = {str(row.get("identity") or ""): row for row in clob_parsed}
    if len(parsed_by_identity) != len(clob_parsed):
        raise CorpusIntegrityError("duplicate clob parsed identities")
    ecmwf_by_identity = {str(row.get("identity") or ""): row for row in ecmwf_parsed}

    try:
        cell_to_identity, identity_to_families = _build_one_to_one_cell_identity_map(clob_map)
    except CorpusIntegrityError:
        raise

    wrong_payload = _load_json_object(view / "correction_overlay" / "wrong_evidence_preserved.json")
    overlay_identities = {
        str(item) for item in (wrong_payload.get("overlay_identities") or []) if item
    }
    first_recovery_id = str(binding.freeze_payload.get("FIRST_RECOVERY_COLLECTION_ID") or "")
    first_recovery_namespace = Path(RECOVERY_RAW_STORAGE_NAMESPACE) / first_recovery_id
    try:
        _resolve_and_validate_merged_clob_provenance(
            clob_parsed=clob_parsed,
            clob_map=clob_map,
            overlay_identities=overlay_identities,
            first_recovery_namespace=first_recovery_namespace,
            correction_namespace=binding.correction_namespace,
        )
    except ValueError as exc:
        raise CorpusIntegrityError(str(exc)) from exc

    required_tokens: set[str]
    if allowed_event_dates is None:
        required_tokens = {
            str((row.get("params") or {}).get("market") or "")
            for row in clob_parsed
            if (row.get("params") or {}).get("market")
        }
    else:
        required_tokens = set()
        for cell in expected:
            family_id = str(cell.get("event_family_id") or "")
            checkpoint = int(cell["checkpoint"])
            clob_identity = cell_to_identity.get((family_id, checkpoint))
            if clob_identity is None:
                raise CorpusIntegrityError(
                    f"missing clob identity for {family_id!r} checkpoint {checkpoint}"
                )
            clob_row = parsed_by_identity.get(clob_identity)
            if clob_row is None:
                raise CorpusIntegrityError(f"missing parsed clob for identity {clob_identity}")
            token_id = str((clob_row.get("params") or {}).get("market") or "")
            if token_id:
                required_tokens.add(token_id)
    settlement_by_token = _bind_token_settlement_labels(
        parent=parent,
        families=families,
        required_token_ids=required_tokens,
        allowed_event_dates=allowed_event_dates,
    )

    price_points_by_identity = {
        identity: _parse_price_points(row) for identity, row in parsed_by_identity.items()
    }
    history_present_by_identity = {
        identity: bool(points) for identity, points in price_points_by_identity.items()
    }

    t0_by_identity: dict[str, Any] = {}
    for identity, row in parsed_by_identity.items():
        points = price_points_by_identity.get(identity) or []
        if not points:
            continue
        params = row.get("params") or {}
        start_ts = int(params.get("startTs") or 0)
        end_ts = int(params.get("endTs") or 0)
        request_start = datetime.fromtimestamp(start_ts, tz=UTC)
        request_end = datetime.fromtimestamp(end_ts, tz=UTC)
        mapped = sorted(identity_to_families.get(identity) or ())
        family = None
        token = str(params.get("market") or "")
        for family_id in mapped:
            candidate = family_by_id.get(family_id)
            if candidate is None:
                continue
            owned = {str(item) for item in (candidate.get("yes_token_ids") or [])}
            if token and token in owned:
                family = candidate
                break
        if family is None and mapped:
            family = family_by_id.get(mapped[0])
        event_ts = _event_midnight_utc(family) if family is not None else request_end
        axis = derive_t0_axis(request_start_ts=request_start, event_ts=event_ts, points=points)
        t0_by_identity[identity] = (
            axis,
            market_relative_targets(
                t0_ts=axis.first_observed_price_ts,
                points=points,
                valid_boundary_end_ts=request_end,
            ),
        )

    rows: list[Phase4ResearchRow] = []
    for cell in expected:
        family_id = str(cell.get("event_family_id") or "")
        family = family_by_id.get(family_id)
        if family is None:
            raise CorpusIntegrityError(f"expected cell missing family {family_id!r}")
        checkpoint = int(cell["checkpoint"])
        if checkpoint not in FIXED_CHECKPOINT_HOURS:
            raise CorpusIntegrityError(f"unregistered checkpoint {checkpoint}")
        timezone_name = str(family.get("timezone_name") or "UTC")
        decision = decision_timestamp(str(cell["date"]), timezone_name, checkpoint)

        clob_identity = cell_to_identity.get((family_id, checkpoint))
        if clob_identity is None:
            raise CorpusIntegrityError(
                f"missing clob identity for {family_id!r} checkpoint {checkpoint}"
            )
        clob_row = parsed_by_identity.get(clob_identity)
        if clob_row is None:
            raise CorpusIntegrityError(f"missing parsed clob for identity {clob_identity}")
        if str(clob_row.get("price_semantics") or "") != "DESCRIPTIVE_ONLY":
            raise CorpusIntegrityError(f"non-descriptive price semantics for {clob_identity}")

        token_id = str((clob_row.get("params") or {}).get("market") or "")
        if not token_id:
            raise CorpusIntegrityError(f"clob identity {clob_identity} missing market token")
        assert_token_owned_by_family(family, token_id)
        settlement_label = _require_settlement_label(
            token_id=token_id,
            event_family_id=family_id,
            labels=settlement_by_token,
            family_has_settlement=bool(family.get("has_settlement")),
        )

        points = price_points_by_identity.get(clob_identity) or []
        history_present = history_present_by_identity.get(clob_identity, False)
        selected = select_price_at_or_before(points, decision)
        classification = classify_market_pit(
            selected_price=selected,
            decision_ts=decision,
            price_history_present=history_present,
        )
        if selected is not None and selected.observed_at > decision:
            raise CorpusIntegrityError("selected price observed_at after decision_ts")

        run_cycle = cell.get("ecmwf_run_cycle")
        station = str(cell.get("station") or family.get("station") or "")
        ecmwf_identity = None if not run_cycle else f"ecmwf:{station}:{run_cycle}"
        ecmwf_row = ecmwf_by_identity.get(ecmwf_identity or "")
        forecast_available_at = None
        ecmwf_content_sha256 = None
        forecast_pit_valid = False
        if ecmwf_row is not None:
            ecmwf_content_sha256 = (
                None
                if ecmwf_row.get("content_sha256") is None
                else str(ecmwf_row["content_sha256"])
            )
            available = _parse_utc(
                None if ecmwf_row.get("available_at") is None else str(ecmwf_row["available_at"])
            )
            if available is not None and available <= decision:
                forecast_available_at = available
                forecast_pit_valid = True
            elif available is not None and available > decision:
                # Do not attach a future available_at to the row.
                forecast_available_at = None
                forecast_pit_valid = False

        axis_targets = t0_by_identity.get(clob_identity)
        if axis_targets is None:
            t0_left = False
            t0_uncensored = False
            within_boundary = False
        else:
            axis, targets = axis_targets
            t0_left = bool(axis.t0_left_censored)
            t0_uncensored = bool(axis.t0_uncensored)
            within_boundary = bool(targets) and any(
                target.label == "T0" and target.eligible_within_boundary for target in targets
            )

        settlement_present = True
        market_pit_valid = classification is PitClassification.PIT_VALID
        tracks = derive_track_eligibility(
            forecast_pit_valid=forecast_pit_valid,
            settlement_present=settlement_present,
            market_pit_valid=market_pit_valid,
            t0_uncensored=t0_uncensored,
            within_boundary=within_boundary,
        )

        if selected is None:
            market_price = None
            market_observed = None
            market_probability = None
            market_missing = _missing_market_reason(
                classification=classification, clob_row=clob_row
            )
        else:
            market_price = selected.price
            market_observed = selected.observed_at
            market_probability = selected.price
            market_missing = None

        rows.append(
            Phase4ResearchRow(
                token_id=token_id,
                event_family_id=family_id,
                city=str(cell.get("city") or family.get("city") or ""),
                station=station,
                event_date=str(cell.get("date") or family.get("date") or ""),
                checkpoint_lead_hours=checkpoint,
                decision_ts=decision,
                settlement_present=settlement_present,
                settlement_label=settlement_label,
                settlement_label_missing_reason=None,
                forecast_available_at=forecast_available_at,
                forecast_probability=None,
                forecast_probability_missing_reason=FORECAST_PROBABILITY_UNAVAILABLE_REASON,
                market_price=market_price,
                market_price_observed_at=market_observed,
                market_probability=market_probability,
                market_probability_missing_reason=market_missing,
                price_semantics="DESCRIPTIVE_ONLY",
                track_a_forecast_calibration=tracks.track_a_forecast_calibration,
                track_b_fixed_time_market_alpha=tracks.track_b_fixed_time_market_alpha,
                track_c_early_market_alpha_primary=tracks.track_c_early_market_alpha_primary,
                track_c_left_censored_cohort=tracks.track_c_left_censored_cohort,
                t0_left_censored=t0_left,
                t0_uncensored=t0_uncensored,
                clob_identity=clob_identity,
                ecmwf_identity=ecmwf_identity,
                clob_content_sha256=(
                    None
                    if clob_row.get("content_sha256") is None
                    else str(clob_row["content_sha256"])
                ),
                ecmwf_content_sha256=ecmwf_content_sha256,
                pit_classification=classification.value,
            )
        )

    limitations = (
        FORECAST_PROBABILITY_UNAVAILABLE_REASON,
        "HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
        "NO_FORWARD_FILL",
        "NO_SYNTHETIC_PRICE",
    )
    return Phase4ResearchCorpus(
        binding=binding,
        rows=tuple(rows),
        data_limitations=limitations,
    )
