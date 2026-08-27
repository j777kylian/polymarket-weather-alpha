"""Phase45 Stage0 pre-heldout method contract for capability C.

Machine-readable only. Declares TRAIN-only model-derived bucket/ordinal
probabilization rules before any probability calculation or held-out analysis.
Reuses the Phase4 chronological split policy exactly. No market price input.
No invented sigma uncertainty.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from weather_alpha.phase4.method_contract import (
    HypothesisSpec,
    HypothesisStage,
)
from weather_alpha.phase4.method_contract import (
    chronological_stage_split as _phase4_chronological_stage_split,
)
from weather_alpha.phase4.method_contract import (
    load_prespecified_method_contract as load_phase4_method_contract,
)
from weather_alpha.phase4.metrics import PHASE4_SAFE_EPSILON
from weather_alpha.phase45.capability_audit import (
    CAPABILITY_C,
    CAPABILITY_C_LABEL,
    KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
    KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
    KNOWN_EXPECTED_CELL_COUNT,
)
from weather_alpha.phase45.target_alignment import (
    TargetAlignment,
    build_target_alignment,
    validate_outcome_parser_identity,
)

# Exact Phase4 helper identity (train/val/test split reuse).
chronological_stage_split = _phase4_chronological_stage_split

__all__ = [
    "FORECAST_PROBABILITY_LABEL",
    "PHASE45_METHOD_CONTRACT_VERSION",
    "PHASE45_MIN_SAMPLES_PER_POOL",
    "PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR",
    "PHASE45_POOLING_ORDER",
    "PHASE45_VALIDATION_SELECTION_CRITERION",
    "Phase45MethodContract",
    "chronological_stage_split",
    "load_prespecified_method_contract",
    "select_validation_pooling_candidate",
    "serialize_method_contract",
]

PHASE45_METHOD_CONTRACT_VERSION = "phase45-method-contract-v1"
FORECAST_PROBABILITY_LABEL = "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY"

PHASE45_METHOD_FAMILY = (
    "TRAIN_ONLY_EMPIRICAL_FORECAST_ERROR_TO_BUCKET_ORDINAL_WITH_HIERARCHICAL_POOLING"
)
PHASE45_POOLING_ORDER: tuple[str, ...] = (
    "station_month",
    "station",
    "city",
    "global",
)
PHASE45_MIN_SAMPLES_PER_POOL = 20
PHASE45_VALIDATION_SELECTION_CRITERION = (
    "validation_logloss_then_brier_tiebreak_then_lexical_candidate_id"
)
PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR = (
    "REFUSE_MODEL_DERIVED_PROBABILITY_WHEN_NO_CANDIDATE_MEETS_MIN_SAMPLES"
)
PHASE45_ALTERNATIVES_NOT_SELECTED: tuple[dict[str, str], ...] = (
    {
        "alternative": "NATIVE_ECMWF_ENSEMBLE_MEMBER_FREQUENCY",
        "justification_before_test": (
            "Frozen evidence has zero ensemble member series; unavailable."
        ),
    },
    {
        "alternative": "INVENTED_SIGMA_GAUSSIAN_AROUND_GRID_MAX",
        "justification_before_test": (
            "Would invent uncertainty not present in deterministic IFS payloads; forbidden."
        ),
    },
    {
        "alternative": "EQUATE_GRID_HOURLY_MAX_TO_STATION_HIGHEST_TEMP",
        "justification_before_test": (
            "Grid local-day hourly max is not the Wunderground station settlement target."
        ),
    },
)


@dataclass(frozen=True, slots=True)
class Phase45MethodContract:
    version: str
    capability_class: str
    capability_label: str
    forecast_probability_label: str
    market_price_input_allowed: bool
    fit_stage: str
    posttest_tuning_allowed: bool
    invented_sigma_uncertainty_allowed: bool
    split_policy: dict[str, Any]
    epsilon: float
    min_samples_per_pool: int
    pooling_order: tuple[str, ...]
    validation_candidate_set: tuple[str, ...]
    validation_selection_criterion: str
    no_eligible_candidate_behavior: str
    method_family: str
    calibration_policy: dict[str, Any]
    pit_selection_rules: tuple[str, ...]
    target_units_rounding_boundary_semantics: dict[str, str]
    target_alignment: TargetAlignment
    hypotheses: tuple[HypothesisSpec, ...]
    evidence_counts: dict[str, int]
    alternatives_not_selected: tuple[dict[str, str], ...]
    data_limitations: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "alternatives_not_selected": [dict(item) for item in self.alternatives_not_selected],
            "calibration_policy": dict(self.calibration_policy),
            "capability_class": self.capability_class,
            "capability_label": self.capability_label,
            "data_limitations": list(self.data_limitations),
            "epsilon": self.epsilon,
            "evidence_counts": dict(self.evidence_counts),
            "fit_stage": self.fit_stage,
            "forecast_probability_label": self.forecast_probability_label,
            "hypotheses": [item.as_dict() for item in self.hypotheses],
            "invented_sigma_uncertainty_allowed": self.invented_sigma_uncertainty_allowed,
            "market_price_input_allowed": self.market_price_input_allowed,
            "method_family": self.method_family,
            "min_samples_per_pool": self.min_samples_per_pool,
            "no_eligible_candidate_behavior": self.no_eligible_candidate_behavior,
            "pit_selection_rules": list(self.pit_selection_rules),
            "pooling_order": list(self.pooling_order),
            "posttest_tuning_allowed": self.posttest_tuning_allowed,
            "split_policy": dict(self.split_policy),
            "target_alignment": self.target_alignment.as_dict(),
            "target_units_rounding_boundary_semantics": dict(
                self.target_units_rounding_boundary_semantics
            ),
            "validation_candidate_set": list(self.validation_candidate_set),
            "validation_selection_criterion": self.validation_selection_criterion,
            "version": self.version,
        }


def select_validation_pooling_candidate(
    *,
    candidate_scores: dict[str, dict[str, float | int]],
    candidate_set: tuple[str, ...] = PHASE45_POOLING_ORDER,
    min_samples: int = PHASE45_MIN_SAMPLES_PER_POOL,
) -> str:
    """Deterministic validation selection among the frozen candidate set.

    Eligibility: candidate in fixed set and n >= min_samples.
    Rank: lower validation logloss, then lower Brier, then lexical candidate id.
    Training fit only — this helper never retunes on test.
    """

    if candidate_set != PHASE45_POOLING_ORDER:
        raise ValueError("refusing non-frozen validation candidate set")
    if min_samples != PHASE45_MIN_SAMPLES_PER_POOL:
        raise ValueError("refusing non-frozen min_samples_per_pool")

    eligible: list[tuple[float, float, str]] = []
    for candidate_id in candidate_set:
        scores = candidate_scores.get(candidate_id)
        if scores is None:
            continue
        n = int(scores.get("n") or 0)
        if n < min_samples:
            continue
        logloss = float(scores["logloss"])
        brier = float(scores["brier"])
        eligible.append((logloss, brier, candidate_id))
    if not eligible:
        raise ValueError(
            f"no eligible validation pooling candidate; {PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR}"
        )
    eligible.sort(key=lambda row: (row[0], row[1], row[2]))
    return eligible[0][2]


def load_prespecified_method_contract() -> Phase45MethodContract:
    phase4 = load_phase4_method_contract()
    alignment = build_target_alignment()
    validate_outcome_parser_identity(alignment)
    hypotheses = (
        HypothesisSpec(
            hypothesis_id="H45_1_train_derived_bucket_probs_calibration",
            statement=(
                "TRAIN-only model-derived bucket probabilities from "
                "PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX map to "
                "WUNDERGROUND_STATION_LOCAL_DAY_HIGHEST_TEMP_BUCKET settlement "
                "with coarse ECE calibration on the validation stage."
            ),
            stage=HypothesisStage.VALIDATION,
            primary_track="PHASE45_C_BUCKET_OUTCOME_CALIBRATION",
        ),
        HypothesisSpec(
            hypothesis_id="H45_2_model_vs_market_disagreement_validation",
            statement=(
                "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY minus descriptive market "
                "probability disagreement bins associate with settlement on validation; "
                "market prices are evaluation-only and never model inputs."
            ),
            stage=HypothesisStage.VALIDATION,
            primary_track="PHASE45_C_BUCKET_OUTCOME_CALIBRATION",
        ),
        HypothesisSpec(
            hypothesis_id="H45_3_heldout_test_ranking",
            statement=(
                "Prespecified ranking of model-derived forecast-vs-market disagreement "
                "versus settlement is evaluated only on the test stage with no posttest "
                "tuning."
            ),
            stage=HypothesisStage.TEST,
            primary_track="PHASE45_C_BUCKET_OUTCOME_CALIBRATION",
        ),
        HypothesisSpec(
            hypothesis_id="H45_0_exploratory_train_fit_diagnostics",
            statement=(
                "Exploratory TRAIN-fit diagnostics for hierarchical pooling and min-sample "
                "fallback are inspected only on the exploratory stage before validation."
            ),
            stage=HypothesisStage.EXPLORATORY,
            primary_track="PHASE45_C_BUCKET_OUTCOME_CALIBRATION",
        ),
    )
    return Phase45MethodContract(
        version=PHASE45_METHOD_CONTRACT_VERSION,
        capability_class=CAPABILITY_C,
        capability_label=CAPABILITY_C_LABEL,
        forecast_probability_label=FORECAST_PROBABILITY_LABEL,
        market_price_input_allowed=False,
        fit_stage="TRAIN_ONLY",
        posttest_tuning_allowed=False,
        invented_sigma_uncertainty_allowed=False,
        split_policy=dict(phase4.split_policy),
        epsilon=PHASE4_SAFE_EPSILON,
        min_samples_per_pool=PHASE45_MIN_SAMPLES_PER_POOL,
        pooling_order=PHASE45_POOLING_ORDER,
        validation_candidate_set=PHASE45_POOLING_ORDER,
        validation_selection_criterion=PHASE45_VALIDATION_SELECTION_CRITERION,
        no_eligible_candidate_behavior=PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
        method_family=PHASE45_METHOD_FAMILY,
        calibration_policy={
            "train_fit_only": True,
            "validation_selection": "deterministic_among_fixed_candidate_set_only",
            "validation_selection_criterion": PHASE45_VALIDATION_SELECTION_CRITERION,
            "validation_candidate_set": list(PHASE45_POOLING_ORDER),
            "min_samples_per_pool": PHASE45_MIN_SAMPLES_PER_POOL,
            "no_eligible_candidate_behavior": PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
            "test_evaluation_only": True,
            "no_posttest_retuning": True,
            "no_isotonic_or_platt_on_test": True,
            "probability_source": FORECAST_PROBABILITY_LABEL,
            "probability_may_only_come_from": (
                "trained_deterministic_feature_to_settlement_mapping"
            ),
        },
        pit_selection_rules=(
            "ECMWF run selected by available_at <= decision_ts "
            "(latest_open_meteo_single_runs_ecmwf_ifs_with_available_at_lte_decision_ts)",
            "tie-break available_at, issued_at, run_param",
            "feature is local-day max of PIT-selected hourly grid temperature_2m",
            "missing PIT evidence remains missing; no silent forward fill",
            "PIT feature requires digest/ledger-bound raw source; unbound source refused",
        ),
        target_units_rounding_boundary_semantics={
            "units": "native_market_C_or_F_from_polymarket_parser",
            "rounding": alignment.rounding_semantics,
            "boundaries": alignment.boundary_semantics,
            "helper": "weather_alpha.research.model.round_to_settlement_degree",
            "parser": "weather_alpha.collectors.polymarket.parser.parse_gamma_market",
            "matcher": "weather_alpha.research.model.match_settlement_bucket",
        },
        target_alignment=alignment,
        hypotheses=hypotheses,
        evidence_counts={
            "accepted_event_family_count": KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
            "expected_cell_count": KNOWN_EXPECTED_CELL_COUNT,
            "ecmwf_ifs_hourly_point_temperature_success_count": (
                KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT
            ),
        },
        alternatives_not_selected=PHASE45_ALTERNATIVES_NOT_SELECTED,
        data_limitations=(
            "BUCKET_OUTCOME_CALIBRATION_ONLY",
            "NO_NATIVE_ECMWF_BUCKET_PROBABILITY",
            "NO_ENSEMBLE_MEMBERS",
            "NO_DAILY_FIELDS_IN_ECMWF_PAYLOADS",
            "NO_EXACT_CONTINUOUS_WUNDERGROUND_STATION_REALIZATION",
            "NO_MARKET_PRICE_AS_MODEL_INPUT",
            "NO_INVENTED_SIGMA_UNCERTAINTY",
            "NO_HELD_OUT_ANALYSIS_IN_METHOD_CONTRACT_PASS",
            "HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
            "NO_DEGREES_OF_FREEDOM_IN_VALIDATION_CANDIDATE_SELECTION",
        ),
    )


def serialize_method_contract(contract: Phase45MethodContract) -> str:
    return json.dumps(contract.as_dict(), sort_keys=True, separators=(",", ":")) + "\n"
