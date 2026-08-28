"""Standalone final postmortem report (Part2 completion package)."""

from __future__ import annotations

from typing import Any

from weather_alpha.postmortem.h5_synthesis import (
    FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT,
    SCIENTIFIC_PROTOCOL_NOTE_OVERLAY,
)
from weather_alpha.postmortem.root_cause import ROOT_CAUSE_TAXONOMY

__all__ = ["build_weather_alpha_postmortem_final", "render_final_markdown"]

_MARKDOWN_SECTION_TITLES = (
    "Executive Summary",
    "Scope and Evidence Boundaries",
    "Frozen Lineage and Source Binding",
    "Prespecified Method Contract",
    "H1 Forecast Target Quality",
    "H2 Market Repricing (Descriptive Only)",
    "H3 Ensemble Pilot Feasibility",
    "H4 Statistical Power and Numerical Contract",
    "Hypothesis Inventory Synthesis",
    "Root Cause Matrix A-L",
    "Root Cause Rankings",
    "Project Gap Analysis",
    "Implementation Defects vs Residual Scientific Limits",
    "Data Gaps vs Hypothetical Competitor Advantage",
    "Three Postmortem Questions",
    "Final Decision and Opportunity Cost",
    "Re-open Evidence Requirements",
    "Explicit Nonclaims",
    "Artifact Index",
    "Methodological Limitations",
)

_EXPLICIT_NONCLAIMS = (
    "The weather-alpha idea is not declared dead.",
    "All weather forecasts are not declared information-free.",
    "Ensemble methods are not declared to work or fail.",
    "No fictitious competitor capabilities are asserted.",
    "Historical CLOB prices remain descriptive-only; no execution or PnL claims.",
    "H4 POSITIVE_EDGE_PLAUSIBLE is not a positive finding when the point delta is negative.",
    "H1 NOT_ESTABLISHED does not prove or disprove station target mismatch.",
    "H3 NOT_FEASIBLE does not prove or disprove ensemble uplift.",
)


