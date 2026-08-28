"""H3: local ECMWF ensemble member pilot feasibility (evidence-only)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from weather_alpha.phase35.full_collection.policy import TARGET_CITIES_CANONICAL
from weather_alpha.phase45.rows import Phase45ResearchRow
from weather_alpha.postmortem.h3_member_evidence import (
    SourceBoundEnsembleCorpusEvidence,
    load_source_bound_ensemble_member_evidence,
)
from weather_alpha.postmortem.method_contract import (
    H3_FAMILIES_PER_CITY,
    H3_PILOT_FAMILY_COUNT,
    H3_PRESPEC_LEAD_HOURS,
)


def _eligible_member_qualified(
    row: Phase45ResearchRow,
    *,
    member_bound_event_family_ids: frozenset[str],
) -> bool:
    if row.checkpoint_lead_hours != H3_PRESPEC_LEAD_HOURS:
        return False
    if row.stage == "test":
        return False
    if row.model_derived_forecast_bucket_probability is not None:
        return False
    return row.event_family_id in member_bound_event_family_ids


def _select_stratified_pilot_families(
    rows: Sequence[Phase45ResearchRow],
    *,
    ensemble_evidence: SourceBoundEnsembleCorpusEvidence,
) -> dict[str, Any]:
    bound_families = ensemble_evidence.bound_event_family_ids
    by_city: dict[str, list[Phase45ResearchRow]] = defaultdict(list)
    for row in rows:
        if row.city not in TARGET_CITIES_CANONICAL:
            continue
        if not _eligible_member_qualified(
            row,
            member_bound_event_family_ids=bound_families,
        ):
            continue
        by_city[row.city].append(row)

    selected: list[dict[str, Any]] = []
    strata_report: dict[str, Any] = {}
    for city in TARGET_CITIES_CANONICAL:
        candidates = sorted(
            by_city.get(city, []),
            key=lambda r: (r.event_date, r.event_family_id),
        )
        n = len(candidates)
        picks: list[Phase45ResearchRow] = []
        for k in range(H3_FAMILIES_PER_CITY):
            if n == 0:
                break
            index = (k * n) // H3_FAMILIES_PER_CITY
            picks.append(candidates[index])
        seen: set[str] = set()
        unique_picks: list[Phase45ResearchRow] = []
        for row in picks:
            if row.event_family_id in seen:
                continue
            seen.add(row.event_family_id)
            unique_picks.append(row)
        strata_report[city] = {
            "eligible_member_qualified_count": n,
            "selected_count": len(unique_picks),
            "required_count": H3_FAMILIES_PER_CITY,
        }
        for row in unique_picks:
            selected.append(
                {
                    "city": row.city,
                    "event_date": row.event_date,
                    "event_family_id": row.event_family_id,
                    "checkpoint_lead_hours": row.checkpoint_lead_hours,
                }
            )

    missing_strata = [
        city
        for city in TARGET_CITIES_CANONICAL
        if strata_report[city]["selected_count"] < H3_FAMILIES_PER_CITY
    ]
    qualified_count = len(selected)
    if ensemble_evidence.feasibility_reason:
        status = "NOT_FEASIBLE"
        upgrade = "NONE"
        reason = ensemble_evidence.feasibility_reason
    elif not ensemble_evidence.ensemble_members_present or not bound_families:
        status = "NOT_FEASIBLE"
        upgrade = "NONE"
        reason = "NO_ECMWF_ENSEMBLE_MEMBERS_IN_FROZEN_LOCAL_CORPUS"
    elif missing_strata:
        status = "NOT_FEASIBLE"
        upgrade = "NONE"
        reason = "ANY_CITY_STRATUM_LACKS_FOUR_ELIGIBLE_MEMBER_QUALIFIED_FAMILIES"
    elif qualified_count == 0:
        status = "NOT_FEASIBLE"
        upgrade = "NONE"
        reason = "ZERO_QUALIFIED_LOCAL_CANDIDATES"
    else:
        status = "FEASIBLE"
        upgrade = "PENDING_PILOT_METRICS"
        reason = None

    return {
        "ensemble_evidence": ensemble_evidence.as_dict(),
        "ensemble_members_present": ensemble_evidence.ensemble_members_present,
        "feasibility_status": status,
        "feasibility_reason": reason,
        "member_qualified_required": True,
        "pilot_family_count_required": H3_PILOT_FAMILY_COUNT,
        "qualified_local_candidate_count": qualified_count,
        "selected_pilot_families": selected,
        "strata": strata_report,
        "substitution_allowed": False,
        "upgrade_category": upgrade,
    }


def evaluate_h3_ensemble_pilot(
    *,
    preheldout_rows: Sequence[Phase45ResearchRow],
) -> dict[str, Any]:
    evidence = load_source_bound_ensemble_member_evidence()
    pilot = _select_stratified_pilot_families(preheldout_rows, ensemble_evidence=evidence)
    return {
        "evidence_source": "FROZEN_RAW_PARSED_SOURCE_BINDING",
        "methodology": {
            "pilot_selection": "stratified_deterministic_city_lead_chronological",
            "prespec_lead_hours": H3_PRESPEC_LEAD_HOURS,
            "probability_source": "raw_member_frequency",
            "selection_index_rule": "floor_k_n_over_4_for_k_in_0_1_2_3",
        },
        "pilot": pilot,
        "strong_or_modest": False,
        "upgrade_strong": False,
        "upgrade_modest": False,
    }
