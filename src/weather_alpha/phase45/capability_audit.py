"""Phase45 Stage0 frozen-evidence capability audit.

Concludes C BUCKET_OUTCOME_CALIBRATION_ONLY from offline frozen local evidence.
Does not calculate forecast probabilities and does not mutate Phase35 evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from weather_alpha.models.timeutil import ensure_utc
from weather_alpha.phase35.checkpoints import decision_timestamp
from weather_alpha.phase35.full_collection.correction_recovery import (
    _assert_namespace_raw_digests,
)
from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
from weather_alpha.phase35.full_collection.ledger import AppendOnlyLedger
from weather_alpha.phase35.full_collection.v2_protocol import FIXED_CHECKPOINT_HOURS
from weather_alpha.phase45.target_alignment import (
    FrozenTargetBinding,
    TargetAlignment,
    TargetAlignmentError,
    bind_frozen_target_evidence,
    build_target_alignment,
    validate_outcome_parser_identity,
)

CAPABILITY_C = "C"
CAPABILITY_C_LABEL = "BUCKET_OUTCOME_CALIBRATION_ONLY"

KNOWN_ACCEPTED_EVENT_FAMILY_COUNT = 440
KNOWN_EXPECTED_CELL_COUNT = 2640
KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT = 1329

_REQUIRED_HOURLY_VAR = "temperature_2m"
_REQUIRED_MODEL = "ecmwf_ifs"


class CapabilityAuditError(ValueError):
    """Raised when frozen evidence cannot support the Stage0 capability conclusion."""


@dataclass(frozen=True, slots=True)
class EvidenceCapabilityReport:
    capability_class: str
    capability_label: str
    accepted_event_family_count: int
    expected_cell_count: int
    ecmwf_ifs_hourly_point_temperature_success_count: int
    ensemble_members_present: bool
    daily_fields_present: bool
    exact_continuous_wunderground_station_realization_present: bool
    settlement_label_source: str
    market_target_description: str
    parent_ecmwf_namespace: str
    target_alignment: TargetAlignment
    evidence_limits: tuple[str, ...]
    unavailable_capabilities: tuple[str, ...]
    settlement_tokens_bound: int = 0
    gamma_raw_identities_bound: int = 0
    station_identities_bound: tuple[str, ...] = ()
    native_unit_bucket_geometries_observed: tuple[str, ...] = ()
    ecmwf_raw_identities_bound: int = 0
    ecmwf_pit_cells_verified: int = 0
    ecmwf_pit_source_bound: bool = False
    held_out_settlement_labels_not_accessed: bool = False
    settlement_binding_stages: tuple[str, ...] = ()
    settlement_binding_allowed_event_date_count: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted_event_family_count": self.accepted_event_family_count,
            "capability_class": self.capability_class,
            "capability_label": self.capability_label,
            "daily_fields_present": self.daily_fields_present,
            "ecmwf_ifs_hourly_point_temperature_success_count": (
                self.ecmwf_ifs_hourly_point_temperature_success_count
            ),
            "ecmwf_pit_cells_verified": self.ecmwf_pit_cells_verified,
            "ecmwf_pit_source_bound": self.ecmwf_pit_source_bound,
            "ecmwf_raw_identities_bound": self.ecmwf_raw_identities_bound,
            "ensemble_members_present": self.ensemble_members_present,
            "evidence_limits": list(self.evidence_limits),
            "exact_continuous_wunderground_station_realization_present": (
                self.exact_continuous_wunderground_station_realization_present
            ),
            "expected_cell_count": self.expected_cell_count,
            "gamma_raw_identities_bound": self.gamma_raw_identities_bound,
            "held_out_settlement_labels_not_accessed": (
                self.held_out_settlement_labels_not_accessed
            ),
            "market_target_description": self.market_target_description,
            "native_unit_bucket_geometries_observed": list(
                self.native_unit_bucket_geometries_observed
            ),
            "parent_ecmwf_namespace": self.parent_ecmwf_namespace,
            "settlement_binding_allowed_event_date_count": (
                self.settlement_binding_allowed_event_date_count
            ),
            "settlement_binding_stages": list(self.settlement_binding_stages),
            "settlement_label_source": self.settlement_label_source,
            "settlement_tokens_bound": self.settlement_tokens_bound,
            "station_identities_bound": list(self.station_identities_bound),
            "target_alignment": self.target_alignment.as_dict(),
            "unavailable_capabilities": list(self.unavailable_capabilities),
        }


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CapabilityAuditError(f"unreadable json: {path.as_posix()}") from exc


def _require_list(path: Path) -> list[Any]:
    payload = _load_json(path)
    if not isinstance(payload, list):
        raise CapabilityAuditError(f"expected json list: {path.as_posix()}")
    return payload


def _require_object(path: Path) -> dict[str, Any]:
    payload = _load_json(path)
    if not isinstance(payload, dict):
        raise CapabilityAuditError(f"expected json object: {path.as_posix()}")
    return payload


def _relative_parent(path: Path) -> str:
    posix = path.as_posix()
    marker = "data/phase35/"
    index = posix.find(marker)
    if index >= 0:
        return posix[index:]
    return path.name


def _parse_utc(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError as exc:
        raise CapabilityAuditError(f"invalid UTC timestamp: {value!r}") from exc


def _assert_hourly_point_temperature_only(plans: list[Any], raw_paths: list[Path]) -> None:
    for plan in plans:
        if not isinstance(plan, dict):
            raise CapabilityAuditError("ecmwf plan row must be an object")
        params = plan.get("params")
        if not isinstance(params, dict):
            raise CapabilityAuditError("ecmwf plan missing params")
        if "daily" in params:
            raise CapabilityAuditError("daily fields present in ECMWF plan params; refusing")
        models = str(params.get("models") or "")
        if models != _REQUIRED_MODEL:
            raise CapabilityAuditError(f"expected models={_REQUIRED_MODEL!r}, got {models!r}")
        hourly_param = str(params.get("hourly") or "")
        if _REQUIRED_HOURLY_VAR not in hourly_param.split(","):
            raise CapabilityAuditError("ECMWF plan missing hourly temperature_2m")
        blob = json.dumps(params).lower()
        if "member" in blob or "ensemble" in blob:
            raise CapabilityAuditError("ensemble/member fields in ECMWF plan; refusing")

    for raw_path in raw_paths:
        payload = _load_json(raw_path)
        if not isinstance(payload, dict):
            raise CapabilityAuditError(f"ECMWF raw payload must be object: {raw_path.as_posix()}")
        if "daily" in payload and payload["daily"] not in (None, {}, []):
            raise CapabilityAuditError("daily fields present in ECMWF raw payload; refusing")
        hourly_block = payload.get("hourly")
        if not isinstance(hourly_block, dict) or _REQUIRED_HOURLY_VAR not in hourly_block:
            raise CapabilityAuditError("ECMWF raw missing hourly temperature_2m")
        for key in hourly_block:
            if "member" in str(key).lower():
                raise CapabilityAuditError("ensemble member series present in ECMWF raw; refusing")


def _bind_ecmwf_raw_digests(*, parent: Path, success_rows: list[dict[str, Any]]) -> int:
    """Bind SUCCESS ECMWF parsed rows to ledger+raw digests (Phase4 convention)."""

    ledger_path = parent / "ledger.jsonl"
    if not ledger_path.is_file():
        raise CapabilityAuditError("ECMWF ledger missing; refusing unbound PIT feature claim")
    identities = {str(row.get("identity") or "") for row in success_rows if row.get("identity")}
    if not identities:
        raise CapabilityAuditError("no ECMWF SUCCESS identities to bind")
    ledger = AppendOnlyLedger(ledger_path)
    try:
        _assert_namespace_raw_digests(
            namespace=parent,
            ledger=ledger,
            identities=identities,
            label="parent ECMWF",
        )
    except ValueError as exc:
        raise CapabilityAuditError(f"ECMWF raw digest/ledger binding refused: {exc}") from exc

    # Parsed content_sha256 must match ledger-bound digest for each SUCCESS row.
    for row in success_rows:
        identity = str(row.get("identity") or "")
        digest = str(row.get("content_sha256") or "")
        stable = row.get("stable_raw_provenance_path")
        if not identity or not digest or not isinstance(stable, str) or not stable:
            raise CapabilityAuditError(f"ECMWF SUCCESS row missing identity/hash/path: {identity}")
        ledger_rows = [
            item
            for item in ledger.records_for(identity)
            if item.content_sha256 and item.stable_raw_provenance_path
        ]
        if not ledger_rows:
            raise CapabilityAuditError(f"ECMWF ledger provenance missing for {identity}")
        latest = ledger_rows[-1]
        if latest.content_sha256 != digest:
            raise CapabilityAuditError(
                f"ECMWF parsed/ledger content_sha256 mismatch for {identity}"
            )
        if latest.stable_raw_provenance_path != stable:
            raise CapabilityAuditError(f"ECMWF parsed/ledger stable path mismatch for {identity}")
    return len(identities)


def _verify_ecmwf_pit_for_expected_cells(
    *,
    parent: Path,
    correction_namespace: Path,
    ecmwf_by_identity: dict[str, dict[str, Any]],
    allowed_event_dates: frozenset[str] | None = None,
) -> int:
    """Verify available_at <= decision_ts for cells with bound ECMWF sources.

    Fail closed when a cell references an ECMWF identity that is not digest-bound
    or when available_at is after decision_ts while claiming PIT feature usability.

    When ``allowed_event_dates`` is set, filter cells/families to that set at the
    first iterating boundary before any family/cell verification or identity
    lookup. Empty allow-list refuses. None retains full-corpus verification for
    explicit post-heldout / full-audit callers.
    """

    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    cells_path = view / "expected_cells.json"
    families_path = view / "events" / "accepted.json"
    if not cells_path.is_file() or not families_path.is_file():
        raise CapabilityAuditError("frozen expected cells/families missing for ECMWF PIT binding")

    if allowed_event_dates is not None and not allowed_event_dates:
        raise CapabilityAuditError(
            "refusing ECMWF PIT verification with empty allowed_event_dates scope"
        )

    # Raw JSON containers may be read once; filter at the first iterating boundary
    # so TEST cell/family identities are never retained for verification.
    cells: list[dict[str, Any]] = []
    for cell in _require_list(cells_path):
        if not isinstance(cell, dict):
            raise CapabilityAuditError("expected cell must be an object")
        if allowed_event_dates is not None:
            day = str(cell.get("date") or "")
            if day not in allowed_event_dates:
                continue
        cells.append(cell)

    families: dict[str, dict[str, Any]] = {}
    for row in _require_list(families_path):
        if not isinstance(row, dict):
            continue
        if allowed_event_dates is not None:
            day = str(row.get("date") or "")
            if day not in allowed_event_dates:
                continue
        family_id = str(row.get("event_family_id") or "")
        if family_id:
            families[family_id] = row

    verified = 0
    for cell in cells:
        family_id = str(cell.get("event_family_id") or "")
        family = families.get(family_id)
        if family is None:
            raise CapabilityAuditError(f"expected cell missing family {family_id!r}")
        checkpoint = int(cell["checkpoint"])
        if checkpoint not in FIXED_CHECKPOINT_HOURS:
            raise CapabilityAuditError(f"unregistered checkpoint {checkpoint}")
        timezone_name = str(family.get("timezone_name") or "UTC")
        decision = decision_timestamp(str(cell["date"]), timezone_name, checkpoint)
        run_cycle = cell.get("ecmwf_run_cycle")
        station = str(cell.get("station") or family.get("station") or "")
        if not run_cycle:
            # Missing forecast source remains missing; do not claim PIT.
            continue
        identity = f"ecmwf:{station}:{run_cycle}"
        row = ecmwf_by_identity.get(identity)
        if row is None:
            raise CapabilityAuditError(
                f"ECMWF PIT source unbound for cell {family_id!r} identity {identity!r}"
            )
        if not row.get("content_sha256") or not row.get("stable_raw_provenance_path"):
            raise CapabilityAuditError(
                f"ECMWF PIT feature refused without source digest for {identity}"
            )
        available = _parse_utc(
            None if row.get("available_at") is None else str(row["available_at"])
        )
        if available is None:
            raise CapabilityAuditError(f"ECMWF available_at missing for bound identity {identity}")
        if available > decision:
            raise CapabilityAuditError(
                f"ECMWF available_at after decision_ts for {identity}; PIT refused"
            )
        verified += 1
    if verified < 1:
        raise CapabilityAuditError("no ECMWF PIT cells verified; refusing unbound PIT claim")
    return verified


def _ecmwf_identities_for_cells(
    *,
    correction_namespace: Path,
    allowed_event_dates: frozenset[str] | None,
) -> frozenset[str]:
    """Collect ECMWF identities referenced by allow-scoped expected cells.

    Filters at the first iterating boundary; TEST dates never enter the set.
    """

    view = correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    cells_path = view / "expected_cells.json"
    families_path = view / "events" / "accepted.json"
    if not cells_path.is_file() or not families_path.is_file():
        raise CapabilityAuditError(
            "frozen expected cells/families missing for ECMWF identity scope"
        )

    families: dict[str, dict[str, Any]] = {}
    for row in _require_list(families_path):
        if not isinstance(row, dict):
            continue
        if (
            allowed_event_dates is not None
            and str(row.get("date") or "") not in allowed_event_dates
        ):
            continue
        family_id = str(row.get("event_family_id") or "")
        if family_id:
            families[family_id] = row

    identities: set[str] = set()
    for cell in _require_list(cells_path):
        if not isinstance(cell, dict):
            continue
        if (
            allowed_event_dates is not None
            and str(cell.get("date") or "") not in allowed_event_dates
        ):
            continue
        run_cycle = cell.get("ecmwf_run_cycle")
        if not run_cycle:
            continue
        family = families.get(str(cell.get("event_family_id") or ""))
        station = str(cell.get("station") or (family or {}).get("station") or "")
        identities.add(f"ecmwf:{station}:{run_cycle}")
    return frozenset(identities)


def audit_evidence_capability(
    *,
    parent_ecmwf_namespace: Path,
    accepted_event_family_count: int = KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
    expected_cell_count: int = KNOWN_EXPECTED_CELL_COUNT,
    ecmwf_success_count: int = KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
    verify_counts_against_namespace: bool = True,
    verify_frozen_target_binding: bool = False,
    correction_namespace: Path | None = None,
    allowed_event_dates: frozenset[str] | None = None,
    full_corpus_frozen_target_binding: bool = False,
) -> EvidenceCapabilityReport:
    """Audit frozen ECMWF capability evidence for Stage0.

    When ``verify_frozen_target_binding`` is True, either:
    - pass a nonempty ``allowed_event_dates`` scope (pre-heldout), or
    - set ``full_corpus_frozen_target_binding=True`` (explicit post-heldout /
      full-audit mode; never used by pre-heldout Stage0 writers).
    """

    parent = parent_ecmwf_namespace
    if not parent.is_dir():
        raise CapabilityAuditError(f"parent ECMWF namespace missing: {parent.as_posix()}")

    if verify_frozen_target_binding:
        if full_corpus_frozen_target_binding:
            if allowed_event_dates is not None:
                raise CapabilityAuditError(
                    "full_corpus_frozen_target_binding cannot combine with allowed_event_dates"
                )
        elif not allowed_event_dates:
            raise CapabilityAuditError(
                "refusing verify_frozen_target_binding without nonempty allowed_event_dates "
                "scope (or explicit full_corpus_frozen_target_binding)"
            )

    plans = _require_list(parent / "plans" / "ecmwf.json")
    parsed = _require_list(parent / "parsed" / "ecmwf.json")
    all_success_rows = [
        row
        for row in parsed
        if isinstance(row, dict) and str(row.get("classification") or "") == "SUCCESS"
    ]

    if verify_counts_against_namespace:
        accepted = _require_list(parent / "events" / "accepted.json")
        cells = _require_list(parent / "expected_cells.json")
        if len(accepted) != accepted_event_family_count:
            raise CapabilityAuditError(
                f"accepted family count mismatch: expected {accepted_event_family_count}, "
                f"got {len(accepted)}"
            )
        if len(cells) != expected_cell_count:
            raise CapabilityAuditError(
                f"expected cell count mismatch: expected {expected_cell_count}, got {len(cells)}"
            )
        if len(all_success_rows) != ecmwf_success_count:
            raise CapabilityAuditError(
                f"ECMWF SUCCESS count mismatch: expected {ecmwf_success_count}, "
                f"got {len(all_success_rows)}"
            )
        if len(plans) != ecmwf_success_count:
            raise CapabilityAuditError(
                f"ECMWF plan count mismatch: expected {ecmwf_success_count}, got {len(plans)}"
            )

    # Scope raw SUCCESS rows/paths before shape check or digest binding.
    success_rows = all_success_rows
    if allowed_event_dates is not None:
        if correction_namespace is None or not correction_namespace.is_dir():
            raise CapabilityAuditError(
                "scoped ECMWF raw filtering refused: correction_namespace required for "
                "expected-cell identity derivation"
            )
        scoped_identities = _ecmwf_identities_for_cells(
            correction_namespace=correction_namespace,
            allowed_event_dates=allowed_event_dates,
        )
        success_rows = [
            row for row in all_success_rows if str(row.get("identity") or "") in scoped_identities
        ]
        if not success_rows:
            raise CapabilityAuditError(
                "no ECMWF SUCCESS identities in allowed_event_dates scope; refusing"
            )

    raw_paths: list[Path] = []
    for row in success_rows:
        stable = row.get("stable_raw_provenance_path")
        if not isinstance(stable, str) or not stable:
            raise CapabilityAuditError("SUCCESS ECMWF row missing stable_raw_provenance_path")
        raw_path = parent / stable
        if not raw_path.is_file():
            raise CapabilityAuditError(f"missing ECMWF raw: {stable}")
        raw_paths.append(raw_path)

    _assert_hourly_point_temperature_only(plans, raw_paths)

    frozen_binding: FrozenTargetBinding | None = None
    ecmwf_raw_identities_bound = 0
    ecmwf_pit_cells_verified = 0
    ecmwf_pit_source_bound = False
    held_out_settlement_labels_not_accessed = False
    settlement_binding_stages: tuple[str, ...] = ()
    settlement_binding_allowed_event_date_count: int | None = None
    if allowed_event_dates is not None:
        held_out_settlement_labels_not_accessed = True
        settlement_binding_stages = ("train", "validation")
        settlement_binding_allowed_event_date_count = len(allowed_event_dates)

    if verify_frozen_target_binding:
        if correction_namespace is None or not correction_namespace.is_dir():
            raise CapabilityAuditError(
                "gamma settlement provenance refused: correction namespace required "
                "for frozen target binding"
            )
        try:
            frozen_binding = bind_frozen_target_evidence(
                parent_ecmwf_namespace=parent,
                correction_namespace=correction_namespace,
                allowed_event_dates=allowed_event_dates,
            )
        except TargetAlignmentError as exc:
            raise CapabilityAuditError(str(exc)) from exc
        alignment = frozen_binding.alignment
        validate_outcome_parser_identity(alignment)

        ecmwf_raw_identities_bound = _bind_ecmwf_raw_digests(
            parent=parent, success_rows=success_rows
        )
        ecmwf_by_identity = {
            str(row.get("identity") or ""): row for row in success_rows if row.get("identity")
        }
        ecmwf_pit_cells_verified = _verify_ecmwf_pit_for_expected_cells(
            parent=parent,
            correction_namespace=correction_namespace,
            ecmwf_by_identity=ecmwf_by_identity,
            allowed_event_dates=allowed_event_dates,
        )
        ecmwf_pit_source_bound = True
    else:
        alignment = build_target_alignment()
        validate_outcome_parser_identity(alignment)

    if frozen_binding is None:
        # Without frozen binding, refuse to claim Gamma/Wunderground settlement facts.
        settlement_label_source = "UNBOUND_SETTLEMENT_CLAIM_REFUSED"
        market_target_description = alignment.market_target_description
        exact_continuous = False
        settlement_tokens_bound = 0
        gamma_raw_identities_bound = 0
        station_identities_bound: tuple[str, ...] = ()
        native_geometries: tuple[str, ...] = ()
        if verify_frozen_target_binding:
            raise CapabilityAuditError("frozen target binding required but missing")
    else:
        settlement_label_source = frozen_binding.settlement_label_source
        market_target_description = frozen_binding.market_target_description
        exact_continuous = frozen_binding.exact_continuous_wunderground_station_realization_present
        settlement_tokens_bound = frozen_binding.settlement_tokens_bound
        gamma_raw_identities_bound = frozen_binding.gamma_raw_identities_bound
        station_identities_bound = frozen_binding.station_identities_bound
        native_geometries = frozen_binding.native_unit_bucket_geometries_observed

    evidence_limits_list = [
        f"ACCEPTED_EVENT_FAMILY_COUNT={accepted_event_family_count}",
        f"EXPECTED_CELL_COUNT={expected_cell_count}",
        f"ECMWF_IFS_HOURLY_POINT_TEMPERATURE_SUCCESS_COUNT={ecmwf_success_count}",
        "NO_ENSEMBLE_MEMBERS",
        "NO_DAILY_FIELDS_IN_ECMWF_PAYLOADS",
        "NO_EXACT_CONTINUOUS_WUNDERGROUND_STATION_REALIZATION",
        f"SETTLEMENT_LABELS_FROM_{settlement_label_source}",
        "FORECAST_GRID_DAILY_MAX_NOT_EQUIVALENT_TO_STATION_DAILY_MAX",
        "NATIVE_ECMWF_BUCKET_PROBABILITY_UNAVAILABLE",
        f"ECMWF_PIT_SOURCE_BOUND={ecmwf_pit_source_bound}",
        f"ECMWF_RAW_IDENTITIES_BOUND={ecmwf_raw_identities_bound}",
        f"ECMWF_PIT_CELLS_VERIFIED={ecmwf_pit_cells_verified}",
    ]
    if held_out_settlement_labels_not_accessed:
        evidence_limits_list.extend(
            [
                "HELD_OUT_SETTLEMENT_LABELS_NOT_ACCESSED=true",
                "SETTLEMENT_BINDING_STAGES=train,validation",
                (
                    "SETTLEMENT_BINDING_ALLOWED_EVENT_DATE_COUNT="
                    f"{settlement_binding_allowed_event_date_count}"
                ),
                f"SETTLEMENT_TOKENS_BOUND_TRAIN_VALIDATION={settlement_tokens_bound}",
                f"GAMMA_RAW_IDENTITIES_BOUND_TRAIN_VALIDATION={gamma_raw_identities_bound}",
            ]
        )
    evidence_limits = tuple(evidence_limits_list)
    unavailable = (
        "NATIVE_ECMWF_ENSEMBLE_BUCKET_PROBABILITY",
        "NATIVE_ECMWF_DAILY_FIELD_PROBABILITY",
        "EXACT_CONTINUOUS_WUNDERGROUND_STATION_REALIZATION_CALIBRATION",
        "INVENTED_SIGMA_GAUSSIAN_AROUND_GRID_MAX",
    )

    return EvidenceCapabilityReport(
        capability_class=CAPABILITY_C,
        capability_label=CAPABILITY_C_LABEL,
        accepted_event_family_count=accepted_event_family_count,
        expected_cell_count=expected_cell_count,
        ecmwf_ifs_hourly_point_temperature_success_count=ecmwf_success_count,
        ensemble_members_present=False,
        daily_fields_present=False,
        exact_continuous_wunderground_station_realization_present=exact_continuous,
        settlement_label_source=settlement_label_source,
        market_target_description=market_target_description,
        parent_ecmwf_namespace=_relative_parent(parent),
        target_alignment=alignment,
        evidence_limits=evidence_limits,
        unavailable_capabilities=unavailable,
        settlement_tokens_bound=settlement_tokens_bound,
        gamma_raw_identities_bound=gamma_raw_identities_bound,
        station_identities_bound=station_identities_bound,
        native_unit_bucket_geometries_observed=native_geometries,
        ecmwf_raw_identities_bound=ecmwf_raw_identities_bound,
        ecmwf_pit_cells_verified=ecmwf_pit_cells_verified,
        ecmwf_pit_source_bound=ecmwf_pit_source_bound,
        held_out_settlement_labels_not_accessed=held_out_settlement_labels_not_accessed,
        settlement_binding_stages=settlement_binding_stages,
        settlement_binding_allowed_event_date_count=settlement_binding_allowed_event_date_count,
    )
