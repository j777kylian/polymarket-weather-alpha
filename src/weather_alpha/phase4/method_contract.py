"""Phase 4 prespecified statistical-method contract.

Machine-readable only. Declares timing, bins, chronological split policy, and a
small hypothesis inventory before any held-out analysis or reports.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

PHASE4_METHOD_CONTRACT_VERSION = "phase4-method-contract-v1"
PHASE4_EVENT_TIMING_HOURS: tuple[int, ...] = (-48, -24, -12, -6, -3, -1)
PHASE4_T0_HORIZON_HOURS: tuple[int, ...] = (0, 1, 3, 6, 12)
PHASE4_DISAGREEMENT_BINS: tuple[tuple[float, float], ...] = (
    (float("-inf"), -0.20),
    (-0.20, -0.05),
    (-0.05, 0.05),
    (0.05, 0.20),
    (0.20, float("inf")),
)
PHASE4_CALIBRATION_BINS: tuple[tuple[float, float], ...] = tuple(
    (i / 10.0, (i + 1) / 10.0) for i in range(10)
)


class HypothesisStage(StrEnum):
    EXPLORATORY = "exploratory"
    VALIDATION = "validation"
    TEST = "test"


@dataclass(frozen=True, slots=True)
class HypothesisSpec:
    hypothesis_id: str
    statement: str
    stage: HypothesisStage
    primary_track: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "primary_track": self.primary_track,
            "stage": self.stage.value,
            "statement": self.statement,
        }


@dataclass(frozen=True, slots=True)
class ChronologicalStageSplit:
    exploratory: tuple[str, ...]
    validation: tuple[str, ...]
    test: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "exploratory": list(self.exploratory),
            "test": list(self.test),
            "validation": list(self.validation),
        }


@dataclass(frozen=True, slots=True)
class Phase4MethodContract:
    version: str
    event_timing_hours: tuple[int, ...]
    t0_horizon_hours: tuple[int, ...]
    t0_horizons_separate: bool
    t0_analysis_only_when_supported: bool
    disagreement_bins: tuple[tuple[float, float], ...]
    calibration_bins: tuple[tuple[float, float], ...]
    split_policy: dict[str, Any]
    hypotheses: tuple[HypothesisSpec, ...]
    metrics: tuple[str, ...]
    data_limitations: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "calibration_bins": [list(item) for item in self.calibration_bins],
            "data_limitations": list(self.data_limitations),
            "disagreement_bins": [
                [_json_bound(lo), _json_bound(hi)] for lo, hi in self.disagreement_bins
            ],
            "event_timing_hours": list(self.event_timing_hours),
            "hypotheses": [item.as_dict() for item in self.hypotheses],
            "metrics": list(self.metrics),
            "split_policy": dict(self.split_policy),
            "t0_analysis_only_when_supported": self.t0_analysis_only_when_supported,
            "t0_horizon_hours": list(self.t0_horizon_hours),
            "t0_horizons_separate": self.t0_horizons_separate,
            "version": self.version,
        }


def _json_bound(value: float) -> float | str:
    if value == float("inf"):
        return "+inf"
    if value == float("-inf"):
        return "-inf"
    return value


def chronological_stage_split(
    event_dates: tuple[str, ...] | list[str],
    *,
    exploratory_frac: float = 0.6,
    validation_frac: float = 0.2,
    test_frac: float = 0.2,
) -> ChronologicalStageSplit:
    total = exploratory_frac + validation_frac + test_frac
    if abs(total - 1.0) > 1e-12:
        raise ValueError("split fractions must sum to 1.0")
    if min(exploratory_frac, validation_frac, test_frac) < 0:
        raise ValueError("split fractions must be non-negative")
    unique = tuple(sorted(dict.fromkeys(event_dates)))
    n = len(unique)
    if n == 0:
        return ChronologicalStageSplit(exploratory=(), validation=(), test=())
    n_exploratory = int(n * exploratory_frac)
    n_validation = int(n * validation_frac)
    if n_exploratory + n_validation >= n:
        n_validation = max(0, n - n_exploratory - 1)
    exploratory = unique[:n_exploratory]
    validation = unique[n_exploratory : n_exploratory + n_validation]
    test = unique[n_exploratory + n_validation :]
    if exploratory and validation and max(exploratory) >= min(validation):
        raise ValueError("exploratory/validation boundaries leak")
    if validation and test and max(validation) >= min(test):
        raise ValueError("validation/test boundaries leak")
    if exploratory and test and max(exploratory) >= min(test):
        raise ValueError("exploratory/test boundaries leak")
    return ChronologicalStageSplit(exploratory=exploratory, validation=validation, test=test)


def assign_split_stage(event_date: str, split: ChronologicalStageSplit) -> HypothesisStage:
    if event_date in split.exploratory:
        return HypothesisStage.EXPLORATORY
    if event_date in split.validation:
        return HypothesisStage.VALIDATION
    if event_date in split.test:
        return HypothesisStage.TEST
    raise ValueError(f"event_date {event_date!r} not in split")


def load_prespecified_method_contract() -> Phase4MethodContract:
    hypotheses = (
        HypothesisSpec(
            hypothesis_id="H1_market_calibration_by_checkpoint",
            statement=(
                "Descriptive market probabilities at fixed event-relative checkpoints "
                "are calibrated to settlement outcomes within coarse ECE bins."
            ),
            stage=HypothesisStage.EXPLORATORY,
            primary_track="TRACK_B_FIXED_TIME_MARKET_ALPHA",
        ),
        HypothesisSpec(
            hypothesis_id="H2_disagreement_bins_associate_with_outcomes",
            statement=(
                "When a scientifically grounded forecast probability later becomes "
                "available, coarse forecast-minus-market disagreement bins associate "
                "with settlement outcomes on the validation stage."
            ),
            stage=HypothesisStage.VALIDATION,
            primary_track="TRACK_B_FIXED_TIME_MARKET_ALPHA",
        ),
        HypothesisSpec(
            hypothesis_id="H3_heldout_checkpoint_ranking",
            statement=(
                "Prespecified checkpoint-level ranking of descriptive market "
                "probabilities versus settlement is evaluated only on the test stage."
            ),
            stage=HypothesisStage.TEST,
            primary_track="TRACK_B_FIXED_TIME_MARKET_ALPHA",
        ),
        HypothesisSpec(
            hypothesis_id="H4_t0_horizons_if_supported",
            statement=(
                "Market-relative T0 horizons are analyzed separately from event timing "
                "and only when uncensored Track-C support exists in the frozen corpus."
            ),
            stage=HypothesisStage.VALIDATION,
            primary_track="TRACK_C_EARLY_MARKET_ALPHA",
        ),
    )
    return Phase4MethodContract(
        version=PHASE4_METHOD_CONTRACT_VERSION,
        event_timing_hours=PHASE4_EVENT_TIMING_HOURS,
        t0_horizon_hours=PHASE4_T0_HORIZON_HOURS,
        t0_horizons_separate=True,
        t0_analysis_only_when_supported=True,
        disagreement_bins=PHASE4_DISAGREEMENT_BINS,
        calibration_bins=PHASE4_CALIBRATION_BINS,
        split_policy={
            "axis": "event_date",
            "fractions": {
                "exploratory": 0.6,
                "test": 0.2,
                "validation": 0.2,
            },
            "order": "chronological_ascending",
            "declared_before_results": True,
            "leakage_policy": "no_future_dates_in_earlier_stages",
        },
        hypotheses=hypotheses,
        metrics=(
            "binary_brier",
            "binary_log_loss",
            "expected_calibration_error",
            "binary_auc_or_unavailable",
            "coarse_disagreement_bins",
        ),
        data_limitations=(
            "FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY",
            "HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
            "NO_HELD_OUT_ANALYSIS_IN_METHOD_CONTRACT_PASS",
        ),
    )


def serialize_method_contract(contract: Phase4MethodContract) -> str:
    return json.dumps(contract.as_dict(), sort_keys=True, separators=(",", ":")) + "\n"
