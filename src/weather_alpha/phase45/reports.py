"""Phase45 Stage0 deterministic report writers.

Writes only under a caller-selected Phase45 output root. Never under
data/phase35/historical. Paths stay relative / root-safe.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from weather_alpha.phase4.baseline import (
    PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    bind_frozen_baseline,
)
from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots
from weather_alpha.phase45.analysis import evaluate_phase45_final_analysis
from weather_alpha.phase45.capability_audit import (
    KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
    KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
    KNOWN_EXPECTED_CELL_COUNT,
    EvidenceCapabilityReport,
    audit_evidence_capability,
)
from weather_alpha.phase45.method_contract import (
    load_prespecified_method_contract,
    serialize_method_contract,
)
from weather_alpha.phase45.rows import (
    Phase45ResearchRow,
    _chronological_split_from_namespace,
    _train_validation_allowed_event_dates,
    build_phase45_rows_from_frozen_baseline,
)
from weather_alpha.phase45.validation import run_train_validation_probabilization
from weather_alpha.research.types import ResearchSnapshot

_HISTORICAL_ROOT = Path("data/phase35/historical")
_METHOD_CONTRACT_FILENAME = "phase45_method_contract.json"


def _chronological_split_for_final(correction_namespace: Path) -> Any:
    return _chronological_split_from_namespace(correction_namespace)


@dataclass(frozen=True, slots=True)
class Phase45Stage0Artifacts:
    output_root: Path
    evidence_capability_json_path: Path
    evidence_capability_md_path: Path
    method_contract_json_path: Path | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "evidence_capability_json": self.evidence_capability_json_path.name,
            "evidence_capability_md": self.evidence_capability_md_path.name,
        }
        if self.method_contract_json_path is not None:
            payload["method_contract_json"] = self.method_contract_json_path.name
        return payload


def _assert_output_root_allowed(output_root: Path) -> Path:
    resolved = output_root.resolve()
    frozen = Path(PHASE4_CANONICAL_CORRECTION_NAMESPACE).resolve()
    historical = _HISTORICAL_ROOT.resolve()
    under_frozen = resolved == frozen or frozen in resolved.parents
    try:
        resolved.relative_to(historical)
        under_historical = True
    except ValueError:
        under_historical = False
    posix = resolved.as_posix()
    if under_frozen or under_historical or PHASE4_CANONICAL_CORRECTION_NAMESPACE in posix:
        raise ValueError(
            "refusing to write Phase45 reports under frozen correction namespace / historical root"
        )
    return resolved


def _canonical_dumps(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    assert_text_has_no_machine_roots(encoded)
    return encoded


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_canonical_dumps(payload), encoding="utf-8")


def _count_allowed_expected_cells(
    *,
    correction_namespace: Path,
    allowed_event_dates: frozenset[str],
) -> int:
    cells_path = correction_namespace / CORRECTED_AUDIT_VIEW_NAME / "expected_cells.json"
    cells = json.loads(cells_path.read_text(encoding="utf-8"))
    if not isinstance(cells, list):
        raise ValueError(f"expected cells list missing: {cells_path.as_posix()}")
    return sum(
        1
        for cell in cells
        if isinstance(cell, dict) and str(cell.get("date") or "") in allowed_event_dates
    )


_FULL_INVENTORY_LIMIT_PREFIXES = (
    "ACCEPTED_EVENT_FAMILY_COUNT=",
    "EXPECTED_CELL_COUNT=",
    "ECMWF_IFS_HOURLY_POINT_TEMPERATURE_SUCCESS_COUNT=",
)


def _preheldout_capability_payload(
    report: EvidenceCapabilityReport,
    *,
    allowed_event_dates: frozenset[str],
    allowed_expected_cell_count: int,
) -> dict[str, Any]:
    """Public pre-heldout serialization: scoped counts only, no full inventory."""

    payload = report.as_dict()
    # Omit full freeze inventory fields; keep only scoped allow-list counts.
    payload.pop("accepted_event_family_count", None)
    payload.pop("expected_cell_count", None)
    payload.pop("ecmwf_ifs_hourly_point_temperature_success_count", None)
    payload["allowed_expected_cell_count"] = allowed_expected_cell_count
    payload["allowed_event_date_count"] = len(allowed_event_dates)
    rewritten_limits: list[str] = []
    for item in payload.get("evidence_limits") or []:
        text = str(item)
        if text.startswith("EXPECTED_CELL_COUNT="):
            rewritten_limits.append(f"ALLOWED_EXPECTED_CELL_COUNT={allowed_expected_cell_count}")
            rewritten_limits.append(f"ALLOWED_EVENT_DATE_COUNT={len(allowed_event_dates)}")
            continue
        if any(text.startswith(prefix) for prefix in _FULL_INVENTORY_LIMIT_PREFIXES):
            continue
        rewritten_limits.append(text)
    payload["evidence_limits"] = rewritten_limits
    return payload


def _capability_markdown_from_payload(payload: dict[str, Any]) -> str:
    stages = payload.get("settlement_binding_stages") or []
    stage_text = ",".join(str(item) for item in stages) if stages else "(unscoped)"
    stations = payload.get("station_identities_bound") or []
    geometries = payload.get("native_unit_bucket_geometries_observed") or []
    alignment = payload.get("target_alignment") or {}
    if "allowed_expected_cell_count" in payload:
        cell_count_line = f"- allowed_expected_cell_count={payload['allowed_expected_cell_count']}"
        date_count_line = f"- allowed_event_date_count={payload['allowed_event_date_count']}"
    else:
        cell_count_line = f"- expected_cell_count={payload['expected_cell_count']}"
        date_count_line = (
            "- settlement_binding_allowed_event_date_count="
            f"{payload.get('settlement_binding_allowed_event_date_count')}"
        )
    lines = [
        "# Phase45 Stage0 Evidence Capability",
        "",
        f"- capability_class={payload['capability_class']}",
        f"- capability_label={payload['capability_label']}",
    ]
    if "accepted_event_family_count" in payload:
        lines.append(f"- accepted_event_family_count={payload['accepted_event_family_count']}")
    lines.append(cell_count_line)
    if "ecmwf_ifs_hourly_point_temperature_success_count" in payload:
        lines.append(
            "- ecmwf_ifs_hourly_point_temperature_success_count="
            f"{payload['ecmwf_ifs_hourly_point_temperature_success_count']}"
        )
    lines.extend(
        [
            f"- ensemble_members_present={payload['ensemble_members_present']}",
            f"- daily_fields_present={payload['daily_fields_present']}",
            (
                "- exact_continuous_wunderground_station_realization_present="
                f"{payload['exact_continuous_wunderground_station_realization_present']}"
            ),
            f"- settlement_label_source={payload['settlement_label_source']}",
            f"- settlement_tokens_bound={payload['settlement_tokens_bound']}",
            f"- gamma_raw_identities_bound={payload['gamma_raw_identities_bound']}",
            (
                "- held_out_settlement_labels_not_accessed="
                f"{payload['held_out_settlement_labels_not_accessed']}"
            ),
            f"- settlement_binding_stages={stage_text}",
            date_count_line,
            f"- ecmwf_raw_identities_bound={payload['ecmwf_raw_identities_bound']}",
            f"- ecmwf_pit_source_bound={payload['ecmwf_pit_source_bound']}",
            f"- ecmwf_pit_cells_verified={payload['ecmwf_pit_cells_verified']}",
            f"- parent_ecmwf_namespace={payload['parent_ecmwf_namespace']}",
            "",
            "## Market target",
            "",
            str(payload["market_target_description"]),
            "",
            "## Bound stations / geometries",
            "",
            f"- stations={','.join(str(item) for item in stations) or '(unbound)'}",
            f"- native_unit_bucket_geometries_observed={len(geometries)}",
            "",
            "## Target alignment",
            "",
            f"- input_id={alignment.get('input_id')}",
            f"- outcome_id={alignment.get('outcome_id')}",
            f"- bridge_kind={alignment.get('bridge_kind')}",
            f"- equivalence_asserted={alignment.get('equivalence_asserted')}",
            "",
            str(alignment.get("non_equivalence_statement") or ""),
            "",
            "## Evidence limits",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in (payload.get("evidence_limits") or []))
    lines.extend(["", "## Unavailable capabilities", ""])
    lines.extend(f"- {item}" for item in (payload.get("unavailable_capabilities") or []))
    lines.append("")
    text = "\n".join(lines)
    assert_text_has_no_machine_roots(text)
    return text


def _capability_markdown(report: EvidenceCapabilityReport) -> str:
    return _capability_markdown_from_payload(report.as_dict())


def write_phase45_stage0_reports(
    *,
    output_root: Path,
    parent_ecmwf_namespace: Path,
    accepted_event_family_count: int = KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
    expected_cell_count: int = KNOWN_EXPECTED_CELL_COUNT,
    ecmwf_success_count: int = KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
    verify_counts_against_namespace: bool = True,
    verify_frozen_target_binding: bool = False,
    correction_namespace: Path | None = None,
    allowed_event_dates: frozenset[str] | None = None,
) -> Phase45Stage0Artifacts:
    """Write Stage0 capability reports under ``output_root``.

    Pre-heldout safety: ``verify_frozen_target_binding=True`` requires an explicit
    nonempty ``allowed_event_dates`` scope before any settlement/Gamma binding.
    Full-corpus post-heldout audit is not offered through this public writer.

    When ``allowed_event_dates`` is set, public capability JSON/MD omit full
    freeze inventory fields (``accepted_event_family_count``,
    ``expected_cell_count``, ``ecmwf_ifs_hourly_point_temperature_success_count``)
    and their evidence-limit strings, emitting scoped allow-list counts only.
    Pre-heldout scoped output writes capability artifacts only and never emits
    ``phase45_method_contract.json`` (that immutable contract contains full
    inventory cardinality and belongs only to an explicit post-heldout package).
    """

    root = _assert_output_root_allowed(output_root)
    root.mkdir(parents=True, exist_ok=True)

    if verify_frozen_target_binding and not allowed_event_dates:
        raise ValueError(
            "refusing verify_frozen_target_binding without nonempty allowed_event_dates scope; "
            "pre-heldout Stage0 must not full-bind settlement raw"
        )

    report = audit_evidence_capability(
        parent_ecmwf_namespace=parent_ecmwf_namespace,
        accepted_event_family_count=accepted_event_family_count,
        expected_cell_count=expected_cell_count,
        ecmwf_success_count=ecmwf_success_count,
        verify_counts_against_namespace=verify_counts_against_namespace,
        verify_frozen_target_binding=verify_frozen_target_binding,
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
    )

    capability_json = root / "evidence_capability.json"
    capability_md = root / "evidence_capability.md"
    method_path = root / _METHOD_CONTRACT_FILENAME
    method_contract_json_path: Path | None

    if allowed_event_dates is not None:
        if correction_namespace is None:
            raise ValueError(
                "pre-heldout scoped capability serialization requires correction_namespace"
            )
        payload = _preheldout_capability_payload(
            report,
            allowed_event_dates=allowed_event_dates,
            allowed_expected_cell_count=_count_allowed_expected_cells(
                correction_namespace=correction_namespace,
                allowed_event_dates=allowed_event_dates,
            ),
        )
        md_text = _capability_markdown_from_payload(payload)
        # Pre-heldout scoped output: capability only; remove stale full-inventory contract.
        if method_path.exists():
            method_path.unlink()
        method_contract_json_path = None
    else:
        payload = report.as_dict()
        md_text = _capability_markdown(report)
        contract = load_prespecified_method_contract()
        method_path.write_text(serialize_method_contract(contract), encoding="utf-8")
        assert_text_has_no_machine_roots(method_path.read_text(encoding="utf-8"))
        method_contract_json_path = method_path

    _write_json(capability_json, payload)
    capability_md.write_text(md_text, encoding="utf-8")
    assert_text_has_no_machine_roots(capability_md.read_text(encoding="utf-8"))

    return Phase45Stage0Artifacts(
        output_root=root,
        evidence_capability_json_path=capability_json,
        evidence_capability_md_path=capability_md,
        method_contract_json_path=method_contract_json_path,
    )


def write_phase45_stage0_reports_from_frozen_baseline(
    *,
    output_root: Path,
    correction_namespace: Path | None = None,
) -> Phase45Stage0Artifacts:
    """Bind the immutable Phase4 freeze tuple and audit its parent ECMWF namespace.

    Pre-heldout Stage0 derives TRAIN+VALIDATION dates from expected-cell metadata
    before any settlement-label binding and never accesses held-out TEST labels.
    """

    binding = bind_frozen_baseline(correction_namespace)
    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = Path.cwd() / parent
    # Counts come from freeze-side corpus identity (corrected view families/cells)
    # plus parent ECMWF SUCCESS rows; verify ECMWF SUCCESS against parent namespace.
    view_accepted = (
        binding.correction_namespace / "corrected_audit_view" / "events" / "accepted.json"
    )
    view_cells = binding.correction_namespace / "corrected_audit_view" / "expected_cells.json"
    if view_accepted.is_file() and view_cells.is_file():
        accepted_count = len(json.loads(view_accepted.read_text(encoding="utf-8")))
        cell_count = len(json.loads(view_cells.read_text(encoding="utf-8")))
    else:
        # Fall back to known freeze counts when overlay view paths differ.
        accepted_count = KNOWN_ACCEPTED_EVENT_FAMILY_COUNT
        cell_count = KNOWN_EXPECTED_CELL_COUNT

    if accepted_count != KNOWN_ACCEPTED_EVENT_FAMILY_COUNT:
        raise ValueError(
            f"accepted family count mismatch vs known freeze evidence: {accepted_count}"
        )
    if cell_count != KNOWN_EXPECTED_CELL_COUNT:
        raise ValueError(f"cell count mismatch vs known freeze evidence: {cell_count}")

    parsed = json.loads((parent / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))
    success = sum(
        1
        for row in parsed
        if isinstance(row, dict) and str(row.get("classification") or "") == "SUCCESS"
    )
    if success != KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT:
        raise ValueError(f"ECMWF SUCCESS count mismatch vs known evidence: {success}")

    allowed_event_dates, _split = _train_validation_allowed_event_dates(
        binding.correction_namespace
    )

    return write_phase45_stage0_reports(
        output_root=output_root,
        parent_ecmwf_namespace=parent,
        accepted_event_family_count=KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
        expected_cell_count=KNOWN_EXPECTED_CELL_COUNT,
        ecmwf_success_count=KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
        verify_counts_against_namespace=True,
        verify_frozen_target_binding=True,
        correction_namespace=Path(binding.correction_namespace),
        allowed_event_dates=allowed_event_dates,
    )


# --- Phase45 C probabilization (TRAIN+VALIDATION only) -------------------------


@dataclass(frozen=True, slots=True)
class Phase45ProbabilizationArtifacts:
    output_root: Path
    baseline_freeze_file_sha256: str
    qc_json_path: Path
    validation_json_path: Path
    tables_dir: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "baseline_freeze_file_sha256": self.baseline_freeze_file_sha256,
            "probabilization_qc_json": self.qc_json_path.name,
            "probabilization_validation_json": self.validation_json_path.name,
            "tables_dir": self.tables_dir.name,
        }


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row})
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(
        buf,
        fieldnames=fieldnames,
        lineterminator="\n",
        extrasaction="raise",
    )
    if fieldnames:
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_cell(row.get(key)) for key in fieldnames})
        text = buf.getvalue()
    else:
        text = "\n"
    assert_text_has_no_machine_roots(text)
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")


def _write_table(tables: Path, name: str, payload: dict[str, Any] | list[Any]) -> None:
    if isinstance(payload, list):
        body: dict[str, Any] = {"rows": payload}
        csv_rows = [row for row in payload if isinstance(row, dict)]
    else:
        body = payload
        csv_rows = [{"key": key, "value": payload[key]} for key in sorted(payload)]
        # Prefer structured rows when present.
        if "rows" in payload and isinstance(payload["rows"], list):
            csv_rows = [row for row in payload["rows"] if isinstance(row, dict)]
        elif all(isinstance(payload[key], dict) for key in payload):
            csv_rows = []
            for key in sorted(payload):
                row = {"key": key}
                row.update(payload[key])
                csv_rows.append(row)
    _write_json(tables / f"{name}.json", body if isinstance(payload, dict) else {"rows": payload})
    _write_csv(tables / f"{name}.csv", csv_rows)


def write_phase45_probabilization_reports(
    *,
    output_root: Path,
    rows: tuple[Phase45ResearchRow, ...] | list[Phase45ResearchRow],
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    baseline_freeze_file_sha256: str,
    source_binding: dict[str, Any],
) -> Phase45ProbabilizationArtifacts:
    """Write TRAIN+VALIDATION probabilization QC/validation artifacts. No held-out."""

    root = _assert_output_root_allowed(output_root)
    root.mkdir(parents=True, exist_ok=True)
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)

    result = run_train_validation_probabilization(rows, family_snapshots=family_snapshots)
    selected = str(result["selected_candidate"])
    stages = result["stages"]
    assert isinstance(stages, dict)

    sample_counts = {
        "train_eligible": stages["train"]["eligible_row_count"],
        "train_scored": stages["train"]["scored_row_count"],
        "validation_eligible": stages["validation"]["eligible_row_count"],
        "validation_scored": stages["validation"]["scored_row_count"],
        "total_input_rows": len(tuple(rows)),
        "scored_output_rows": len(result["scored_rows"]),
    }
    coverage = {
        "train": stages["train"]["coverage"],
        "validation": stages["validation"]["coverage"],
    }
    missing_reason_counts: dict[str, int] = {}
    for scored_row in result["scored_rows"]:
        reason = scored_row.probability_missing_reason
        if reason:
            missing_reason_counts[reason] = missing_reason_counts.get(reason, 0) + 1

    qc_payload = {
        "capability_class": "C",
        "coverage": coverage,
        "forecast_probability_label": "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY",
        "held_out_test_evaluated": False,
        "missing_reason_counts": dict(sorted(missing_reason_counts.items())),
        "probability_bins": {
            "train": stages["train"]["probability_bins"],
            "validation": stages["validation"]["probability_bins"],
        },
        "sample_counts": sample_counts,
        "selected_candidate": selected,
        "source_binding": dict(source_binding),
        "stages_evaluated": ["train", "validation"],
    }

    validation_payload = {
        "candidate_scores": result["candidate_scores"],
        "held_out_disagreement_metrics": None,
        "held_out_forecast_metrics": None,
        "held_out_market_metrics": None,
        "held_out_test_evaluated": False,
        "model_family": result["model_family"],
        "no_eligible_candidate_behavior": result["no_eligible_candidate_behavior"],
        "selected_candidate": selected,
        "source_binding": dict(source_binding),
        "stages": {
            "train": {
                "brier": stages["train"]["brier"],
                "coverage": stages["train"]["coverage"],
                "ece": stages["train"]["ece"],
                "eligible_row_count": stages["train"]["eligible_row_count"],
                "log_loss": stages["train"]["log_loss"],
                "probability_bins": stages["train"]["probability_bins"],
                "scored_row_count": stages["train"]["scored_row_count"],
            },
            "validation": {
                "brier": stages["validation"]["brier"],
                "coverage": stages["validation"]["coverage"],
                "ece": stages["validation"]["ece"],
                "eligible_row_count": stages["validation"]["eligible_row_count"],
                "log_loss": stages["validation"]["log_loss"],
                "probability_bins": stages["validation"]["probability_bins"],
                "scored_row_count": stages["validation"]["scored_row_count"],
            },
        },
        "stages_evaluated": ["train", "validation"],
    }

    qc_path = root / "probabilization_qc.json"
    validation_path = root / "probabilization_validation.json"
    _write_json(qc_path, qc_payload)
    _write_json(validation_path, validation_payload)

    _write_table(tables, "sample_counts", sample_counts)
    _write_table(tables, "coverage", coverage)
    _write_table(
        tables,
        "selected_candidate",
        {"selected_candidate": selected, "candidate_scores": result["candidate_scores"]},
    )
    _write_table(tables, "train_probability_bins", stages["train"]["probability_bins"])
    _write_table(tables, "validation_probability_bins", stages["validation"]["probability_bins"])
    _write_table(
        tables,
        "train_forecast_only_metrics",
        {
            "brier": stages["train"]["brier"],
            "ece": stages["train"]["ece"],
            "log_loss": stages["train"]["log_loss"],
            "scored_row_count": stages["train"]["scored_row_count"],
        },
    )
    _write_table(
        tables,
        "validation_forecast_only_metrics",
        {
            "brier": stages["validation"]["brier"],
            "ece": stages["validation"]["ece"],
            "log_loss": stages["validation"]["log_loss"],
            "scored_row_count": stages["validation"]["scored_row_count"],
        },
    )

    return Phase45ProbabilizationArtifacts(
        output_root=root,
        baseline_freeze_file_sha256=baseline_freeze_file_sha256,
        qc_json_path=qc_path,
        validation_json_path=validation_path,
        tables_dir=tables,
    )


def write_phase45_probabilization_reports_from_frozen_baseline(
    *,
    output_root: Path,
    correction_namespace: Path | None = None,
) -> Phase45ProbabilizationArtifacts:
    corpus = build_phase45_rows_from_frozen_baseline(correction_namespace=correction_namespace)
    binding = corpus.binding.as_dict()
    return write_phase45_probabilization_reports(
        output_root=output_root,
        rows=corpus.rows,
        family_snapshots=corpus.family_snapshots,
        baseline_freeze_file_sha256=str(binding["FREEZE_FILE_SHA256"]),
        source_binding=binding,
    )


# --- Phase45 final held-out package ------------------------------------------------


@dataclass(frozen=True, slots=True)
class Phase45FinalArtifacts:
    output_root: Path
    baseline_freeze_file_sha256: str
    final_json_path: Path
    final_md_path: Path
    evidence_capability_json_path: Path
    method_contract_json_path: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "baseline_freeze_file_sha256": self.baseline_freeze_file_sha256,
            "evidence_capability_json": self.evidence_capability_json_path.name,
            "final_json": self.final_json_path.name,
            "final_md": self.final_md_path.name,
            "method_contract_json": self.method_contract_json_path.name,
        }


def build_market_map_from_phase4_rows(
    phase4_rows: Sequence[Any],
) -> dict[tuple[str, int], dict[str, Any]]:
    """Evaluation-only market join map keyed by (token_id, checkpoint_lead_hours)."""

    out: dict[tuple[str, int], dict[str, Any]] = {}
    for row in phase4_rows:
        out[(str(row.token_id), int(row.checkpoint_lead_hours))] = {
            "market_probability": row.market_probability,
            "market_probability_missing_reason": row.market_probability_missing_reason,
            "track_b_fixed_time_market_alpha": bool(row.track_b_fixed_time_market_alpha),
            "track_c_early_market_alpha_primary": bool(row.track_c_early_market_alpha_primary),
            "track_c_left_censored_cohort": bool(row.track_c_left_censored_cohort),
        }
    return out


def _final_markdown(payload: dict[str, Any]) -> str:
    conclusion = payload.get("final_conclusion") or {}
    fma = payload.get("forecast_market_analysis") or {}
    forecast = fma.get("forecast_only") or {}
    market = fma.get("market_only") or {}
    incremental = fma.get("incremental") or {}
    deltas = incremental.get("deltas") or {}
    lines = [
        "# Phase45 Final Held-Out Analysis",
        "",
        f"- held_out_test_evaluated={payload.get('held_out_test_evaluated')}",
        f"- held_out_expected_cell_count={payload.get('held_out_expected_cell_count')}",
        f"- held_out_event_date_count={payload.get('held_out_event_date_count')}",
        f"- held_out_row_count={payload.get('held_out_row_count')}",
        f"- comparable_labelled_priced_count={fma.get('comparable_labelled_priced_count')}",
        f"- selected_candidate={payload.get('selected_candidate')}",
        f"- selected_candidate_source={payload.get('selected_candidate_source')}",
        f"- model_refit_on_heldout={payload.get('model_refit_on_heldout')}",
        "",
        "## Forecast vs market (held-out comparable)",
        "",
        f"- forecast_brier={forecast.get('brier')}",
        f"- forecast_log_loss={forecast.get('log_loss')}",
        f"- forecast_ece={forecast.get('ece')}",
        f"- market_brier={market.get('brier')}",
        f"- market_log_loss={market.get('log_loss')}",
        f"- market_ece={market.get('ece')}",
        (
            "- delta_brier_market_minus_market_forecast="
            f"{deltas.get('delta_brier_market_minus_market_forecast')}"
        ),
        (
            "- delta_log_loss_market_minus_market_forecast="
            f"{deltas.get('delta_log_loss_market_minus_market_forecast')}"
        ),
        "",
        "## Final conclusion",
        "",
        f"- decision={conclusion.get('decision')}",
        f"- basis={conclusion.get('basis')}",
        f"- capability_c_caveat={conclusion.get('capability_c_caveat')}",
        f"- research_only={conclusion.get('research_only')}",
        f"- no_execution={conclusion.get('no_execution')}",
        "",
        "## Limits",
        "",
        "- MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY / grid-to-station bridge",
        "- HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
        "- no fills, PnL, or execution semantics",
        "",
    ]
    text = "\n".join(lines)
    assert_text_has_no_machine_roots(text)
    return text


def write_phase45_final_package(
    *,
    output_root: Path,
    train_validation_rows: tuple[Phase45ResearchRow, ...] | list[Phase45ResearchRow],
    heldout_rows: tuple[Phase45ResearchRow, ...] | list[Phase45ResearchRow],
    family_snapshots: dict[str, tuple[ResearchSnapshot, ...]],
    market_by_token_checkpoint: Mapping[tuple[str, int], Mapping[str, Any]],
    frozen_selected_candidate: str,
    baseline_freeze_file_sha256: str,
    source_binding: Mapping[str, Any],
    authorize_heldout_evaluation: bool = False,
    parent_ecmwf_namespace: Path | None = None,
    correction_namespace: Path | None = None,
    held_out_expected_cell_count: int | None = None,
    emit_full_capability_audit: bool = False,
) -> Phase45FinalArtifacts:
    """Write the authorized Phase45 final held-out deterministic package."""

    if not authorize_heldout_evaluation:
        raise ValueError(
            "refusing Phase45 final held-out package without authorize_heldout_evaluation=True"
        )
    root = _assert_output_root_allowed(output_root)
    root.mkdir(parents=True, exist_ok=True)
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)

    # TRAIN+VALIDATION probabilization artifacts (policy freeze evidence).
    binding_dict: dict[str, Any] = dict(source_binding)
    write_phase45_probabilization_reports(
        output_root=root,
        rows=train_validation_rows,
        family_snapshots=family_snapshots,
        baseline_freeze_file_sha256=baseline_freeze_file_sha256,
        source_binding=binding_dict,
    )

    analysis = evaluate_phase45_final_analysis(
        train_validation_rows=train_validation_rows,
        heldout_rows=heldout_rows,
        family_snapshots=family_snapshots,
        market_by_token_checkpoint=market_by_token_checkpoint,
        frozen_selected_candidate=frozen_selected_candidate,
    ).as_dict()
    analysis["held_out_expected_cell_count"] = held_out_expected_cell_count
    analysis["source_binding"] = binding_dict

    # Refresh validation artifact held-out fields now that evaluation is authorized.
    validation_path = root / "probabilization_validation.json"
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    fma = analysis["forecast_market_analysis"]
    validation["held_out_test_evaluated"] = True
    validation["held_out_forecast_metrics"] = fma["forecast_only"]
    validation["held_out_market_metrics"] = fma["market_only"]
    validation["held_out_disagreement_metrics"] = fma["disagreement"]
    validation["selected_candidate"] = frozen_selected_candidate
    validation["stages_evaluated"] = ["train", "validation", "test"]
    _write_json(validation_path, validation)

    qc_path = root / "probabilization_qc.json"
    qc = json.loads(qc_path.read_text(encoding="utf-8"))
    qc["held_out_test_evaluated"] = True
    qc["selected_candidate"] = frozen_selected_candidate
    qc["stages_evaluated"] = ["train", "validation", "test"]
    _write_json(qc_path, qc)

    # Method contract emission is allowed in the final package.
    contract = load_prespecified_method_contract()
    method_path = root / _METHOD_CONTRACT_FILENAME
    method_path.write_text(serialize_method_contract(contract), encoding="utf-8")
    assert_text_has_no_machine_roots(method_path.read_text(encoding="utf-8"))

    # Full evidence capability audit for final package when parent namespace provided.
    capability_json = root / "evidence_capability.json"
    capability_md = root / "evidence_capability.md"
    if emit_full_capability_audit and parent_ecmwf_namespace is not None:
        if correction_namespace is None:
            raise ValueError("full capability audit requires correction_namespace")
        split = _chronological_split_for_final(correction_namespace)
        all_dates = (
            frozenset(split.exploratory) | frozenset(split.validation) | frozenset(split.test)
        )
        report = audit_evidence_capability(
            parent_ecmwf_namespace=parent_ecmwf_namespace,
            accepted_event_family_count=KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
            expected_cell_count=KNOWN_EXPECTED_CELL_COUNT,
            ecmwf_success_count=KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
            verify_counts_against_namespace=True,
            verify_frozen_target_binding=True,
            correction_namespace=correction_namespace,
            allowed_event_dates=all_dates,
        )
        capability = report.as_dict()
        # Final authorized package: held-out labels were accessed under explicit auth.
        capability["held_out_settlement_labels_not_accessed"] = False
        capability["settlement_binding_stages"] = ["train", "validation", "test"]
        capability["settlement_binding_allowed_event_date_count"] = len(all_dates)
        _write_json(capability_json, capability)
        capability_md.write_text(_capability_markdown_from_payload(capability), encoding="utf-8")
        assert_text_has_no_machine_roots(capability_md.read_text(encoding="utf-8"))
    else:
        # Synthetic / unit-test path: minimal capability stub without freezing mutations.
        stub = {
            "capability_class": "C",
            "capability_label": "BUCKET_OUTCOME_CALIBRATION_ONLY",
            "held_out_settlement_labels_not_accessed": False,
            "settlement_binding_stages": ["train", "validation", "test"],
            "evidence_limits": ["SYNTHETIC_FINAL_PACKAGE_CAPABILITY_STUB"],
            "unavailable_capabilities": [],
            "market_target_description": "synthetic",
            "ensemble_members_present": False,
            "daily_fields_present": False,
            "exact_continuous_wunderground_station_realization_present": False,
            "settlement_label_source": "synthetic",
            "settlement_tokens_bound": 0,
            "gamma_raw_identities_bound": 0,
            "ecmwf_raw_identities_bound": 0,
            "ecmwf_pit_source_bound": False,
            "ecmwf_pit_cells_verified": 0,
            "parent_ecmwf_namespace": "synthetic",
            "station_identities_bound": [],
            "native_unit_bucket_geometries_observed": [],
            "target_alignment": load_prespecified_method_contract().target_alignment.as_dict(),
            "accepted_event_family_count": KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
            "expected_cell_count": KNOWN_EXPECTED_CELL_COUNT,
            "ecmwf_ifs_hourly_point_temperature_success_count": (
                KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT
            ),
        }
        _write_json(capability_json, stub)
        capability_md.write_text(_capability_markdown_from_payload(stub), encoding="utf-8")

    _write_json(root / "forecast_market_analysis.json", analysis["forecast_market_analysis"])
    _write_json(root / "timing_analysis.json", analysis["timing_analysis"])
    _write_json(root / "robustness.json", analysis["robustness"])
    _write_json(
        root / "hypothesis_inventory.json",
        {"hypotheses": analysis["hypothesis_inventory"]},
    )

    final_path = root / "phase45_final.json"
    final_md_path = root / "phase45_final.md"
    _write_json(final_path, analysis)
    final_md_path.write_text(_final_markdown(analysis), encoding="utf-8")
    assert_text_has_no_machine_roots(final_md_path.read_text(encoding="utf-8"))

    _write_table(
        tables,
        "heldout_forecast_only_metrics",
        {
            "brier": fma["forecast_only"]["brier"],
            "ece": fma["forecast_only"]["ece"],
            "log_loss": fma["forecast_only"]["log_loss"],
            "sample_count": fma["forecast_only"]["sample_count"],
        },
    )
    _write_table(
        tables,
        "heldout_market_only_metrics",
        {
            "brier": fma["market_only"]["brier"],
            "ece": fma["market_only"]["ece"],
            "log_loss": fma["market_only"]["log_loss"],
            "sample_count": fma["market_only"]["sample_count"],
        },
    )
    _write_table(
        tables,
        "heldout_incremental_deltas",
        fma["incremental"]["deltas"],
    )
    _write_table(
        tables,
        "heldout_disagreement_signed_bins",
        fma["disagreement"]["outcome_rate_by_signed_bin"],
    )
    _write_table(
        tables,
        "final_conclusion",
        {
            "decision": analysis["final_conclusion"]["decision"],
            "basis": analysis["final_conclusion"]["basis"],
            "research_only": analysis["final_conclusion"]["research_only"],
            "no_execution": analysis["final_conclusion"]["no_execution"],
        },
    )
    _write_table(
        tables,
        "hypothesis_inventory",
        {"hypotheses": analysis["hypothesis_inventory"]},
    )

    return Phase45FinalArtifacts(
        output_root=root,
        baseline_freeze_file_sha256=baseline_freeze_file_sha256,
        final_json_path=final_path,
        final_md_path=final_md_path,
        evidence_capability_json_path=capability_json,
        method_contract_json_path=method_path,
    )


def write_phase45_final_package_from_frozen_baseline(
    *,
    output_root: Path,
    correction_namespace: Path | None = None,
    authorize_heldout_evaluation: bool = False,
) -> Phase45FinalArtifacts:
    """Authorized real-freeze final package: TRAIN fit, frozen city policy, TEST eval."""

    if not authorize_heldout_evaluation:
        raise ValueError(
            "refusing Phase45 final held-out package without authorize_heldout_evaluation=True"
        )

    from weather_alpha.phase4.corpus import load_frozen_research_corpus
    from weather_alpha.phase45.rows import (
        build_phase45_heldout_rows_from_frozen_baseline,
        build_phase45_rows_from_frozen_baseline,
    )
    from weather_alpha.phase45.validation import (
        evaluate_candidates_on_validation,
        fit_train_model,
        select_and_freeze_policy,
    )

    train_val = build_phase45_rows_from_frozen_baseline(correction_namespace=correction_namespace)
    heldout = build_phase45_heldout_rows_from_frozen_baseline(
        correction_namespace=correction_namespace,
        authorize_heldout_evaluation=True,
    )
    # Freeze selected policy from TRAIN+VALIDATION only (must remain city from prior pass).
    model = fit_train_model(train_val.rows, family_snapshots=train_val.family_snapshots)
    scores = evaluate_candidates_on_validation(
        model, train_val.rows, family_snapshots=train_val.family_snapshots
    )
    selected = select_and_freeze_policy(scores)
    if selected != "city":
        raise ValueError(
            f"frozen TRAIN+VALIDATION selected policy expected 'city', got {selected!r}"
        )

    # Market join: load Phase4 rows for train+val+test dates (evaluation only).
    all_dates = frozenset(row.event_date for row in train_val.rows) | frozenset(
        row.event_date for row in heldout.rows
    )
    phase4 = load_frozen_research_corpus(
        correction_namespace=correction_namespace,
        allowed_event_dates=all_dates,
    )
    market_map = build_market_map_from_phase4_rows(phase4.rows)

    # Merge family snapshots (train/val + heldout) for prediction geometry.
    family_snapshots = dict(train_val.family_snapshots)
    for family_id, snaps in heldout.family_snapshots.items():
        family_snapshots.setdefault(family_id, snaps)

    binding = train_val.binding.as_dict()
    parent = Path(train_val.binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = Path.cwd() / parent

    return write_phase45_final_package(
        output_root=output_root,
        train_validation_rows=train_val.rows,
        heldout_rows=heldout.rows,
        family_snapshots=family_snapshots,
        market_by_token_checkpoint=market_map,
        frozen_selected_candidate=selected,
        baseline_freeze_file_sha256=str(binding["FREEZE_FILE_SHA256"]),
        source_binding=binding,
        authorize_heldout_evaluation=True,
        parent_ecmwf_namespace=parent,
        correction_namespace=Path(train_val.binding.correction_namespace),
        held_out_expected_cell_count=heldout.expected_test_cell_count,
        emit_full_capability_audit=True,
    )
