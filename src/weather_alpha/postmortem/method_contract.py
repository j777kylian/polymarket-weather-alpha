"""Postmortem Stage 0 prespecified method contract.

Machine-readable only. Declares lineage pins, hypothesis inventory, bootstrap
policy, and decision rules before any postmortem diagnostic calculations.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from weather_alpha.phase4.baseline import (
    PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256,
    PHASE4_FREEZE_FILE_SHA256,
    PHASE4_V2_CANONICAL_SHA256,
)
from weather_alpha.phase4.method_contract import (
    PHASE4_DISAGREEMENT_BINS,
)
from weather_alpha.phase4.method_contract import (
    load_prespecified_method_contract as load_phase4_method_contract,
)
from weather_alpha.phase35.full_collection.policy import TARGET_CITIES_CANONICAL
from weather_alpha.phase45.capability_audit import KNOWN_ACCEPTED_EVENT_FAMILY_COUNT
from weather_alpha.postmortem.constants import (
    DEFAULT_PHASE45_REPORT_ROOT,
    H4_TARGET_DELTA_BRIER,
    H4_TARGET_DELTA_LOGLOSS,
    PHASE45_FINAL_JSON_SHA256,
    POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
)
from weather_alpha.postmortem.constants import (
    H4_BRIER_PRACTICAL_THRESHOLD as _H4_BRIER_DECIMAL,
)
from weather_alpha.postmortem.constants import (
    H4_CI_UPPER_DECISION_PERCENTILE as _H4_CI_UPPER_DECIMAL,
)

POSTMORTEM_METHOD_CONTRACT_VERSION = "postmortem-method-contract-v1"
POSTMORTEM_BASE_COMMIT = "4892a52b62bd92b579c44266ada01f56bbbefff0"
PHASE45_RESULT_PRIOR_HEAD = "e1819af5f3560ae397311f7a1907fe3dee8980f6"
PHASE45_METHOD_CONTRACT_JSON_SHA256 = (
    "3247a5835ca69a9f68d85e3dd7e9ea3b63026f47c0ccb308c90dc4b0324b47c9"
)
FROZEN_PARENT_ECMWF_NAMESPACE = (
    "data/phase35/historical/collections/phase35-hist-2026-03-01-2026-05-29-56d17239452a"
)
PHASE4_COMPLETED_HEAD = "0870117cdb63443279a0ac81f515ebef31dd9b4a"
PHASE35B_FROZEN_TAG = "weather-phase35b-frozen-v1"
PHASE35B_FROZEN_TAG_OBJECT = "96f360b9e72b57bd648f72fea0ebe6c3103a5285"
PHASE35B_FROZEN_TAG_PEELED_COMMIT = "88ac764f20d618d11ee15299caf8daf84826a0e9"

POSTMORTEM_H2_HORIZON_HOURS: tuple[int, ...] = (1, 3, 6, 12)
H4_BRIER_PRACTICAL_THRESHOLD = float(_H4_BRIER_DECIMAL)
H4_CI_UPPER_DECISION_PERCENTILE = float(_H4_CI_UPPER_DECIMAL)
H3_PILOT_FAMILY_COUNT = 24
H3_FAMILIES_PER_CITY = 4
H3_PRESPEC_LEAD_HOURS = 24

__all__ = [
    "DEFAULT_PHASE45_REPORT_ROOT",
    "FROZEN_PARENT_ECMWF_NAMESPACE",
    "H3_FAMILIES_PER_CITY",
    "H3_PILOT_FAMILY_COUNT",
    "H3_PRESPEC_LEAD_HOURS",
    "H4_BRIER_PRACTICAL_THRESHOLD",
    "H4_CI_UPPER_DECISION_PERCENTILE",
    "H4_TARGET_DELTA_BRIER",
    "H4_TARGET_DELTA_LOGLOSS",
    "PHASE4_COMPLETED_HEAD",
    "PHASE35B_FROZEN_TAG",
    "PHASE35B_FROZEN_TAG_OBJECT",
    "PHASE35B_FROZEN_TAG_PEELED_COMMIT",
    "PHASE45_FINAL_JSON_SHA256",
    "PHASE45_METHOD_CONTRACT_JSON_SHA256",
    "PHASE45_RESULT_PRIOR_HEAD",
    "POSTMORTEM_BASE_COMMIT",
    "POSTMORTEM_BOOTSTRAP_CI_PERCENTILE",
    "POSTMORTEM_BOOTSTRAP_REPLICATIONS",
    "POSTMORTEM_BOOTSTRAP_SEED",
    "POSTMORTEM_H2_HORIZON_HOURS",
    "POSTMORTEM_METHOD_CONTRACT_VERSION",
    "PostmortemMethodContract",
    "load_prespecified_method_contract",
    "serialize_method_contract",
]


@dataclass(frozen=True, slots=True)
class PostmortemMethodContract:
    version: str
    stage: str
    lineage_pins: dict[str, Any]
    population: dict[str, Any]
    split_policy: dict[str, Any]
    bootstrap: dict[str, Any]
    pit_semantics: dict[str, Any]
    settlement_target: dict[str, Any]
    hypotheses: dict[str, dict[str, Any]]
    decision_rule: dict[str, Any]
    prespecification_locks: dict[str, bool]
    data_limitations: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "bootstrap": dict(self.bootstrap),
            "data_limitations": list(self.data_limitations),
            "decision_rule": dict(self.decision_rule),
            "hypotheses": {key: dict(value) for key, value in self.hypotheses.items()},
            "lineage_pins": dict(self.lineage_pins),
            "pit_semantics": dict(self.pit_semantics),
            "population": dict(self.population),
            "prespecification_locks": dict(self.prespecification_locks),
            "settlement_target": dict(self.settlement_target),
            "split_policy": dict(self.split_policy),
            "stage": self.stage,
            "version": self.version,
        }


def _json_bound(value: float) -> float | str:
    if value == float("inf"):
        return "+inf"
    if value == float("-inf"):
        return "-inf"
    return value


def load_prespecified_method_contract() -> PostmortemMethodContract:
    phase4 = load_phase4_method_contract()
    return PostmortemMethodContract(
        version=POSTMORTEM_METHOD_CONTRACT_VERSION,
        stage="0",
        lineage_pins={
            "postmortem_base_commit": POSTMORTEM_BASE_COMMIT,
            "phase45_result_prior_head": PHASE45_RESULT_PRIOR_HEAD,
            "phase4_completed_head": PHASE4_COMPLETED_HEAD,
            "frozen_identities": {
                "phase35b_frozen_tag": PHASE35B_FROZEN_TAG,
                "phase35b_frozen_tag_object": PHASE35B_FROZEN_TAG_OBJECT,
                "phase35b_frozen_tag_peeled_commit": PHASE35B_FROZEN_TAG_PEELED_COMMIT,
                "freeze_artifact_sha256": PHASE4_FREEZE_FILE_SHA256,
                "v2_canonical_sha256": PHASE4_V2_CANONICAL_SHA256,
                "authoritative_publication_sha256": PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256,
            },
        },
        population={
            "eligible_events": "ALL_FROZEN_ACCEPTED_EVENT_FAMILIES_UNCHANGED",
            "accepted_event_family_count": KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
        },
        split_policy=dict(phase4.split_policy),
        bootstrap={
            "method": "event_family_canonical_event_key_clustered",
            "replications": POSTMORTEM_BOOTSTRAP_REPLICATIONS,
            "seed": POSTMORTEM_BOOTSTRAP_SEED,
            "deterministic": True,
            "ci_percentile": POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
        },
        pit_semantics={
            "decision_timestamp_semantics": "phase35_checkpoint_decision_timestamp",
            "ecmwf_run_selection": "available_at_lte_decision_ts_latest_open_meteo_single_runs_ecmwf_ifs",
            "tie_break": "available_at_then_issued_at_then_run_param",
            "observation_receipt_semantics": "collection_or_receipt_time_distinct_from_source_publication_time",
            "missing_pit_evidence_policy": "remain_missing_or_exclude",
            "no_silent_forward_fill": True,
            "no_future_leakage": True,
        },
        settlement_target={
            "continuous_station_target": "UNAVAILABLE_LOCALLY",
            "h1_endpoint_status": "NOT_ESTABLISHED",
            "requires_additive_source_protocol": True,
            "statement": (
                "Exact continuous Wunderground station daily highest temperature is "
                "unavailable in the frozen local corpus; H1 endpoint remains "
                "NOT_ESTABLISHED absent a separately accepted additive source protocol."
            ),
        },
        hypotheses={
            "H1": {
                "statement": (
                    "Continuous station settlement target endpoint is not established "
                    "from frozen local evidence alone."
                ),
                "endpoint_status": "NOT_ESTABLISHED",
                "requires_additive_source_protocol": True,
            },
            "H2": {
                "statement": (
                    "Corrected descriptive CLOB overlay: current price at or before "
                    "decision timestamp and forward price at or after decision+h, with "
                    "event-relative and market-relative axes analyzed separately."
                ),
                "clob_overlay": "CORRECTED_DESCRIPTIVE_ONLY",
                "price_selection_clock": "observed_at",
                "current_price_rule": (
                    "latest_valid_corrected_clob_point_observed_at_lte_decision_ts"
                ),
                "forward_price_rule": (
                    "earliest_valid_corrected_clob_point_observed_at_gte_decision_ts_plus_h"
                ),
                "price_tie_break": "observed_at_then_price_then_point_index_asc",
                "no_forward_fill": True,
                "horizon_hours": list(POSTMORTEM_H2_HORIZON_HOURS),
                "event_relative_and_market_relative_separate": True,
                "control": "current_market_probability",
                "disagreement_bins": [
                    [_json_bound(lo), _json_bound(hi)] for lo, hi in PHASE4_DISAGREEMENT_BINS
                ],
                "supported_criteria": {
                    "min_horizons": 2,
                    "regression": {
                        "response": "delta_market",
                        "predictor": "D",
                        "standardized_slope": True,
                    },
                    "slope_ci": {
                        "method": "event_family_cluster_percentile",
                        "percentile": POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
                        "must_exclude_zero": True,
                        "sign": "positive_toward_forecast",
                    },
                    "pooled_directional_hit": {"lower_ci_gt": 0.5},
                    "consistent_direction_required": True,
                    "undefined_consistent_direction_fails": True,
                },
            },
            "H3": {
                "statement": (
                    "Local native ECMWF ensemble member feasibility using raw member "
                    "frequency only under a fixed stratified deterministic pilot."
                ),
                "scope": "LOCAL_NATIVE_ECMWF_ENSEMBLE_MEMBER_FEASIBILITY_ONLY",
                "pilot_selection": "stratified_deterministic_city_lead_chronological",
                "pilot_family_count": H3_PILOT_FAMILY_COUNT,
                "city_strata_count": len(TARGET_CITIES_CANONICAL),
                "families_per_city": H3_FAMILIES_PER_CITY,
                "city_strata": list(TARGET_CITIES_CANONICAL),
                "selection_index_rule": "floor_k_n_over_4_for_k_in_0_1_2_3",
                "chronological_order": "event_date_then_family_id",
                "member_qualified_required": True,
                "not_feasible_if": (
                    "any_city_stratum_lacks_four_eligible_member_qualified_families"
                ),
                "prespec_lead_hours": H3_PRESPEC_LEAD_HOURS,
                "substitution_allowed": False,
                "outcome_or_disagreement_selection_allowed": False,
                "probability_source": "raw_member_frequency",
                "probability_source_primary": True,
                "otherwise": "NOT_FEASIBLE",
                "ensemble_upgrade_criteria": {
                    "pilot_row_count": H3_PILOT_FAMILY_COUNT,
                    "brier_delta": "current_minus_ensemble",
                    "strong_if": "event_family_cluster_95_percent_ci_lower_gt_0_005",
                    "modest_if": "event_family_cluster_95_percent_ci_lower_gt_0",
                    "no_other_continuation": True,
                },
            },
            "H4": {
                "statement": (
                    "Fixed practical Brier threshold and log-loss reporting with "
                    "clustered bootstrap probabilities for positive incremental deltas."
                ),
                "target_delta_brier": H4_TARGET_DELTA_BRIER,
                "target_delta_logloss": H4_TARGET_DELTA_LOGLOSS,
                "brier_practical_threshold": H4_BRIER_PRACTICAL_THRESHOLD,
                "logloss_reported": True,
                "logloss_ci_decides": False,
                "power_classification": {
                    "metric": H4_TARGET_DELTA_BRIER,
                    "ci_method": "event_family_canonical_event_key_clustered_percentile",
                    "ci_percentile": POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
                    "bootstrap_replications": POSTMORTEM_BOOTSTRAP_REPLICATIONS,
                    "bootstrap_seed": POSTMORTEM_BOOTSTRAP_SEED,
                    "ci_upper_decision_percentile": H4_CI_UPPER_DECISION_PERCENTILE,
                    "positive_edge_plausible_if": (
                        "brier_delta_97_5_percentile_ci_upper_gt_practical_threshold"
                    ),
                    "negative_edge_if": (
                        "brier_delta_97_5_percentile_ci_upper_le_practical_threshold"
                    ),
                    "inconclusive_otherwise": True,
                },
                "bootstrap_metrics": [
                    "P_delta_greater_than_0",
                    "P_delta_greater_than_practical_threshold",
                ],
            },
        },
        decision_rule={
            "continue_if_any": [
                "stable_h2_supported_at_least_two_horizons_per_event_cluster_95ci_consistent_direction",
                "ensemble_upgrade_strong_or_modest_under_fixed_pilot",
                "power_inconclusive_or_positive_edge_plausible",
            ],
            "continue_precisely_if": [
                "h2_supported",
                "h3_ensemble_upgrade_strong_or_modest",
                "h4_power_inconclusive_or_positive_edge_plausible",
            ],
            "otherwise": "PAUSE",
        },
        prespecification_locks={
            "posthoc_threshold_change_allowed": False,
            "posthoc_horizon_change_allowed": False,
            "posthoc_split_change_allowed": False,
            "posthoc_pilot_change_allowed": False,
        },
        data_limitations=(
            "STAGE0_METHOD_CONTRACT_ONLY_NO_DIAGNOSTIC_CALCULATIONS",
            "HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
            "NO_CONTINUOUS_STATION_TARGET_WITHOUT_ADDITIVE_SOURCE_PROTOCOL",
            "NO_PROVIDER_REQUESTS",
            "NO_NETWORK_COLLECTION",
            "NO_TRADING_OR_PNL",
            "NO_POSTHOC_THRESHOLD_HORIZON_SPLIT_OR_PILOT_CHANGE",
        ),
    )


def serialize_method_contract(contract: PostmortemMethodContract) -> str:
    return json.dumps(contract.as_dict(), sort_keys=True, separators=(",", ":")) + "\n"
