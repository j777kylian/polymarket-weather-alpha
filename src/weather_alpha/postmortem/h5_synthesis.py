"""H5: postmortem synthesis and decision."""

from __future__ import annotations

from typing import Any

from weather_alpha.postmortem.method_contract import load_prespecified_method_contract

RE_OPEN_EVIDENCE = (
    (
        "A committed additive source protocol with immutable native ensemble historical "
        "member payloads AND source provenance sufficient for the fixed H3 pilot."
    ),
    (
        "A separately approved continuous-station and/or price-resolution protocol with "
        "immutable provenance sufficient for endpoint and coverage closure."
    ),
)

FROZEN_DECISION_CONTRACT_STATUS_ALIGNED = "ALIGNED_WITH_PRESPECIFIED_METHOD_CONTRACT"
FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT = "CONFLICT_WITH_AUTHORIZED_POST_CONTRACT_OVERLAY"
SCIENTIFIC_PROTOCOL_NOTE_OVERLAY = (
    "SCIENTIFIC_PROTOCOL_NOTE: The final PAUSE is an authorized post-contract "
    "governance overlay and not an inference from the frozen decision rule; "
    "the mechanical frozen contract output is CONTINUE_WEATHER."
)

__all__ = [
    "FROZEN_DECISION_CONTRACT_STATUS_ALIGNED",
    "FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT",
    "RE_OPEN_EVIDENCE",
    "SCIENTIFIC_PROTOCOL_NOTE_OVERLAY",
    "build_hypothesis_inventory",
    "decide_postmortem",
]


def build_hypothesis_inventory(
    *,
    h1: dict[str, Any],
    h2: dict[str, Any],
    h3: dict[str, Any],
    h4: dict[str, Any],
) -> dict[str, Any]:
    contract = load_prespecified_method_contract()
    items = []
    for key, spec in contract.hypotheses.items():
        status = "NOT_EVALUATED"
        detail: dict[str, Any] = {}
        if key == "H1":
            status = h1.get("status", "NOT_ESTABLISHED")
            detail = {
                "continuous_station_realization_unavailable_locally": h1.get(
                    "continuous_station_realization_unavailable_locally"
                ),
                "endpoint_status": h1.get("endpoint_status"),
            }
        elif key == "H2":
            status = "SUPPORTED" if h2.get("supported") else "NOT_SUPPORTED"
            detail = {
                "supported_horizons": h2.get("supported_horizons"),
                "consistent_direction": h2.get("consistent_direction_across_supported_horizons"),
            }
        elif key == "H3":
            pilot = h3.get("pilot") or {}
            status = pilot.get("feasibility_status", "NOT_FEASIBLE")
            detail = {
                "qualified_local_candidate_count": pilot.get("qualified_local_candidate_count"),
                "upgrade_strong": h3.get("upgrade_strong"),
                "upgrade_modest": h3.get("upgrade_modest"),
            }
        elif key == "H4":
            status = h4.get("status", h4.get("power_category", "UNAVAILABLE"))
            detail = {
                "delta_brier": (h4.get("heldout_deltas_from_canonical_final_logic") or {}).get(
                    "delta_brier_market_minus_market_forecast"
                ),
                "power_category": h4.get("power_category"),
            }
        items.append(
            {
                "hypothesis_id": key,
                "prespecified_statement": spec.get("statement"),
                "status": status,
                "detail": detail,
            }
        )
    return {"hypotheses": items}


def _prespecified_contract_decision(
    *,
    h2: dict[str, Any],
    h3: dict[str, Any],
    h4: dict[str, Any],
) -> tuple[str, list[str]]:
    h2_supported = bool(h2.get("supported"))
    h3_upgrade = bool(h3.get("strong_or_modest"))
    h4_category = str(h4.get("power_category") or "UNAVAILABLE")
    h4_continue = h4_category in {"INCONCLUSIVE", "POSITIVE_EDGE_PLAUSIBLE"}
    continue_reasons: list[str] = []
    if h2_supported:
        continue_reasons.append("h2_supported")
    if h3_upgrade:
        continue_reasons.append("h3_ensemble_upgrade_strong_or_modest")
    if h4_continue:
        continue_reasons.append("h4_power_inconclusive_or_positive_edge_plausible")
    if continue_reasons:
        return "CONTINUE_WEATHER", continue_reasons
    return "PAUSE_WEATHER", []


