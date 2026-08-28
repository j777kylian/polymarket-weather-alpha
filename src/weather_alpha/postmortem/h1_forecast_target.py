"""H1: forecast target quality from authoritative Phase45 evidence only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from weather_alpha.phase45.capability_audit import audit_evidence_capability
from weather_alpha.postmortem.method_contract import load_prespecified_method_contract


def evaluate_h1_forecast_target_quality(
    *,
    capability_payload: dict[str, Any],
    method_contract: dict[str, Any] | None = None,
) -> dict[str, Any]:
    contract = method_contract or load_prespecified_method_contract().as_dict()
    settlement = contract.get("settlement_target") or {}
    continuous_unavailable = not capability_payload.get(
        "exact_continuous_wunderground_station_realization_present", False
    )
    return {
        "continuous_station_target": settlement.get(
            "continuous_station_target", "UNAVAILABLE_LOCALLY"
        ),
        "endpoint_status": "NOT_ESTABLISHED",
        "evidence_source": "PHASE45_AUTHORITATIVE_EVIDENCE_CAPABILITY",
        "exact_continuous_wunderground_station_realization_present": capability_payload.get(
            "exact_continuous_wunderground_station_realization_present"
        ),
        "h1_decision_input": False,
        "metrics_invented": False,
        "new_collection": False,
        "requires_additive_source_protocol": True,
        "statement": settlement.get("statement"),
        "status": "NOT_ESTABLISHED",
        "continuous_station_realization_unavailable_locally": continuous_unavailable,
    }


def load_authoritative_phase45_capability(
    *,
    parent_ecmwf_namespace: Path,
    correction_namespace: Path,
    allowed_event_dates: frozenset[str],
) -> dict[str, Any]:
    from weather_alpha.phase45.capability_audit import (
        KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
        KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
        KNOWN_EXPECTED_CELL_COUNT,
    )

    report = audit_evidence_capability(
        parent_ecmwf_namespace=parent_ecmwf_namespace,
        accepted_event_family_count=KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
        expected_cell_count=KNOWN_EXPECTED_CELL_COUNT,
        ecmwf_success_count=KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
        verify_counts_against_namespace=True,
        verify_frozen_target_binding=True,
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
    )
    return report.as_dict()
