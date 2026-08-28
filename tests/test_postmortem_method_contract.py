"""Postmortem Stage 0 prespecified method contract: lineage pins, hypotheses, locks."""

from __future__ import annotations

import json
from pathlib import Path

from weather_alpha.phase4.baseline import (
    PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256,
    PHASE4_FREEZE_FILE_SHA256,
    PHASE4_V2_CANONICAL_SHA256,
)
from weather_alpha.phase4.method_contract import (
    PHASE4_DISAGREEMENT_BINS,
)
from weather_alpha.phase4.method_contract import (
    load_prespecified_method_contract as load_phase4_contract,
)
from weather_alpha.phase35.full_collection.policy import TARGET_CITIES_CANONICAL
from weather_alpha.postmortem.method_contract import (
    H3_FAMILIES_PER_CITY,
    H3_PILOT_FAMILY_COUNT,
    H3_PRESPEC_LEAD_HOURS,
    H4_BRIER_PRACTICAL_THRESHOLD,
    H4_CI_UPPER_DECISION_PERCENTILE,
    H4_TARGET_DELTA_BRIER,
    H4_TARGET_DELTA_LOGLOSS,
    PHASE4_COMPLETED_HEAD,
    PHASE35B_FROZEN_TAG,
    PHASE35B_FROZEN_TAG_OBJECT,
    PHASE35B_FROZEN_TAG_PEELED_COMMIT,
    PHASE45_RESULT_PRIOR_HEAD,
    POSTMORTEM_BASE_COMMIT,
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
    POSTMORTEM_H2_HORIZON_HOURS,
    POSTMORTEM_METHOD_CONTRACT_VERSION,
    load_prespecified_method_contract,
    serialize_method_contract,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CONTRACT_JSON = _REPO_ROOT / "reports" / "postmortem" / "postmortem_method_contract.json"


def test_postmortem_contract_pins_lineage_and_frozen_identities() -> None:
    contract = load_prespecified_method_contract()
    assert contract.version == POSTMORTEM_METHOD_CONTRACT_VERSION
    assert contract.stage == "0"
    lineage = contract.lineage_pins
    assert lineage["postmortem_base_commit"] == POSTMORTEM_BASE_COMMIT
    assert lineage["postmortem_base_commit"] == "4892a52b62bd92b579c44266ada01f56bbbefff0"
    assert lineage["phase45_result_prior_head"] == PHASE45_RESULT_PRIOR_HEAD
    assert lineage["phase45_result_prior_head"] == "e1819af5f3560ae397311f7a1907fe3dee8980f6"
    assert lineage["phase4_completed_head"] == PHASE4_COMPLETED_HEAD
    frozen = lineage["frozen_identities"]
    assert frozen["phase35b_frozen_tag"] == PHASE35B_FROZEN_TAG
    assert frozen["phase35b_frozen_tag_object"] == PHASE35B_FROZEN_TAG_OBJECT
    assert frozen["phase35b_frozen_tag_object"] == "96f360b9e72b57bd648f72fea0ebe6c3103a5285"
    assert frozen["phase35b_frozen_tag_peeled_commit"] == PHASE35B_FROZEN_TAG_PEELED_COMMIT
    assert frozen["phase35b_frozen_tag_peeled_commit"] == "88ac764f20d618d11ee15299caf8daf84826a0e9"
    assert frozen["freeze_artifact_sha256"] == PHASE4_FREEZE_FILE_SHA256
    assert frozen["v2_canonical_sha256"] == PHASE4_V2_CANONICAL_SHA256
    assert (
        frozen["authoritative_publication_sha256"] == PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256
    )


def test_postmortem_contract_inherits_phase4_split_and_eligible_population() -> None:
    contract = load_prespecified_method_contract()
    phase4 = load_phase4_contract()
    assert contract.population["eligible_events"] == "ALL_FROZEN_ACCEPTED_EVENT_FAMILIES_UNCHANGED"
    assert contract.split_policy == phase4.split_policy
    assert contract.split_policy["fractions"] == {
        "exploratory": 0.6,
        "test": 0.2,
        "validation": 0.2,
    }


def test_postmortem_contract_declares_bootstrap_pit_and_settlement_limits() -> None:
    contract = load_prespecified_method_contract()
    bootstrap = contract.bootstrap
    assert bootstrap["method"] == "event_family_canonical_event_key_clustered"
    assert bootstrap["replications"] == POSTMORTEM_BOOTSTRAP_REPLICATIONS == 2000
    assert bootstrap["seed"] == POSTMORTEM_BOOTSTRAP_SEED == 20260828
    assert bootstrap["deterministic"] is True
    assert bootstrap["ci_percentile"] == 95
    assert contract.pit_semantics["missing_pit_evidence_policy"] == "remain_missing_or_exclude"
    assert contract.pit_semantics["no_silent_forward_fill"] is True
    assert contract.pit_semantics["no_future_leakage"] is True
    settlement = contract.settlement_target
    assert settlement["continuous_station_target"] == "UNAVAILABLE_LOCALLY"
    assert settlement["h1_endpoint_status"] == "NOT_ESTABLISHED"
    assert settlement["requires_additive_source_protocol"] is True


def test_postmortem_contract_prespecifies_h1_through_h4() -> None:
    contract = load_prespecified_method_contract()
    assert tuple(contract.hypotheses.keys()) == ("H1", "H2", "H3", "H4")
    h1 = contract.hypotheses["H1"]
    assert h1["endpoint_status"] == "NOT_ESTABLISHED"
    assert "continuous" in h1["statement"].lower()
    h2 = contract.hypotheses["H2"]
    assert h2["clob_overlay"] == "CORRECTED_DESCRIPTIVE_ONLY"
    assert h2["price_selection_clock"] == "observed_at"
    assert h2["current_price_rule"] == (
        "latest_valid_corrected_clob_point_observed_at_lte_decision_ts"
    )
    assert h2["forward_price_rule"] == (
        "earliest_valid_corrected_clob_point_observed_at_gte_decision_ts_plus_h"
    )
    assert h2["no_forward_fill"] is True
    assert h2["price_tie_break"] == "observed_at_then_price_then_point_index_asc"
    assert h2["horizon_hours"] == list(POSTMORTEM_H2_HORIZON_HOURS) == [1, 3, 6, 12]
    assert h2["event_relative_and_market_relative_separate"] is True
    assert h2["control"] == "current_market_probability"
    assert h2["disagreement_bins"] == [
        ["-inf", -0.2],
        [-0.2, -0.05],
        [-0.05, 0.05],
        [0.05, 0.2],
        [0.2, "+inf"],
    ]
    assert contract.hypotheses["H2"]["disagreement_bins"] == [
        [_json_bound(lo), _json_bound(hi)] for lo, hi in PHASE4_DISAGREEMENT_BINS
    ]
    supported = h2["supported_criteria"]
    assert supported["min_horizons"] == 2
    assert supported["regression"]["response"] == "delta_market"
    assert supported["regression"]["predictor"] == "D"
    assert supported["regression"]["standardized_slope"] is True
    assert supported["slope_ci"]["method"] == "event_family_cluster_percentile"
    assert supported["slope_ci"]["percentile"] == 95
    assert supported["slope_ci"]["must_exclude_zero"] is True
    assert supported["slope_ci"]["sign"] == "positive_toward_forecast"
    assert supported["pooled_directional_hit"]["lower_ci_gt"] == 0.5
    assert supported["consistent_direction_required"] is True
    assert supported["undefined_consistent_direction_fails"] is True
    h3 = contract.hypotheses["H3"]
    assert h3["scope"] == "LOCAL_NATIVE_ECMWF_ENSEMBLE_MEMBER_FEASIBILITY_ONLY"
    assert h3["pilot_selection"] == "stratified_deterministic_city_lead_chronological"
    assert h3["pilot_family_count"] == H3_PILOT_FAMILY_COUNT == 24
    assert h3["city_strata_count"] == len(TARGET_CITIES_CANONICAL) == 6
    assert h3["families_per_city"] == H3_FAMILIES_PER_CITY == 4
    assert h3["city_strata"] == list(TARGET_CITIES_CANONICAL)
    assert h3["selection_index_rule"] == "floor_k_n_over_4_for_k_in_0_1_2_3"
    assert h3["chronological_order"] == "event_date_then_family_id"
    assert h3["prespec_lead_hours"] == H3_PRESPEC_LEAD_HOURS == 24
    assert h3["member_qualified_required"] is True
    assert h3["not_feasible_if"] == (
        "any_city_stratum_lacks_four_eligible_member_qualified_families"
    )
    assert h3["substitution_allowed"] is False
    assert h3["otherwise"] == "NOT_FEASIBLE"
    assert h3["outcome_or_disagreement_selection_allowed"] is False
    assert h3["probability_source"] == "raw_member_frequency"
    assert h3["probability_source_primary"] is True
    upgrade = h3["ensemble_upgrade_criteria"]
    assert upgrade["pilot_row_count"] == 24
    assert upgrade["brier_delta"] == "current_minus_ensemble"
    assert upgrade["strong_if"] == "event_family_cluster_95_percent_ci_lower_gt_0_005"
    assert upgrade["modest_if"] == "event_family_cluster_95_percent_ci_lower_gt_0"
    assert upgrade["no_other_continuation"] is True
    h4 = contract.hypotheses["H4"]
    assert h4["target_delta_brier"] == H4_TARGET_DELTA_BRIER
    assert h4["target_delta_brier"] == "delta_brier_market_minus_market_forecast"
    assert h4["target_delta_logloss"] == H4_TARGET_DELTA_LOGLOSS
    assert h4["target_delta_logloss"] == "delta_log_loss_market_minus_market_forecast"
    assert h4["brier_practical_threshold"] == H4_BRIER_PRACTICAL_THRESHOLD == 0.005
    assert h4["logloss_reported"] is True
    assert h4["logloss_ci_decides"] is False
    power = h4["power_classification"]
    assert power["metric"] == "delta_brier_market_minus_market_forecast"
    assert power["ci_method"] == "event_family_canonical_event_key_clustered_percentile"
    assert power["ci_percentile"] == 95
    assert power["bootstrap_replications"] == POSTMORTEM_BOOTSTRAP_REPLICATIONS == 2000
    assert power["bootstrap_seed"] == POSTMORTEM_BOOTSTRAP_SEED == 20260828
    assert power["ci_upper_decision_percentile"] == H4_CI_UPPER_DECISION_PERCENTILE == 97.5
    assert power["positive_edge_plausible_if"] == (
        "brier_delta_97_5_percentile_ci_upper_gt_practical_threshold"
    )
    assert power["negative_edge_if"] == (
        "brier_delta_97_5_percentile_ci_upper_le_practical_threshold"
    )
    assert power["inconclusive_otherwise"] is True
    assert h4["bootstrap_metrics"] == [
        "P_delta_greater_than_0",
        "P_delta_greater_than_practical_threshold",
    ]


def test_postmortem_contract_decision_rule_and_posthoc_locks() -> None:
    contract = load_prespecified_method_contract()
    rule = contract.decision_rule
    assert rule["continue_if_any"] == [
        "stable_h2_supported_at_least_two_horizons_per_event_cluster_95ci_consistent_direction",
        "ensemble_upgrade_strong_or_modest_under_fixed_pilot",
        "power_inconclusive_or_positive_edge_plausible",
    ]
    assert rule["continue_precisely_if"] == [
        "h2_supported",
        "h3_ensemble_upgrade_strong_or_modest",
        "h4_power_inconclusive_or_positive_edge_plausible",
    ]
    assert rule["otherwise"] == "PAUSE"
    locks = contract.prespecification_locks
    assert locks == {
        "posthoc_threshold_change_allowed": False,
        "posthoc_horizon_change_allowed": False,
        "posthoc_split_change_allowed": False,
        "posthoc_pilot_change_allowed": False,
    }


def test_postmortem_contract_deterministic_serialization_and_checked_in_artifact() -> None:
    contract = load_prespecified_method_contract()
    first = serialize_method_contract(contract)
    second = serialize_method_contract(contract)
    assert first == second
    parsed = json.loads(first)
    assert parsed["version"] == POSTMORTEM_METHOD_CONTRACT_VERSION
    assert "pnl" not in contract.as_dict()
    assert "execution" not in json.dumps(contract.as_dict()).lower()
    assert _CONTRACT_JSON.is_file(), "missing reports/postmortem/postmortem_method_contract.json"
    on_disk = _CONTRACT_JSON.read_text(encoding="utf-8")
    assert on_disk == first
    assert json.loads(on_disk) == contract.as_dict()


def _json_bound(value: float) -> float | str:
    if value == float("inf"):
        return "+inf"
    if value == float("-inf"):
        return "-inf"
    return value
