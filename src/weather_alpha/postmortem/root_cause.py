"""Deterministic root-cause matrix A-L from postmortem diagnostic artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from weather_alpha.postmortem.constants import (
    H4_TARGET_DELTA_BRIER,
    PHASE45_FINAL_JSON_SHA256,
)
from weather_alpha.postmortem.h5_synthesis import (
    FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT,
    SCIENTIFIC_PROTOCOL_NOTE_OVERLAY,
)

ROOT_CAUSE_IDS = tuple("ABCDEFGHIJKL")
ROOT_CAUSE_TAXONOMY: dict[str, str] = {
    "A": "idea itself",
    "B": "forecast data gap",
    "C": "grid→station mismatch",
    "D": "probabilization",
    "E": "market incorporation",
    "F": "timing resolution",
    "G": "statistical power",
    "H": "class imbalance/universe",
    "I": "price evidence",
    "J": "settlement semantics",
    "K": "implementation quality",
    "L": "hypothetical stronger trader",
}
ROOT_CAUSE_CLASSIFICATIONS = frozenset(
    {"SUPPORTED", "PLAUSIBLE", "PLAUSIBLE_BUT_NOT_ESTABLISHED", "DISFAVORED", "NOT_TESTED"}
)

__all__ = [
    "ROOT_CAUSE_CLASSIFICATIONS",
    "ROOT_CAUSE_IDS",
    "ROOT_CAUSE_TAXONOMY",
    "assert_citation_resolves",
    "build_root_cause_matrix",
    "build_root_cause_ranking",
    "resolve_json_pointer",
]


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


def resolve_json_pointer(payload: Any, pointer: str) -> Any:
    if not pointer.startswith("/"):
        raise ValueError(f"json pointer must start with /: {pointer!r}")
    current: Any = payload
    for part in pointer.lstrip("/").split("/"):
        if isinstance(current, list):
            if not part.isdigit():
                raise ValueError(f"expected numeric index in list at {part!r}")
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise ValueError(f"cannot traverse {type(current)!r} at {part!r}")
    return current


def assert_citation_resolves(
    citation: dict[str, str],
    *,
    repo_root: Path | None = None,
) -> None:
    root = repo_root or Path(".")
    path = root / citation["artifact_path"]
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    resolved = resolve_json_pointer(payload, citation["json_pointer"])
    if str(resolved) != citation["field"]:
        raise AssertionError(
            f"{citation['artifact_path']}{citation['json_pointer']} -> {resolved!r}, "
            f"expected field {citation['field']!r}"
        )


def _load_phase45_final(report_root: Path) -> dict[str, Any]:
    path = report_root.parent / "phase45" / "phase45_final.json"
    if not path.is_file():
        path = Path("reports/phase45/phase45_final.json")
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def _load_evidence_capability(report_root: Path) -> dict[str, Any]:
    path = report_root.parent / "phase45" / "evidence_capability.json"
    if not path.is_file():
        path = Path("reports/phase45/evidence_capability.json")
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def _point_delta_negative(h4: dict[str, Any]) -> bool:
    deltas = h4.get("heldout_deltas_from_canonical_final_logic") or {}
    text = deltas.get(H4_TARGET_DELTA_BRIER)
    if text is None:
        return False
    return float(text) < 0.0


def build_root_cause_matrix(
    *,
    report_root: Path,
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    h1 = diagnostics["h1"]
    h2 = diagnostics["h2"]
    h3 = diagnostics["h3"]
    h4 = diagnostics["h4"]
    phase45 = _load_phase45_final(report_root)
    capability = _load_evidence_capability(report_root)
    robustness = phase45.get("robustness") or {}
    missing_price = robustness.get("missing_price_conditional") or {}
    brier_ci = ((h4.get("metrics") or {}).get(H4_TARGET_DELTA_BRIER) or {}).get(
        "bootstrap_ci"
    ) or {}
    ci_high = brier_ci.get("ci_high")
    ci_high_float = float(ci_high) if ci_high is not None else None
    practical = float(h4.get("practical_threshold") or "0.005")
    point_negative = _point_delta_negative(h4)
    if point_negative and ci_high_float is not None and ci_high_float > practical:
        cause_a_class = "PLAUSIBLE"
        cause_a_rationale = (
            "Point delta is negative, but bootstrap CI upper exceeds the practical "
            "threshold; uncertainty remains, not a positive finding."
        )
    elif point_negative:
        cause_a_class = "SUPPORTED"
        cause_a_rationale = (
            "Held-out point incremental Brier delta is negative under the frozen "
            "orientation; this is not a positive finding."
        )
    else:
        cause_a_class = "DISFAVORED"
        cause_a_rationale = "Held-out point delta is not negative on comparable rows."

    causes: dict[str, dict[str, Any]] = {
        "A": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["A"],
            "statement": (
                "Held-out point incremental Brier delta is negative under the frozen "
                "market-only minus market+forecast orientation."
            ),
            "classification": cause_a_class,
            "classification_rationale": cause_a_rationale,
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/heldout_deltas_from_canonical_final_logic/"
                    "delta_brier_market_minus_market_forecast",
                    field=str(
                        (h4.get("heldout_deltas_from_canonical_final_logic") or {}).get(
                            H4_TARGET_DELTA_BRIER
                        )
                    ),
                )
            ],
        },
        "B": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["B"],
            "statement": (
                "Native ECMWF ensemble member spread as a forecast probability input is "
                "an untested project gap in local evidence."
            ),
            "classification": "NOT_TESTED",
            "classification_rationale": (
                "H3 feasibility_status is NOT_FEASIBLE: immutable native ensemble member "
                "payloads and raw byte digest mapping are unavailable locally; no uplift "
                "claim is made."
            ),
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
        "C": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["C"],
            "statement": (
                "Capability class C grid-to-station bucket bridge and observed native "
                "bucket geometries constrain forecast probability construction."
            ),
            "classification": "PLAUSIBLE",
            "classification_rationale": (
                "Evidence states capability_class C and bucket calibration bridge only; "
                "no stronger class-mix causal claim is made."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/phase45/evidence_capability.json",
                    json_pointer="/capability_class",
                    field=str(capability.get("capability_class")),
                ),
                _citation(
                    artifact_path="reports/phase45/evidence_capability.json",
                    json_pointer="/capability_label",
                    field=str(capability.get("capability_label")),
                ),
            ],
        },
        "D": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["D"],
            "statement": (
                "Accepted deterministic ECMWF grid-to-bucket ordinal probabilization is "
                "calibration-bridge only; native ensemble spread probabilization is "
                "unavailable locally."
            ),
            "classification": "PLAUSIBLE",
            "classification_rationale": (
                "Evidence capability_label is BUCKET_OUTCOME_CALIBRATION_ONLY with "
                "ensemble_members_present=false; no native ECMWF bucket probability is "
                "available."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/phase45/evidence_capability.json",
                    json_pointer="/capability_label",
                    field=str(capability.get("capability_label")),
                ),
                _citation(
                    artifact_path="reports/phase45/evidence_capability.json",
                    json_pointer="/ensemble_members_present",
                    field=str(capability.get("ensemble_members_present")),
                ),
            ],
        },
        "E": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["E"],
            "statement": (
                "Descriptive post-decision repricing toward forecast disagreement is absent "
                "across prespecified horizons."
            ),
            "classification": "SUPPORTED",
            "classification_rationale": (
                "H2 supported=false with zero supported_horizons under corrected "
                "descriptive-only CLOB overlay."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/market_repricing.json",
                    json_pointer="/supported",
                    field=str(h2.get("supported")),
                ),
                _citation(
                    artifact_path="reports/postmortem/market_repricing.json",
                    json_pointer="/supported_horizons",
                    field=str(h2.get("supported_horizons")),
                ),
            ],
        },
        "F": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["F"],
            "statement": (
                "Whether market prices already incorporate available forecast information "
                "at decision time is an untested project gap."
            ),
            "classification": "PLAUSIBLE_BUT_NOT_ESTABLISHED",
            "classification_rationale": (
                "H2 corrected descriptive overlay finds no supported repricing horizons; "
                "this does not establish or refute pre-decision information incorporation."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/market_repricing.json",
                    json_pointer="/supported",
                    field=str(h2.get("supported")),
                ),
                _citation(
                    artifact_path="reports/postmortem/market_repricing.json",
                    json_pointer="/clob_overlay",
                    field=str(h2.get("clob_overlay")),
                ),
            ],
        },
        "G": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["G"],
            "statement": (
                "Clustered bootstrap uncertainty spans the practical threshold while the "
                "point estimate remains negative."
            ),
            "classification": "PLAUSIBLE",
            "classification_rationale": (
                "H4 power_category is POSITIVE_EDGE_PLAUSIBLE because CI upper exceeds "
                "0.005, but this is not a positive finding given the negative point."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/power_category",
                    field=str(h4.get("power_category")),
                ),
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer=(
                        "/metrics/delta_brier_market_minus_market_forecast/bootstrap_ci/ci_high"
                    ),
                    field=str(ci_high),
                ),
            ],
        },
        "H": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["H"],
            "statement": (
                "Finite held-out population size (event-family clusters and comparable rows) "
                "limits precision of incremental estimates."
            ),
            "classification": "PLAUSIBLE",
            "classification_rationale": (
                "Prespecified held-out scope reports 90 event-family clusters and 436 "
                "comparable labelled-priced rows with 2000 bootstrap replications."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/event_family_cluster_count",
                    field=str(h4.get("event_family_cluster_count")),
                ),
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/bootstrap/replications",
                    field=str((h4.get("bootstrap") or {}).get("replications")),
                ),
            ],
        },
        "I": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["I"],
            "statement": (
                "CLOB price missingness and resolution reduce the held-out comparable "
                "labelled-priced sample relative to test feature rows."
            ),
            "classification": "SUPPORTED",
            "classification_rationale": (
                "Phase45 robustness missing_price_conditional sample_count documents "
                "134 excluded rows; 436 comparable rows remain on held-out test scope."
            ),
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
        "J": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["J"],
            "statement": (
                "Residual station settlement target uncertainty limits endpoint "
                "establishment from frozen local evidence."
            ),
            "classification": "NOT_TESTED",
            "classification_rationale": (
                "H1 endpoint_status is NOT_ESTABLISHED; continuous station realization "
                "is unavailable locally without an additive source protocol."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/forecast_target_quality.json",
                    json_pointer="/endpoint_status",
                    field=str(h1.get("endpoint_status")),
                ),
                _citation(
                    artifact_path="reports/postmortem/forecast_target_quality.json",
                    json_pointer="/continuous_station_realization_unavailable_locally",
                    field=str(h1.get("continuous_station_realization_unavailable_locally")),
                ),
            ],
        },
        "K": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["K"],
            "statement": (
                "Implementation or numerical methodology defects masked or blocked prior "
                "H4 power classification."
            ),
            "classification": "DISFAVORED",
            "classification_rationale": (
                "H4 status is COMPLETE with float64 JSON exact match to pinned Phase45 "
                "artifact; Decimal mismatch is diagnostic-only."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/status",
                    field=str(h4.get("status")),
                ),
                _citation(
                    artifact_path="reports/postmortem/statistical_power.json",
                    json_pointer="/representation_contract/float64_json_exact_match",
                    field=str(
                        (h4.get("representation_contract") or {}).get("float64_json_exact_match")
                    ),
                ),
            ],
        },
        "L": {
            "taxonomy": ROOT_CAUSE_TAXONOMY["L"],
            "statement": (
                "Hypothetical competitor data, station, or execution capabilities are "
                "untested project gaps; no competitor facts are asserted locally."
            ),
            "classification": "NOT_TESTED",
            "classification_rationale": (
                "No competitor artifacts exist in the repository; documented local gaps "
                "are not evidence about any specific competitor capability."
            ),
            "citations": [
                _citation(
                    artifact_path="reports/postmortem/forecast_target_quality.json",
                    json_pointer="/new_collection",
                    field=str(h1.get("new_collection")),
                ),
                _citation(
                    artifact_path="reports/postmortem/ensemble_pilot.json",
                    json_pointer="/pilot/qualified_local_candidate_count",
                    field=str((h3.get("pilot") or {}).get("qualified_local_candidate_count")),
                ),
            ],
        },
    }

    for cause_id in ROOT_CAUSE_IDS:
        if causes[cause_id]["classification"] not in ROOT_CAUSE_CLASSIFICATIONS:
            raise ValueError(f"invalid classification for cause {cause_id}")

    decision = diagnostics.get("decision") or {}
    payload: dict[str, Any] = {
        "cause_ids": list(ROOT_CAUSE_IDS),
        "causes": causes,
        "phase45_final_json_sha256": PHASE45_FINAL_JSON_SHA256,
        "taxonomy": dict(ROOT_CAUSE_TAXONOMY),
    }
    if (
        decision.get("frozen_decision_contract_status")
        == FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT
    ):
        payload["SCIENTIFIC_PROTOCOL_NOTE"] = SCIENTIFIC_PROTOCOL_NOTE_OVERLAY
    return payload


def build_root_cause_ranking(*, matrix: dict[str, Any]) -> dict[str, Any]:
    strength_order = {
        "SUPPORTED": 0,
        "PLAUSIBLE": 1,
        "PLAUSIBLE_BUT_NOT_ESTABLISHED": 2,
        "NOT_TESTED": 3,
        "DISFAVORED": 4,
    }
    research_value = {
        "A": "MEDIUM",
        "B": "HIGH",
        "C": "LOW",
        "D": "HIGH",
        "E": "MEDIUM",
        "F": "MEDIUM",
        "G": "MEDIUM",
        "H": "LOW",
        "I": "MEDIUM",
        "J": "HIGH",
        "K": "LOW",
        "L": "LOW",
    }
    resolve_test = {
        "A": "Predeclared held-out replication under unchanged Phase45 comparator.",
        "B": (
            "Committed additive native ensemble member protocol with immutable raw-byte "
            "provenance sufficient for fixed H3 pilot."
        ),
        "C": "Capability upgrade only under accepted additive source protocol.",
        "D": "Stronger probabilization protocol under accepted additive source authorization.",
        "E": "Repeat H2 on expanded corrected CLOB history if authorized.",
        "F": "Extended descriptive repricing study with unchanged PIT overlay.",
        "G": "Independent replication with unchanged prespecified bootstrap contract.",
        "H": "Larger accepted event-family population under unchanged split policy.",
        "I": "Price-resolution protocol improving pre-decision CLOB coverage on held-out rows.",
        "J": (
            "Separately approved continuous-station settlement source protocol with "
            "immutable provenance."
        ),
        "K": "None required; defect repaired and verified by H4 COMPLETE status.",
        "L": "Not testable from local repository evidence.",
    }
    confidence = {
        "SUPPORTED": "HIGH",
        "PLAUSIBLE": "MEDIUM",
        "PLAUSIBLE_BUT_NOT_ESTABLISHED": "LOW",
        "DISFAVORED": "HIGH",
        "NOT_TESTED": "LOW",
    }
    ranked = sorted(
        matrix["causes"].items(),
        key=lambda item: (strength_order[item[1]["classification"]], item[0]),
    )
    rows: list[dict[str, Any]] = []
    for index, (cause_id, entry) in enumerate(ranked, start=1):
        rows.append(
            {
                "cause_id": cause_id,
                "taxonomy": entry["taxonomy"],
                "classification": entry["classification"],
                "confidence": confidence[entry["classification"]],
                "evidence_strength": entry["classification"],
                "rank": index,
                "research_value": research_value[cause_id],
                "resolve_test": resolve_test[cause_id],
                "why": entry["classification_rationale"],
            }
        )
    return {"ranked_causes": rows}
