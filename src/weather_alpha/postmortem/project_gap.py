"""Project gap analysis from frozen postmortem and Phase45 evidence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

__all__ = ["build_project_gap_analysis"]


def _citation(
    *,
    artifact_path: str,
    json_pointer: str,
    field: str,
) -> dict[str, str]:
    return {
        "artifact_path": artifact_path,
        "field": field,
        "json_pointer": json_pointer,
    }


def _load_json(path: Path) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def build_project_gap_analysis(
    *,
    report_root: Path,
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    h1 = diagnostics["h1"]
    h3 = diagnostics["h3"]
    h4 = diagnostics["h4"]
    phase45_path = Path("reports/phase45/phase45_final.json")
    capability_path = Path("reports/phase45/evidence_capability.json")
    phase45 = _load_json(phase45_path)
    capability = _load_json(capability_path)
    robustness = phase45.get("robustness") or {}
    missing_price = robustness.get("missing_price_conditional") or {}

    gaps = [
        {
            "gap_id": "continuous_station_realization",
            "root_cause_id": "J",
            "category": "data",
            "description": (
                "Exact continuous Wunderground station daily highest temperature is "
                "unavailable in the frozen local corpus."
            ),
            "local_status": "ABSENT",
            "hypothesis_blocked": "H1",
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/forecast_target_quality.json",
                    json_pointer="/endpoint_status",
                    field=str(h1.get("endpoint_status")),
                ),
                _citation(
                    artifact_path="reports/phase45/evidence_capability.json",
                    json_pointer="/exact_continuous_wunderground_station_realization_present",
                    field=str(
                        capability.get("exact_continuous_wunderground_station_realization_present")
                    ),
                ),
            ],
        },
        {
            "gap_id": "native_ensemble_member_payloads",
            "root_cause_id": "B",
            "category": "data",
            "description": (
                "Immutable native ECMWF ensemble historical member payloads with raw-byte "
                "digest mapping are unavailable for the fixed H3 pilot."
            ),
            "local_status": "ABSENT",
            "hypothesis_blocked": "H3",
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/ensemble_pilot.json",
                    json_pointer="/pilot/feasibility_status",
                    field=str((h3.get("pilot") or {}).get("feasibility_status")),
                ),
                _citation(
                    artifact_path="reports/postmortem/ensemble_pilot.json",
                    json_pointer="/pilot/feasibility_reason",
                    field=str((h3.get("pilot") or {}).get("feasibility_reason")),
                ),
            ],
        },
        {
            "gap_id": "pre_decision_clob_price_coverage",
            "root_cause_id": "I",
            "category": "data",
            "description": (
                "Held-out rows lack comparable labelled-priced coverage when pre-decision "
                "CLOB prices are missing."
            ),
            "local_status": "PARTIAL",
            "hypothesis_blocked": "H4",
            "citations": [
                _citation(
                    artifact_path="reports/phase45/phase45_final.json",
                    json_pointer="/robustness/missing_price_conditional/sample_count",
                    field=str(missing_price.get("sample_count")),
                ),
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/comparable_labelled_priced_count",
                    field=str(h4.get("comparable_labelled_priced_count")),
                ),
            ],
        },
        {
            "gap_id": "descriptive_repricing_signal",
            "root_cause_id": "E",
            "category": "analysis",
            "description": (
                "Corrected descriptive CLOB repricing toward forecast disagreement is "
                "absent across prespecified horizons."
            ),
            "local_status": "ABSENT",
            "hypothesis_blocked": "H2",
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/market_repricing.json",
                    json_pointer="/supported",
                    field=str(diagnostics["h2"].get("supported")),
                )
            ],
        },
        {
            "gap_id": "committed_additive_source_protocol",
            "category": "authorization",
            "description": (
                "No committed additive source protocol exists in-repo for ensemble members "
                "or continuous-station endpoints sufficient to authorize the next experiment."
            ),
            "local_status": "ABSENT",
            "hypothesis_blocked": "decision",
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/forecast_target_quality.json",
                    json_pointer="/requires_additive_source_protocol",
                    field=str(h1.get("requires_additive_source_protocol")),
                ),
                _citation(
                    artifact_path="reports/postmortem/postmortem_decision.json",
                    json_pointer="/credible_authorized_path_established",
                    field=str(diagnostics["decision"].get("credible_authorized_path_established")),
                ),
            ],
        },
        {
            "gap_id": "heldout_test_row_to_comparable_conversion",
            "root_cause_id": "H",
            "category": "population",
            "description": (
                "570 test feature rows materialize to 436 held-out comparable score rows."
            ),
            "local_status": "DOCUMENTED",
            "hypothesis_blocked": "H4",
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/snapshots/snapshot_materialization_report.json",
                    json_pointer="/stages_completed/0/test_feature_row_count",
                    field="570",
                ),
                _citation(
                    artifact_path="reports/postmortem/snapshots/snapshot_materialization_report.json",
                    json_pointer="/stages_completed/5/heldout_score_row_count",
                    field="436",
                ),
            ],
        },
    ]

    return {
        "gaps": gaps,
        "hypothetical_competitor_advantage": {
            "statement": (
                "Documented local data gaps are not evidence about any specific competitor "
                "capability; no competitor facts are asserted."
            ),
            "classification": "NOT_TESTED",
        },
        "implementation_defects": {
            "statement": (
                "Prior H4 float64-vs-Decimal reproduction conflict was repaired; current "
                "residual limits are scientific and data-bound, not numerical-protocol "
                "blocking."
            ),
            "classification": "REPAIRED",
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/status",
                    field=str(h4.get("status")),
                )
            ],
        },
    }
