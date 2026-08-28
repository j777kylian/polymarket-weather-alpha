"""One-time postmortem snapshot materializer (source-bound, staged).

Reconstructs the accepted Phase45 TRAIN-only empirical fit only here because
individual TEST prediction rows were never persisted in Phase45 reports.
Report writers and H2/H4 evaluators consume emitted snapshots only.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from weather_alpha.phase45.analysis import (
    ComparableRow,
    _apply_frozen_probabilities,
    _comparable_rows,
    _forecast_market_analysis,
    _incremental_block,
)
from weather_alpha.phase45.incremental import fit_linear_probability, predict_linear_probability
from weather_alpha.phase45.method_contract import PHASE45_MIN_SAMPLES_PER_POOL
from weather_alpha.phase45.rows import (
    PREHELDOUT_STAGES,
    Phase45HeldoutCorpus,
    Phase45ResearchRow,
    build_phase45_heldout_rows_from_frozen_baseline,
    build_phase45_rows_from_frozen_baseline,
)
from weather_alpha.phase45.validation import apply_selected_policy, fit_train_model
from weather_alpha.postmortem.h1_forecast_target import load_authoritative_phase45_capability
from weather_alpha.postmortem.h2_market_repricing import (
    PHASE45_FROZEN_SELECTED_POLICY,
    H2OutcomeFreeRepricingRow,
    map_outcome_free_repricing_rows,
)
from weather_alpha.postmortem.h3_member_evidence import (
    SourceBoundEnsembleCorpusEvidence,
    load_source_bound_ensemble_member_evidence,
)
from weather_alpha.postmortem.h4_snapshot import (
    H4ScoreSnapshotRow,
    score_snapshot_row_as_dict,
    to_h4_decimal,
)
from weather_alpha.postmortem.method_contract import (
    PHASE45_FINAL_JSON_SHA256,
    PHASE45_METHOD_CONTRACT_JSON_SHA256,
)
from weather_alpha.postmortem.phase45_projection import apply_selected_policy_to_test_features
from weather_alpha.postmortem.phase45_test_features import (
    build_phase45_test_feature_rows_from_frozen_baseline,
)

MATERIALIZE_POSTMORTEM_SOURCE_SNAPSHOTS = "materialize_postmortem_source_snapshots"
DEFAULT_PHASE45_REPORT_ROOT = Path("reports/phase45")

_STAGE_BIND = "STAGE_BIND_FROZEN_CORPUS_AND_PHASE45_ARTIFACTS"
_STAGE_ASSERT_POLICY = "STAGE_ASSERT_FROZEN_SELECTED_POLICY_FROM_PHASE45_ARTIFACT"
_STAGE_TRAIN_FIT = "STAGE_TRAIN_ONLY_EMPIRICAL_FIT"
_STAGE_TEST_PROJECTION = "STAGE_TEST_FORECAST_PROJECTION_BEFORE_LABEL_BINDING"
_STAGE_H2_SNAPSHOT = "STAGE_H2_OUTCOME_FREE_SNAPSHOT"
_STAGE_H4_LABELS = "STAGE_H4_TEST_LABEL_BINDING_AND_COMPARABLE_SNAPSHOT"

_STAGE_ORDER = (
    _STAGE_BIND,
    _STAGE_ASSERT_POLICY,
    _STAGE_TRAIN_FIT,
    _STAGE_TEST_PROJECTION,
    _STAGE_H2_SNAPSHOT,
    _STAGE_H4_LABELS,
)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True, slots=True)
class MaterializationStageGuard:
    """Records strict stage order; tests spy on completed stages."""

    completed: tuple[str, ...] = ()

    def complete(self, stage: str) -> MaterializationStageGuard:
        if stage not in _STAGE_ORDER:
            raise ValueError(f"unknown materialization stage {stage!r}")
        expected_index = len(self.completed)
        if expected_index >= len(_STAGE_ORDER) or _STAGE_ORDER[expected_index] != stage:
            raise ValueError(
                f"materialization stage order violation: expected "
                f"{_STAGE_ORDER[expected_index]!r}, got {stage!r}"
            )
        return MaterializationStageGuard(completed=(*self.completed, stage))

    def assert_before_h4_labels(self, stage: str) -> None:
        if stage == _STAGE_H4_LABELS and _STAGE_H2_SNAPSHOT not in self.completed:
            raise ValueError("H4 label binding refused before H2 outcome-free snapshot")

    def assert_heldout_label_binding_allowed(self) -> None:
        if _STAGE_H2_SNAPSHOT not in self.completed:
            raise ValueError(
                "held-out TEST settlement label binding refused before H2 outcome-free snapshot"
            )


def _bind_heldout_rows_after_h2(
    *,
    correction_namespace: Path | None,
    guard: MaterializationStageGuard,
) -> Phase45HeldoutCorpus:
    guard.assert_heldout_label_binding_allowed()
    return build_phase45_heldout_rows_from_frozen_baseline(
        correction_namespace=correction_namespace,
        authorize_heldout_evaluation=True,
    )


@dataclass(frozen=True, slots=True)
class PostmortemSnapshotBundle:
    h2_repricing_rows: tuple[H2OutcomeFreeRepricingRow, ...]
    h2_probability_provenance: dict[str, Any]
    h4_heldout_score_rows: tuple[H4ScoreSnapshotRow, ...]
    canonical_heldout_deltas: dict[str, Any]
    comparable_labelled_priced_count: int
    frozen_selected_candidate: str
    source_binding: dict[str, Any]
    phase45_artifact_binding: dict[str, str]
    materialization_report: dict[str, Any]
    capability_payload: dict[str, Any]
    ensemble_evidence: SourceBoundEnsembleCorpusEvidence
    preheldout_rows: tuple[Phase45ResearchRow, ...]
    train_validation_rows: tuple[Phase45ResearchRow, ...]
    heldout_rows: tuple[Phase45ResearchRow, ...]
    family_snapshots: dict[str, tuple[Any, ...]]
    market_by_token_checkpoint: dict[tuple[str, int], dict[str, Any]]
    clob_points_by_identity: dict[str, tuple[Any, ...]]


def assert_frozen_selected_policy_from_phase45_artifact(
    phase45_root: Path,
    *,
    corpus_source_binding: Mapping[str, Any],
) -> str:
    """Assert frozen city policy from persisted Phase45 validation artifact only."""

    final_path = phase45_root / "phase45_final.json"
    selected_path = phase45_root / "tables" / "selected_candidate.json"
    validation_path = phase45_root / "probabilization_validation.json"
    for path in (final_path, selected_path, validation_path):
        if not path.is_file():
            raise ValueError(f"missing Phase45 artifact: {path.as_posix()}")

    final = json.loads(final_path.read_text(encoding="utf-8"))
    artifact_binding = final.get("source_binding") or {}
    for key, expected in corpus_source_binding.items():
        if artifact_binding.get(key) != expected:
            raise ValueError(
                f"Phase45 final source_binding mismatch for {key!r}: "
                f"artifact={artifact_binding.get(key)!r} corpus={expected!r}"
            )

    selected_table = json.loads(selected_path.read_text(encoding="utf-8"))
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    selected = str(selected_table.get("selected_candidate") or "")
    validation_selected = str(validation.get("selected_candidate") or "")
    if selected != validation_selected:
        raise ValueError(
            "Phase45 selected_candidate disagreement between tables and validation artifact"
        )
    if selected != PHASE45_FROZEN_SELECTED_POLICY:
        raise ValueError(
            f"postmortem requires frozen policy {PHASE45_FROZEN_SELECTED_POLICY!r}, "
            f"got {selected!r} from Phase45 artifact"
        )
    return selected


def _phase45_artifact_binding(phase45_root: Path) -> dict[str, str]:
    paths = {
        "phase45_final_json_sha256": phase45_root / "phase45_final.json",
        "phase45_method_contract_json_sha256": phase45_root / "phase45_method_contract.json",
        "selected_candidate_json_sha256": phase45_root / "tables" / "selected_candidate.json",
        "probabilization_validation_json_sha256": phase45_root / "probabilization_validation.json",
    }
    return {key: _file_sha256(path) for key, path in paths.items()}


def assert_phase45_aggregate_artifact_binding(
    phase45_root: Path,
) -> dict[str, str]:
    """Fail closed before training if pinned Phase45 aggregate artifacts drift."""

    actual = _phase45_artifact_binding(phase45_root)
    expected = {
        "phase45_final_json_sha256": PHASE45_FINAL_JSON_SHA256,
        "phase45_method_contract_json_sha256": PHASE45_METHOD_CONTRACT_JSON_SHA256,
    }
    for key, expected_hash in expected.items():
        observed = actual.get(key)
        if observed != expected_hash:
            raise ValueError(
                f"Phase45 aggregate artifact binding mismatch for {key}: "
                f"expected={expected_hash} actual={observed}"
            )
    return actual


def _materialize_h4_heldout_score_rows(
    train_comparable: Sequence[ComparableRow],
    heldout_comparable: Sequence[ComparableRow],
) -> tuple[H4ScoreSnapshotRow, ...]:
    """TRAIN-fit incremental comparator pair; persist fixed TEST predictions."""

    train_market_x = [(row.market_probability,) for row in train_comparable]
    train_joint_x = [(row.market_probability, row.forecast_probability) for row in train_comparable]
    train_y = [row.outcome for row in train_comparable]
    market_fit = fit_linear_probability(
        features=train_market_x,
        outcomes=train_y,
        feature_names=("market_probability",),
        min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
    )
    joint_fit = fit_linear_probability(
        features=train_joint_x,
        outcomes=train_y,
        feature_names=("market_probability", "forecast_probability"),
        min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
    )
    held_market_x = [(row.market_probability,) for row in heldout_comparable]
    held_joint_x = [
        (row.market_probability, row.forecast_probability) for row in heldout_comparable
    ]
    baseline_preds = predict_linear_probability(market_fit, held_market_x)
    joint_preds = predict_linear_probability(joint_fit, held_joint_x)
    if baseline_preds is None or joint_preds is None:
        raise ValueError(
            "H4 score snapshot refused: incremental comparator predictions unavailable"
        )
    if len(baseline_preds) != len(heldout_comparable) or len(joint_preds) != len(
        heldout_comparable
    ):
        raise ValueError("H4 score snapshot refused: prediction row count mismatch")

    block = _incremental_block(train_comparable, heldout_comparable)
    if block["market_only_baseline"]["status"] != "OK":
        raise ValueError(
            "H4 score snapshot refused: canonical market_only_baseline block unavailable"
        )
    if block["market_plus_forecast"]["status"] != "OK":
        raise ValueError(
            "H4 score snapshot refused: canonical market_plus_forecast block unavailable"
        )

    rows: list[H4ScoreSnapshotRow] = []
    for comparable, baseline_prediction, joint_prediction in zip(
        heldout_comparable, baseline_preds, joint_preds, strict=True
    ):
        rows.append(
            H4ScoreSnapshotRow(
                event_family_id=comparable.row.event_family_id,
                outcome=comparable.outcome,
                market_probability=to_h4_decimal(comparable.market_probability),
                forecast_probability=to_h4_decimal(comparable.forecast_probability),
                market_only_baseline_prediction=to_h4_decimal(baseline_prediction),
                market_forecast_prediction=to_h4_decimal(joint_prediction),
            )
        )
    return tuple(rows)


def materialize_postmortem_source_snapshots(
    *,
    correction_namespace: Path | None = None,
    phase45_report_root: Path = DEFAULT_PHASE45_REPORT_ROOT,
    authorize_heldout_evaluation: bool = False,
    stage_guard: MaterializationStageGuard | None = None,
) -> PostmortemSnapshotBundle:
    if not authorize_heldout_evaluation:
        raise ValueError(
            "refusing postmortem snapshot materialization without authorize_heldout_evaluation=True"
        )

    guard = stage_guard or MaterializationStageGuard()
    stages_completed: list[dict[str, Any]] = []

    from weather_alpha.phase4.corpus import load_frozen_research_corpus
    from weather_alpha.phase45.reports import build_market_map_from_phase4_rows
    from weather_alpha.postmortem.clob_points import load_corrected_clob_points_by_identity

    train_val = build_phase45_rows_from_frozen_baseline(correction_namespace=correction_namespace)
    test_features = build_phase45_test_feature_rows_from_frozen_baseline(
        correction_namespace=correction_namespace,
    )
    binding = dict(train_val.binding.as_dict())
    guard = guard.complete(_STAGE_BIND)
    stages_completed.append(
        {
            "stage": _STAGE_BIND,
            "corpus_source_binding_keys": sorted(binding.keys()),
            "train_validation_row_count": len(train_val.rows),
            "test_feature_row_count": len(test_features.rows),
            "heldout_row_count": 0,
            "settlement_labels_bound_for_test": False,
        }
    )

    phase45_root = phase45_report_root.resolve()
    artifact_binding = assert_phase45_aggregate_artifact_binding(phase45_root)
    frozen_selected = assert_frozen_selected_policy_from_phase45_artifact(
        phase45_root,
        corpus_source_binding=binding,
    )
    guard = guard.complete(_STAGE_ASSERT_POLICY)
    stages_completed.append(
        {
            "stage": _STAGE_ASSERT_POLICY,
            "frozen_selected_candidate": frozen_selected,
            "selected_candidate_source": "PHASE45_VALIDATION_ARTIFACT_NOT_RESELECTED",
        }
    )

    family_snapshots = dict(train_val.family_snapshots)
    family_snapshots.update(test_features.family_snapshots)

    train_only_rows = [row for row in train_val.rows if row.stage == "train"]
    model = fit_train_model(train_val.rows, family_snapshots=family_snapshots)
    guard = guard.complete(_STAGE_TRAIN_FIT)
    stages_completed.append(
        {
            "stage": _STAGE_TRAIN_FIT,
            "fit_scope": "TRAIN_CHRONOLOGICAL_ONLY",
            "train_row_count": len(train_only_rows),
        }
    )

    scored_test = apply_selected_policy_to_test_features(
        model,
        test_features.rows,
        family_snapshots=family_snapshots,
        selected_candidate=frozen_selected,
    )
    guard = guard.complete(_STAGE_TEST_PROJECTION)
    stages_completed.append(
        {
            "stage": _STAGE_TEST_PROJECTION,
            "test_projection_row_count": len(scored_test),
            "settlement_labels_bound_for_projection": False,
        }
    )

    h2_rows = map_outcome_free_repricing_rows(scored_test)
    h2_provenance = {
        "calibration_scope_id": frozen_selected,
        "diagnostic_population": "PHASE45_TEST_ONLY",
        "fit_scope": "TRAIN_CHRONOLOGICAL_ONLY",
        "outcome_labels_used_for_probability": False,
        "pooling_policy": frozen_selected,
        "pooling_policy_source": "FROZEN_PHASE45_VALIDATION_SELECTED",
        "probability_label": "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY",
        "probability_reconstruction": "SNAPSHOT_MATERIALIZER_TRAIN_FIT_TEST_PROJECTION",
        "scoring_scope": "TEST_ONLY",
        "snapshot_materializer": MATERIALIZE_POSTMORTEM_SOURCE_SNAPSHOTS,
    }
    guard = guard.complete(_STAGE_H2_SNAPSHOT)
    stages_completed.append(
        {
            "stage": _STAGE_H2_SNAPSHOT,
            "h2_outcome_free_row_count": len(h2_rows),
            "settlement_fields_in_h2_snapshot": False,
        }
    )

    guard.assert_before_h4_labels(_STAGE_H4_LABELS)
    heldout = _bind_heldout_rows_after_h2(
        correction_namespace=correction_namespace,
        guard=guard,
    )
    all_dates = frozenset(row.event_date for row in train_val.rows) | frozenset(
        row.event_date for row in heldout.rows
    )
    phase4 = load_frozen_research_corpus(
        correction_namespace=correction_namespace,
        allowed_event_dates=all_dates,
    )
    market_map = build_market_map_from_phase4_rows(phase4.rows)

    scored_train_val = _apply_frozen_probabilities(
        model,
        train_val.rows,
        family_snapshots=family_snapshots,
        selected_candidate=frozen_selected,
        stages=("train", "validation"),
    )
    train_comparable = _comparable_rows(
        scored_train_val,
        market_by_token_checkpoint=market_map,
        stage="train",
    )
    heldout_comparable = _comparable_rows(
        apply_selected_policy(
            model,
            heldout.rows,
            family_snapshots=family_snapshots,
            selected_candidate=frozen_selected,
            stages=("test",),
        ),
        market_by_token_checkpoint=market_map,
        stage="test",
    )
    h4_heldout_score_rows = _materialize_h4_heldout_score_rows(
        train_comparable,
        heldout_comparable,
    )
    fma = _forecast_market_analysis(train_comparable, heldout_comparable)
    canonical_deltas = fma["incremental"]["deltas"]
    guard = guard.complete(_STAGE_H4_LABELS)
    stages_completed.append(
        {
            "stage": _STAGE_H4_LABELS,
            "heldout_score_row_count": len(h4_heldout_score_rows),
            "train_comparable_count": len(train_comparable),
            "test_settlement_labels_bound": True,
        }
    )

    parent = Path(train_val.binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = Path.cwd() / parent
    capability = load_authoritative_phase45_capability(
        parent_ecmwf_namespace=parent,
        correction_namespace=Path(train_val.binding.correction_namespace),
        allowed_event_dates=all_dates,
    )
    ensemble_evidence = load_source_bound_ensemble_member_evidence()

    scored_all = _apply_frozen_probabilities(
        model,
        [*train_val.rows, *heldout.rows],
        family_snapshots=family_snapshots,
        selected_candidate=frozen_selected,
        stages=("train", "validation", "test"),
    )
    preheldout = tuple(row for row in scored_all if row.stage in PREHELDOUT_STAGES)

    clob_points = load_corrected_clob_points_by_identity(
        Path(train_val.binding.correction_namespace)
    )

    materialization_report = {
        "materializer": MATERIALIZE_POSTMORTEM_SOURCE_SNAPSHOTS,
        "stage_order": list(_STAGE_ORDER),
        "stages_completed": stages_completed,
        "strict_stage_enforcement": True,
    }

    return PostmortemSnapshotBundle(
        h2_repricing_rows=h2_rows,
        h2_probability_provenance=h2_provenance,
        h4_heldout_score_rows=h4_heldout_score_rows,
        canonical_heldout_deltas=dict(canonical_deltas),
        comparable_labelled_priced_count=int(fma.get("comparable_labelled_priced_count") or 0),
        frozen_selected_candidate=frozen_selected,
        source_binding=binding,
        phase45_artifact_binding=artifact_binding,
        materialization_report=materialization_report,
        capability_payload=capability,
        ensemble_evidence=ensemble_evidence,
        preheldout_rows=preheldout,
        train_validation_rows=tuple(train_val.rows),
        heldout_rows=tuple(heldout.rows),
        family_snapshots=family_snapshots,
        market_by_token_checkpoint=market_map,
        clob_points_by_identity=clob_points,
    )


def write_postmortem_snapshot_artifacts(
    *,
    output_root: Path,
    bundle: PostmortemSnapshotBundle,
) -> dict[str, Path]:
    """Persist snapshot JSON artifacts (new files only)."""

    root = output_root.resolve()
    snap_root = root / "snapshots"
    snap_root.mkdir(parents=True, exist_ok=True)

    h2_payload = {
        "probability_provenance": bundle.h2_probability_provenance,
        "repricing_rows": [
            {
                "checkpoint_lead_hours": row.checkpoint_lead_hours,
                "city": row.city,
                "clob_identity": row.clob_identity,
                "decision_ts": row.decision_ts.isoformat(),
                "event_date": row.event_date,
                "event_family_id": row.event_family_id,
                "forecast_probability": row.forecast_probability,
                "stage": row.stage,
                "token_id": row.token_id,
            }
            for row in bundle.h2_repricing_rows
        ],
    }
    h4_payload = {
        "canonical_heldout_deltas": bundle.canonical_heldout_deltas,
        "comparable_labelled_priced_count": bundle.comparable_labelled_priced_count,
        "frozen_selected_candidate": bundle.frozen_selected_candidate,
        "heldout_score_rows": [
            score_snapshot_row_as_dict(row) for row in bundle.h4_heldout_score_rows
        ],
        "incremental_comparator": {
            "fit_scope": "TRAIN_CHRONOLOGICAL_ONLY",
            "model": "market_plus_forecast",
            "pooling_policy_source": "FROZEN_PHASE45_VALIDATION_SELECTED",
            "reconstruction": "SNAPSHOT_MATERIALIZER_TRAIN_FIT_TEST_PROJECTION",
        },
    }
    report_payload = {
        **bundle.materialization_report,
        "phase45_artifact_binding": dict(bundle.phase45_artifact_binding),
        "source_binding": dict(bundle.source_binding),
    }

    paths = {
        "h2_outcome_free_projection": snap_root / "h2_outcome_free_projection.json",
        "h4_comparable_score_snapshot": snap_root / "h4_comparable_score_snapshot.json",
        "snapshot_materialization_report": snap_root / "snapshot_materialization_report.json",
    }
    for path, payload in (
        (paths["h2_outcome_free_projection"], h2_payload),
        (paths["h4_comparable_score_snapshot"], h4_payload),
        (paths["snapshot_materialization_report"], report_payload),
    ):
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return paths
