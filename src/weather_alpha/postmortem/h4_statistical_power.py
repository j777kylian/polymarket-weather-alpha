"""H4: statistical power from snapshot-bound fixed comparator score rows."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from weather_alpha.postmortem.constants import (
    DEFAULT_PHASE45_REPORT_ROOT,
    H4_BRIER_PRACTICAL_THRESHOLD,
    H4_TARGET_DELTA_BRIER,
    H4_TARGET_DELTA_LOGLOSS,
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
)
from weather_alpha.postmortem.h4_bootstrap_train_fit import (
    PHASE45_FROZEN_SELECTED_POLICY,
    assert_frozen_city_pooling_policy,
    bootstrap_incremental_metrics,
)
from weather_alpha.postmortem.h4_float64_kernel import (
    float64_json_text,
    heldout_incremental_delta_brier_float64,
    heldout_incremental_delta_logloss_float64,
    to_float64_json_canonical,
)
from weather_alpha.postmortem.h4_numerical_contract import assert_phase45_artifact_identity
from weather_alpha.postmortem.h4_snapshot import H4ScoreSnapshotRow
from weather_alpha.postmortem.h4_snapshot_reader import (
    H4_SNAPSHOT_MATERIALIZER_NAME,
    H4Float64ReproductionRefusal,
    build_h4_decimal_comparison_report,
    verify_h4_float64_point_deltas_match_canonical,
)

__all__ = [
    "PHASE45_FROZEN_SELECTED_POLICY",
    "evaluate_h4_statistical_power",
]


def _score_row_groups(
    heldout: Sequence[H4ScoreSnapshotRow],
) -> dict[str, list[H4ScoreSnapshotRow]]:
    groups: dict[str, list[H4ScoreSnapshotRow]] = defaultdict(list)
    for row in heldout:
        groups[row.event_family_id].append(row)
    return dict(groups)


def _power_category(brier_ci: Mapping[str, Any]) -> str:
    if brier_ci.get("status") != "OK":
        return "UNAVAILABLE"
    upper_text = brier_ci.get("ci_high")
    if upper_text is None:
        return "UNAVAILABLE"
    upper = to_float64_json_canonical(upper_text)
    threshold = to_float64_json_canonical(H4_BRIER_PRACTICAL_THRESHOLD)
    if upper > threshold:
        return "POSITIVE_EDGE_PLAUSIBLE"
    lower_text = brier_ci.get("ci_low")
    lower = to_float64_json_canonical(lower_text) if lower_text is not None else None
    if lower is not None and lower > 0.0:
        return "POSITIVE_EDGE_PLAUSIBLE"
    if upper <= threshold and (lower is None or lower <= 0.0):
        if lower is not None and upper <= threshold and lower <= 0.0 < upper:
            return "INCONCLUSIVE"
        return "NEGATIVE_EDGE"
    return "INCONCLUSIVE"


def _serialize_canonical_deltas(deltas: Mapping[str, Any]) -> dict[str, str]:
    return {
        key: float64_json_text(to_float64_json_canonical(value)) for key, value in deltas.items()
    }


def evaluate_h4_statistical_power(
    *,
    heldout_score_rows: Sequence[H4ScoreSnapshotRow],
    canonical_heldout_deltas: Mapping[str, Any],
    comparable_labelled_priced_count: int | None,
    frozen_selected_candidate: str,
    snapshot_provenance: Mapping[str, Any] | None = None,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
) -> dict[str, Any]:
    artifact_binding = assert_phase45_artifact_identity(phase45_report_root=phase45_report_root)
    assert_frozen_city_pooling_policy(frozen_selected_candidate)
    if not heldout_score_rows:
        raise ValueError("H4 requires non-empty snapshot-bound score rows")

    deltas = _serialize_canonical_deltas(canonical_heldout_deltas)
    decimal_comparison = build_h4_decimal_comparison_report(
        heldout_score_rows,
        canonical_heldout_deltas,
    )
    try:
        verify_h4_float64_point_deltas_match_canonical(heldout_score_rows, canonical_heldout_deltas)
    except H4Float64ReproductionRefusal as refusal:
        diagnostic = refusal.diagnostic
        return {
            "status": diagnostic["status"],
            "float64_reproduction": diagnostic,
            "decimal_comparison": decimal_comparison,
            "comparable_labelled_priced_count": comparable_labelled_priced_count,
            "heldout_deltas_from_canonical_final_logic": deltas,
            "power_category": "UNAVAILABLE",
            "controlled_train_only_reconstruction_at_snapshot_materialization": True,
            "report_evaluation_refit": False,
            "bootstrap_refit": False,
            "policy_reselection": False,
            "reconstruction_provenance": {
                "bootstrap_scoring_source": "REFUSED_FLOAT64_REPRODUCTION_PROTOCOL_CONFLICT",
                "canonical_deltas_source": "SNAPSHOT_BOUND_COMPARABLE_ROWS",
                "incremental_comparator_fit_scope": "TRAIN_CHRONOLOGICAL_ONLY",
                "incremental_comparator_fit_location": "SNAPSHOT_MATERIALIZER_ONLY",
                "phase45_artifact_binding": dict(artifact_binding),
                "pooling_policy": frozen_selected_candidate,
                "pooling_policy_asserted": True,
                "pooling_policy_source": "FROZEN_PHASE45_VALIDATION_SELECTED",
                "snapshot_materializer": H4_SNAPSHOT_MATERIALIZER_NAME,
                "heldout_comparable_scope": "test",
                **dict(snapshot_provenance or {}),
            },
            "selected_candidate": frozen_selected_candidate,
        }

    groups = _score_row_groups(heldout_score_rows)
    bootstrap = bootstrap_incremental_metrics(groups)
    brier_ci = bootstrap[H4_TARGET_DELTA_BRIER]["bootstrap_ci"]
    category = _power_category(brier_ci)
    point_brier = heldout_incremental_delta_brier_float64(heldout_score_rows)
    point_logloss = heldout_incremental_delta_logloss_float64(heldout_score_rows)
    provenance = dict(snapshot_provenance or {})
    artifact_binding = dict(artifact_binding)
    return {
        "bootstrap": {
            "method": "event_family_canonical_event_key_clustered",
            "replications": POSTMORTEM_BOOTSTRAP_REPLICATIONS,
            "seed": POSTMORTEM_BOOTSTRAP_SEED,
        },
        "comparable_labelled_priced_count": comparable_labelled_priced_count,
        "decimal_comparison": decimal_comparison,
        "event_family_cluster_count": len(groups),
        "float64_point_deltas": {
            H4_TARGET_DELTA_BRIER: None if point_brier is None else float64_json_text(point_brier),
            H4_TARGET_DELTA_LOGLOSS: None
            if point_logloss is None
            else float64_json_text(point_logloss),
        },
        "heldout_deltas_from_canonical_final_logic": deltas,
        "metrics": bootstrap,
        "controlled_train_only_reconstruction_at_snapshot_materialization": True,
        "report_evaluation_refit": False,
        "bootstrap_refit": False,
        "policy_reselection": False,
        "orientation": {
            "delta_positive_means": "improvement",
            "formula": (
                "market_only_baseline_loss_minus_market_forecast_loss "
                "(market_only_loss minus train_fit_market_forecast_loss)"
            ),
        },
        "power_category": category,
        "practical_threshold": str(H4_BRIER_PRACTICAL_THRESHOLD),
        "representation_contract": {
            "decimal_diagnostic_blocks_classification": False,
            "decimal_diagnostic_role": "independent_high_precision_comparison_report_only",
            "float64_json_exact_match": True,
            "phase45_final_json_sha256": artifact_binding["phase45_final_json_sha256"],
            "phase45_method_contract_json_sha256": artifact_binding[
                "phase45_method_contract_json_sha256"
            ],
            "representation": "float64_json_exact_no_tolerance",
        },
        "status": "COMPLETE",
        "reconstruction_provenance": {
            "bootstrap_scoring_source": "SNAPSHOT_BOUND_FIXED_PREDICTIONS_NO_REFIT_FLOAT64",
            "canonical_deltas_source": "SNAPSHOT_BOUND_COMPARABLE_ROWS",
            "incremental_comparator_fit_scope": "TRAIN_CHRONOLOGICAL_ONLY",
            "incremental_comparator_fit_location": "SNAPSHOT_MATERIALIZER_ONLY",
            "phase45_artifact_binding": dict(artifact_binding),
            "pooling_policy": frozen_selected_candidate,
            "pooling_policy_asserted": True,
            "pooling_policy_source": "FROZEN_PHASE45_VALIDATION_SELECTED",
            "snapshot_materializer": H4_SNAPSHOT_MATERIALIZER_NAME,
            "heldout_comparable_scope": "test",
            **provenance,
        },
        "selected_candidate": frozen_selected_candidate,
    }