def _credible_authorized_path_established(
    *,
    h1: dict[str, Any],
    h3: dict[str, Any],
) -> tuple[bool, str | None]:
    pilot = h3.get("pilot") or {}
    if pilot.get("feasibility_status") == "FEASIBLE" and pilot.get(
        "qualified_local_candidate_count"
    ):
        return True, "native_ensemble_member_pilot_feasible"
    if h1.get("endpoint_status") == "ESTABLISHED" and not h1.get(
        "requires_additive_source_protocol", True
    ):
        return True, "continuous_station_endpoint_established"
    return False, None


def _frozen_decision_contract_status(
    *,
    contract_decision: str,
    final_decision: str,
    decision_authority: str,
) -> str:
    if (
        contract_decision == "CONTINUE_WEATHER"
        and final_decision == "PAUSE_WEATHER"
        and decision_authority == "AUTHORIZED_POST_CONTRACT_DECISION_OVERLAY"
    ):
        return FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT
    return FROZEN_DECISION_CONTRACT_STATUS_ALIGNED


def decide_postmortem(
    *,
    h1: dict[str, Any],
    h2: dict[str, Any],
    h3: dict[str, Any],
    h4: dict[str, Any],
) -> dict[str, Any]:
    h2_supported = bool(h2.get("supported"))
    h3_upgrade = bool(h3.get("strong_or_modest"))
    h4_category = str(h4.get("power_category") or "UNAVAILABLE")
    h4_status = str(h4.get("status") or "UNAVAILABLE")
    h4_continue_under_stage0 = h4_category in {"INCONCLUSIVE", "POSITIVE_EDGE_PLAUSIBLE"}
    credible_path, credible_path_id = _credible_authorized_path_established(h1=h1, h3=h3)
    contract_decision, contract_continue_reasons = _prespecified_contract_decision(
        h2=h2,
        h3=h3,
        h4=h4,
    )

    continue_reasons: list[str] = []
    if credible_path:
        if h2_supported:
            continue_reasons.append("h2_supported")
        if h3_upgrade:
            continue_reasons.append("h3_ensemble_upgrade_strong_or_modest")
        if credible_path_id:
            continue_reasons.append(credible_path_id)

    if credible_path and continue_reasons:
        decision = "CONTINUE_WEATHER"
        decision_authority = "PRESPECIFIED_METHOD_CONTRACT"
        decision_overlay_rationale = None
    else:
        decision = "PAUSE_WEATHER"
        if contract_decision == "CONTINUE_WEATHER":
            decision_authority = "AUTHORIZED_POST_CONTRACT_DECISION_OVERLAY"
            decision_overlay_rationale = (
                "No evidenced credible authorized data acquisition or test path is "
                "established in local repository evidence; opportunity cost favors "
                "pausing despite prespecified contract continuation on H4 "
                "POSITIVE_EDGE_PLAUSIBLE alone."
            )
        else:
            decision_authority = "PRESPECIFIED_METHOD_CONTRACT"
            decision_overlay_rationale = None
        continue_reasons = []

    frozen_decision_contract_status = _frozen_decision_contract_status(
        contract_decision=contract_decision,
        final_decision=decision,
        decision_authority=decision_authority,
    )

    return {
        "HIGHEST_VALUE_NEXT_EXPERIMENT": (
            credible_path_id if decision == "CONTINUE_WEATHER" else None
        ),
        "continue_reasons": continue_reasons,
        "criteria": {
            "credible_authorized_path_established": credible_path,
            "credible_authorized_path_id": credible_path_id,
            "h1_decision_input": False,
            "h2_supported": h2_supported,
            "h3_strong_or_modest": h3_upgrade,
            "h4_continue_path_stage0_only": h4_continue_under_stage0,
            "h4_power_category": h4_category,
            "h4_status": h4_status,
        },
        "credible_authorized_path_established": credible_path,
        "decision": decision,
        "decision_authority": decision_authority,
        "decision_confidence": "HIGH" if not credible_path else "MEDIUM",
        "decision_overlay_rationale": decision_overlay_rationale,
        "frozen_decision_contract_status": frozen_decision_contract_status,
        "h4_uncertainty_alone_continues": bool(
            decision == "CONTINUE_WEATHER" and not credible_path and h4_continue_under_stage0
        ),
        "next_hypothesis": (
            None if decision == "PAUSE_WEATHER" else "AUTHORIZED_BY_POSTMORTEM_CONTRACT"
        ),
        "opportunity_cost": (
            "Further weather-alpha research without a committed additive data protocol "
            "consumes effort while H1/H3 block the prespecified highest-value experiments."
            if decision == "PAUSE_WEATHER"
            else "Continue only along the evidenced authorized acquisition/test path."
        ),
        "prespecified_contract_continue_reasons": contract_continue_reasons,
        "prespecified_contract_decision": contract_decision,
        "re_open_evidence": list(RE_OPEN_EVIDENCE),
    }
