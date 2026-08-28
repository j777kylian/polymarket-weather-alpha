"""H4 numerical protocol contract (artifact-bound float64 canonical reproduction)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from weather_alpha.postmortem.constants import (
    DEFAULT_PHASE45_REPORT_ROOT,
    H4_TARGET_DELTA_BRIER,
    H4_TARGET_DELTA_LOGLOSS,
    PHASE45_FINAL_JSON_SHA256,
    PHASE45_METHOD_CONTRACT_JSON_SHA256,
    POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
)

__all__ = [
    "assert_phase45_artifact_identity",
    "build_h4_numerical_contract",
    "load_pinned_phase45_final_float64_deltas",
]


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assert_phase45_artifact_identity(
    *,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> dict[str, str]:
    root = phase45_report_root.resolve()
    bindings = {
        "phase45_final_json_sha256": (root / "phase45_final.json", PHASE45_FINAL_JSON_SHA256),
        "phase45_method_contract_json_sha256": (
            root / "phase45_method_contract.json",
            PHASE45_METHOD_CONTRACT_JSON_SHA256,
        ),
    }
    observed: dict[str, str] = {}
    for key, (path, expected) in bindings.items():
        if not path.is_file():
            raise ValueError(f"H4 refused: missing pinned Phase45 artifact: {path.as_posix()}")
        digest = _file_sha256(path)
        observed[key] = digest
        if digest != expected:
            raise ValueError(
                f"H4 refused: pinned Phase45 artifact hash mismatch for {key} "
                f"(expected={expected} observed={digest})"
            )
    return observed


def load_pinned_phase45_final_float64_deltas(
    *,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> dict[str, float]:
    assert_phase45_artifact_identity(phase45_report_root=phase45_report_root)
    root = phase45_report_root.resolve()
    payload = json.loads((root / "phase45_final.json").read_text(encoding="utf-8"))
    deltas = ((payload.get("forecast_market_analysis") or {}).get("incremental") or {}).get(
        "deltas"
    )
    if not isinstance(deltas, dict):
        raise ValueError("pinned Phase45 final artifact missing incremental deltas")
    out: dict[str, float] = {}
    for key in (H4_TARGET_DELTA_BRIER, H4_TARGET_DELTA_LOGLOSS):
        if key not in deltas:
            raise ValueError(f"pinned Phase45 final artifact missing canonical metric {key!r}")
        value = deltas[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"H4 canonical metric {key!r} must be JSON float64, got {type(value)!r}"
            )
        out[key] = json.loads(json.dumps(value, allow_nan=False))
    return out


def build_h4_numerical_contract(
    *,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> dict[str, Any]:
    binding = assert_phase45_artifact_identity(phase45_report_root=phase45_report_root)
    pinned = load_pinned_phase45_final_float64_deltas(phase45_report_root=phase45_report_root)
    return {
        "artifact_identity": {
            "phase45_final_json_sha256": binding["phase45_final_json_sha256"],
            "phase45_method_contract_json_sha256": binding["phase45_method_contract_json_sha256"],
            "binding_policy": "immutable_expected_sha256_before_analysis",
        },
        "canonical_reproduction": {
            "eligible_row_source": "phase45_h4_heldout_score_snapshot_rows",
            "metric_kernel": "phase4.metrics.binary_brier_and_binary_log_loss_float64",
            "operation_order": (
                "mean_binary_brier(market_only_baseline_prediction) "
                "- mean_binary_brier(market_forecast_prediction); "
                "mean_binary_log_loss(market_only_baseline_prediction) "
                "- mean_binary_log_loss(market_forecast_prediction)"
            ),
            "representation": "float64_json_exact_no_tolerance",
            "serialized_match": "json.dumps(computed_float64) == json.dumps(pinned_phase45_final)",
        },
        "decimal_diagnostic": {
            "classification_on_difference": False,
            "role": "independent_high_precision_comparison_report_only",
        },
        "orientation": {
            "delta_positive_means": "improvement",
            "formula": (
                "market_only_baseline_loss_minus_market_forecast_loss "
                "(market_only_loss minus train_fit_market_forecast_loss)"
            ),
        },
        "bootstrap": {
            "canonical_scoring_representation": "float64",
            "ci_percentile": POSTMORTEM_BOOTSTRAP_CI_PERCENTILE,
            "decimal_scoring_representation": "diagnostic_only",
            "method": "event_family_canonical_event_key_clustered",
            "replications": POSTMORTEM_BOOTSTRAP_REPLICATIONS,
            "resampling_unit": "event_family_cluster_not_iid_row",
            "seed": POSTMORTEM_BOOTSTRAP_SEED,
        },
        "pinned_canonical_point_deltas": pinned,
        "population": {
            "comparable_labelled_priced_rows": 436,
            "event_family_clusters": 90,
        },
        "reported_metrics": [
            "point_delta",
            "bootstrap_ci_95_percentile",
            "bootstrap_median",
            "P_delta_greater_than_0",
            "P_delta_greater_than_practical_threshold",
        ],
    }