def build_weather_alpha_postmortem_final(
    *,
    diagnostics: dict[str, Any],
    root_cause_matrix: dict[str, Any],
    project_gap: dict[str, Any],
    root_cause_ranking: dict[str, Any],
) -> dict[str, Any]:
    decision = diagnostics["decision"]
    h4 = diagnostics["h4"]
    brier = (h4.get("metrics") or {}).get("delta_brier_market_minus_market_forecast") or {}
    ci = brier.get("bootstrap_ci") or {}
    three_questions = {
        "forecast_information_beyond_market_at_decision_time": {
            "answer": (
                "Not established as a reliable positive incremental edge. Held-out point "
                "Brier delta is negative, H2 descriptive repricing is absent, and H4 "
                "bootstrap uncertainty spans the practical threshold without a positive point."
            ),
            "citations": [
                {
                    "artifact_path": "reports/postmortem/statistical_power.json",
                    "json_pointer": "/heldout_deltas_from_canonical_final_logic/"
                    "delta_brier_market_minus_market_forecast",
                    "field": str(
                        (h4.get("heldout_deltas_from_canonical_final_logic") or {}).get(
                            "delta_brier_market_minus_market_forecast"
                        )
                    ),
                },
                {
                    "artifact_path": "reports/postmortem/market_repricing.json",
                    "json_pointer": "/supported",
                    "field": str(diagnostics["h2"].get("supported")),
                },
            ],
        },
        "primary_blockers_to_positive_edge": {
            "answer": (
                "Local evidence gaps block the highest-value next experiments: continuous "
                "station endpoint (H1 NOT_ESTABLISHED), native ensemble member payloads "
                "(H3 NOT_FEASIBLE), and absent descriptive repricing (H2 unsupported). "
                "Price missingness reduces comparable coverage."
            ),
            "citations": [
                {
                    "artifact_path": "reports/postmortem/forecast_target_quality.json",
                    "json_pointer": "/endpoint_status",
                    "field": str(diagnostics["h1"].get("endpoint_status")),
                },
                {
                    "artifact_path": "reports/postmortem/ensemble_pilot.json",
                    "json_pointer": "/pilot/feasibility_status",
                    "field": str((diagnostics["h3"].get("pilot") or {}).get("feasibility_status")),
                },
            ],
        },
        "continue_weather_alpha_research": {
            "answer": (
                f"Prespecified frozen decision contract output is "
                f"{decision.get('prespecified_contract_decision')} "
                f"({decision.get('prespecified_contract_continue_reasons') or []}). "
                f"Final decision is {decision.get('decision')} under "
                f"{decision.get('decision_authority')} with "
                f"frozen_decision_contract_status="
                f"{decision.get('frozen_decision_contract_status')}; "
                "the final PAUSE is an authorized post-contract governance overlay and "
                "diverges from the prespecified frozen decision contract output. "
                "No credible authorized acquisition or test path is established in "
                "local repository evidence; H4 uncertainty alone does not authorize "
                "continuation."
            ),
            "citations": [
                {
                    "artifact_path": "reports/postmortem/postmortem_decision.json",
                    "json_pointer": "/prespecified_contract_decision",
                    "field": str(decision.get("prespecified_contract_decision")),
                },
                {
                    "artifact_path": "reports/postmortem/postmortem_decision.json",
                    "json_pointer": "/decision",
                    "field": str(decision.get("decision")),
                },
                {
                    "artifact_path": "reports/postmortem/postmortem_decision.json",
                    "json_pointer": "/decision_authority",
                    "field": str(decision.get("decision_authority")),
                },
                {
                    "artifact_path": "reports/postmortem/postmortem_decision.json",
                    "json_pointer": "/frozen_decision_contract_status",
                    "field": str(decision.get("frozen_decision_contract_status")),
                },
                {
                    "artifact_path": "reports/postmortem/postmortem_decision.json",
                    "json_pointer": "/credible_authorized_path_established",
                    "field": str(decision.get("credible_authorized_path_established")),
                },
            ],
        },
    }
    payload = {
        "decision": decision,
        "decision_disclosure": {
            "final_decision": decision.get("decision"),
            "final_decision_authority": decision.get("decision_authority"),
            "final_decision_overlay_rationale": decision.get("decision_overlay_rationale"),
            "frozen_decision_contract_status": decision.get("frozen_decision_contract_status"),
            "prespecified_contract_decision": decision.get("prespecified_contract_decision"),
            "prespecified_contract_continue_reasons": decision.get(
                "prespecified_contract_continue_reasons"
            ),
        },
        "explicit_nonclaims": list(_EXPLICIT_NONCLAIMS),
        "h4_summary": {
            "comparable_labelled_priced_count": h4.get("comparable_labelled_priced_count"),
            "event_family_cluster_count": h4.get("event_family_cluster_count"),
            "orientation": h4.get("orientation"),
            "point_delta_brier": (h4.get("heldout_deltas_from_canonical_final_logic") or {}).get(
                "delta_brier_market_minus_market_forecast"
            ),
            "point_delta_logloss": (h4.get("heldout_deltas_from_canonical_final_logic") or {}).get(
                "delta_log_loss_market_minus_market_forecast"
            ),
            "power_category": h4.get("power_category"),
            "P_delta_greater_than_0": (brier.get("P_delta_greater_than_0") or {}).get(
                "probability"
            ),
            "P_delta_greater_than_practical_threshold": (
                brier.get("P_delta_greater_than_practical_threshold") or {}
            ).get("probability"),
            "bootstrap_ci_95": {
                "ci_low": ci.get("ci_low"),
                "ci_high": ci.get("ci_high"),
                "median": ci.get("median"),
            },
            "representation_contract": h4.get("representation_contract"),
            "status": h4.get("status"),
        },
        "hypothesis_inventory": diagnostics["inventory"],
        "markdown_sections": list(_MARKDOWN_SECTION_TITLES),
        "project_gap_analysis": project_gap,
        "root_cause_matrix": root_cause_matrix,
        "root_cause_ranking": root_cause_ranking,
        "three_questions": three_questions,
    }
    payload["markdown"] = render_final_markdown(payload)
    return payload


