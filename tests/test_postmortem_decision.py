"""Postmortem synthesis decision contract."""

from __future__ import annotations

import json
import re
from pathlib import Path

from weather_alpha.postmortem.h5_synthesis import decide_postmortem
from weather_alpha.postmortem.reports import write_postmortem_diagnostics_from_frozen_baseline

_FORBIDDEN_PAUSE_PRESPECIFIED = re.compile(
    r"(prespecified(?:[_ ]contract)?(?:[_ ]decision)?(?: is|=)PAUSE|"
    r"protocol-compliant.*PAUSE|PAUSE.*protocol-compliant|"
    r"final_decision=PAUSE_WEATHER.*PRESPECIFIED_METHOD_CONTRACT|"
    r"decision_authority=PRESPECIFIED_METHOD_CONTRACT.*PAUSE_WEATHER)",
    re.IGNORECASE,
)


def test_pause_weather_when_no_credible_authorized_path() -> None:
    decision = decide_postmortem(
        h1={"status": "NOT_ESTABLISHED", "requires_additive_source_protocol": True},
        h2={"supported": False},
        h3={"strong_or_modest": False, "pilot": {"feasibility_status": "NOT_FEASIBLE"}},
        h4={"power_category": "NEGATIVE_EDGE", "status": "COMPLETE"},
    )
    assert decision["decision"] == "PAUSE_WEATHER"
    assert decision["HIGHEST_VALUE_NEXT_EXPERIMENT"] is None
    assert decision["h4_uncertainty_alone_continues"] is False
    assert decision["decision_confidence"] in {"HIGH", "MEDIUM", "LOW"}
    assert decision["re_open_evidence"]


def test_h4_positive_edge_plausible_contract_continue_overlay_pause() -> None:
    decision = decide_postmortem(
        h1={"status": "NOT_ESTABLISHED", "requires_additive_source_protocol": True},
        h2={"supported": False},
        h3={"strong_or_modest": False, "pilot": {"feasibility_status": "NOT_FEASIBLE"}},
        h4={"power_category": "POSITIVE_EDGE_PLAUSIBLE", "status": "COMPLETE"},
    )
    assert decision["prespecified_contract_decision"] == "CONTINUE_WEATHER"
    assert "h4_power_inconclusive_or_positive_edge_plausible" in (
        decision.get("prespecified_contract_continue_reasons") or []
    )
    assert decision["decision"] == "PAUSE_WEATHER"
    assert decision["decision_authority"] == "AUTHORIZED_POST_CONTRACT_DECISION_OVERLAY"
    assert decision["h4_uncertainty_alone_continues"] is False
    assert "h4_power_inconclusive_or_positive_edge_plausible" not in (
        decision.get("continue_reasons") or []
    )
    assert decision["decision_overlay_rationale"]


def test_pause_on_h4_unavailable() -> None:
    decision = decide_postmortem(
        h1={"status": "NOT_ESTABLISHED", "requires_additive_source_protocol": True},
        h2={"supported": False},
        h3={"strong_or_modest": False, "pilot": {"feasibility_status": "NOT_FEASIBLE"}},
        h4={"power_category": "UNAVAILABLE", "status": "NOT_ESTABLISHED"},
    )
    assert decision["decision"] == "PAUSE_WEATHER"
    assert decision["HIGHEST_VALUE_NEXT_EXPERIMENT"] is None


def test_frozen_baseline_discloses_contract_continue_and_overlay_pause(tmp_path: Path) -> None:
    root = tmp_path / "postmortem"
    write_postmortem_diagnostics_from_frozen_baseline(
        output_root=root,
        authorize_heldout_evaluation=True,
    )
    decision = json.loads((root / "postmortem_decision.json").read_text(encoding="utf-8"))
    assert decision["prespecified_contract_decision"] == "CONTINUE_WEATHER"
    assert decision["decision"] == "PAUSE_WEATHER"
    assert decision["decision_authority"] == "AUTHORIZED_POST_CONTRACT_DECISION_OVERLAY"
    assert decision["HIGHEST_VALUE_NEXT_EXPERIMENT"] is None

    final = json.loads((root / "weather_alpha_postmortem_final.json").read_text(encoding="utf-8"))
    disclosure = final["decision_disclosure"]
    assert disclosure["prespecified_contract_decision"] == "CONTINUE_WEATHER"
    assert disclosure["final_decision"] == "PAUSE_WEATHER"
    assert disclosure["final_decision_authority"] == "AUTHORIZED_POST_CONTRACT_DECISION_OVERLAY"
    assert (
        disclosure["frozen_decision_contract_status"]
        == "CONFLICT_WITH_AUTHORIZED_POST_CONTRACT_OVERLAY"
    )
    assert decision["frozen_decision_contract_status"] == (
        "CONFLICT_WITH_AUTHORIZED_POST_CONTRACT_OVERLAY"
    )

    final_md = (root / "weather_alpha_postmortem_final.md").read_text(encoding="utf-8")
    for text in (json.dumps(final, sort_keys=True), final_md):
        assert "prespecified_contract_decision=CONTINUE_WEATHER" in text
        assert "final_decision=PAUSE_WEATHER" in text
        assert (
            "frozen_decision_contract_status=CONFLICT_WITH_AUTHORIZED_POST_CONTRACT_OVERLAY" in text
        )
        assert not _FORBIDDEN_PAUSE_PRESPECIFIED.search(text), text