def render_final_markdown(payload: dict[str, Any]) -> str:
    lines: list[str] = ["# Weather Alpha Postmortem Final Report", ""]
    for index, title in enumerate(_MARKDOWN_SECTION_TITLES, start=1):
        lines.extend([f"## {index}. {title}", ""])
        if title == "Executive Summary":
            decision = payload["decision"]
            disclosure = payload.get("decision_disclosure") or {}
            h4 = payload["h4_summary"]
            lines.extend(
                [
                    f"- prespecified_contract_decision={disclosure.get('prespecified_contract_decision')}",
                    f"- prespecified_contract_continue_reasons={disclosure.get('prespecified_contract_continue_reasons')}",
                    f"- final_decision={disclosure.get('final_decision')}",
                    f"- final_decision_authority={disclosure.get('final_decision_authority')}",
                    f"- frozen_decision_contract_status={disclosure.get('frozen_decision_contract_status')}",
                    f"- decision_confidence={decision.get('decision_confidence')}",
                    f"- h4_status={h4.get('status')}",
                    f"- h4_power_category={h4.get('power_category')}",
                    f"- point_delta_brier={h4.get('point_delta_brier')}",
                    "",
                ]
            )
        elif title == "Root Cause Matrix A-L":
            if (
                payload.get("decision_disclosure", {}).get("frozen_decision_contract_status")
                == FROZEN_DECISION_CONTRACT_STATUS_OVERLAY_CONFLICT
            ):
                lines.append(SCIENTIFIC_PROTOCOL_NOTE_OVERLAY)
                lines.append("")
            for cause_id, entry in payload["root_cause_matrix"]["causes"].items():
                taxonomy = entry.get("taxonomy") or ROOT_CAUSE_TAXONOMY.get(cause_id, cause_id)
                lines.append(
                    f"- {cause_id} ({taxonomy}): {entry['classification']} — {entry['statement']}"
                )
            lines.append("")
        elif title == "Three Postmortem Questions":
            for key, block in payload["three_questions"].items():
                lines.extend([f"### {key}", "", block["answer"], ""])
        elif title == "Explicit Nonclaims":
            lines.extend([f"- {item}" for item in payload["explicit_nonclaims"]])
            lines.append("")
        elif title == "Final Decision and Opportunity Cost":
            decision = payload["decision"]
            disclosure = payload.get("decision_disclosure") or {}
            lines.extend(
                [
                    f"- prespecified_contract_decision={disclosure.get('prespecified_contract_decision')}",
                    f"- prespecified_contract_continue_reasons={disclosure.get('prespecified_contract_continue_reasons')}",
                    f"- final_decision={disclosure.get('final_decision')}",
                    f"- final_decision_authority={disclosure.get('final_decision_authority')}",
                    f"- frozen_decision_contract_status={disclosure.get('frozen_decision_contract_status')}",
                    f"- final_decision_overlay_rationale={disclosure.get('final_decision_overlay_rationale')}",
                    f"- HIGHEST_VALUE_NEXT_EXPERIMENT={decision.get('HIGHEST_VALUE_NEXT_EXPERIMENT')}",
                    f"- opportunity_cost={decision.get('opportunity_cost')}",
                    "",
                ]
            )
        elif title == "Re-open Evidence Requirements":
            for item in payload["decision"].get("re_open_evidence") or []:
                lines.append(f"- {item}")
            lines.append("")
        elif title == "Data Gaps vs Hypothetical Competitor Advantage":
            gap = payload["project_gap_analysis"]["hypothetical_competitor_advantage"]
            lines.extend([gap["statement"], ""])
        elif title == "Implementation Defects vs Residual Scientific Limits":
            repaired = payload["project_gap_analysis"]["implementation_defects"]
            lines.extend([repaired["statement"], ""])
        else:
            lines.append("See machine-readable JSON artifacts cited in this report.")
            lines.append("")
    return "\n".join(lines) + "\n"
