"""Postmortem deterministic report writers (root-safe, no frozen mutation)."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from weather_alpha.phase4.baseline import PHASE4_CANONICAL_CORRECTION_NAMESPACE
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots
from weather_alpha.postmortem.final_report import build_weather_alpha_postmortem_final
from weather_alpha.postmortem.h1_forecast_target import evaluate_h1_forecast_target_quality
from weather_alpha.postmortem.h2_market_repricing import (
    PHASE45_FROZEN_SELECTED_POLICY,
    assert_h2_input_has_no_settlement_fields,
    evaluate_h2_market_repricing,
)
from weather_alpha.postmortem.h3_ensemble_pilot import evaluate_h3_ensemble_pilot
from weather_alpha.postmortem.h4_numerical_contract import build_h4_numerical_contract
from weather_alpha.postmortem.h4_snapshot_reader import (
    assert_canonical_heldout_deltas_match_pinned_phase45_final,
)
from weather_alpha.postmortem.h4_statistical_power import evaluate_h4_statistical_power
from weather_alpha.postmortem.h5_synthesis import build_hypothesis_inventory, decide_postmortem
from weather_alpha.postmortem.method_contract import (
    load_prespecified_method_contract,
    serialize_method_contract,
)
from weather_alpha.postmortem.project_gap import build_project_gap_analysis
from weather_alpha.postmortem.root_cause import build_root_cause_matrix, build_root_cause_ranking
from weather_alpha.postmortem.snapshot_materializer import (
    PostmortemSnapshotBundle,
    materialize_postmortem_source_snapshots,
    write_postmortem_snapshot_artifacts,
)

_HISTORICAL_ROOT = Path("data/phase35/historical")


@dataclass(frozen=True, slots=True)
class PostmortemArtifacts:
    output_root: Path
    forecast_target_quality_json: Path
    forecast_target_quality_md: Path
    market_repricing_json: Path
    market_repricing_md: Path
    ensemble_pilot_json: Path
    ensemble_pilot_md: Path
    statistical_power_json: Path
    statistical_power_md: Path
    h4_numerical_contract_json: Path
    hypothesis_inventory_json: Path
    postmortem_decision_json: Path
    postmortem_decision_md: Path
    root_cause_matrix_json: Path
    root_cause_matrix_csv: Path
    project_gap_analysis_json: Path
    project_gap_analysis_md: Path
    project_gap_matrix_csv: Path
    root_cause_ranking_json: Path
    weather_alpha_postmortem_final_json: Path
    weather_alpha_postmortem_final_md: Path


def _assert_output_root_allowed(output_root: Path) -> Path:
    resolved = output_root.resolve()
    frozen = Path(PHASE4_CANONICAL_CORRECTION_NAMESPACE).resolve()
    historical = _HISTORICAL_ROOT.resolve()
    under_frozen = resolved == frozen or frozen in resolved.parents
    try:
        resolved.relative_to(historical)
        under_historical = True
    except ValueError:
        under_historical = False
    posix = resolved.as_posix()
    if under_frozen or under_historical or PHASE4_CANONICAL_CORRECTION_NAMESPACE in posix:
        raise ValueError(
            "refusing to write postmortem reports under frozen correction namespace / historical root"
        )
    return resolved


def _canonical_dumps(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    assert_text_has_no_machine_roots(encoded)
    return encoded


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_canonical_dumps(payload), encoding="utf-8")


def _write_md(path: Path, lines: list[str]) -> None:
    text = "\n".join(lines) + "\n"
    assert_text_has_no_machine_roots(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row})
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n", extrasaction="raise")
    if fieldnames:
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "" if row.get(key) is None else row[key] for key in fieldnames})
        text = buf.getvalue()
    else:
        text = "\n"
    assert_text_has_no_machine_roots(text)
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")


def _h1_md(payload: dict[str, Any]) -> list[str]:
    return [
        "# Forecast Target Quality (H1)",
        "",
        f"- status={payload.get('status')}",
        f"- endpoint_status={payload.get('endpoint_status')}",
        (
            "- continuous_station_realization_unavailable_locally="
            f"{payload.get('continuous_station_realization_unavailable_locally')}"
        ),
        f"- metrics_invented={payload.get('metrics_invented')}",
        f"- new_collection={payload.get('new_collection')}",
        "",
        "## Methodology",
        "",
        str(payload.get("statement") or ""),
        "",
    ]


def _h2_md(payload: dict[str, Any]) -> list[str]:
    return [
        "# Market Repricing (H2)",
        "",
        f"- supported={payload.get('supported')}",
        f"- supported_horizons={payload.get('supported_horizons')}",
        f"- consistent_direction={payload.get('consistent_direction_across_supported_horizons')}",
        "",
        "## Methodology",
        "",
        "- CORRECTED_DESCRIPTIVE_ONLY CLOB overlay",
        "- No forward fill; no settlement labels",
        "",
    ]


def _h3_md(payload: dict[str, Any]) -> list[str]:
    pilot = payload.get("pilot") or {}
    return [
        "# Ensemble Pilot Feasibility (H3)",
        "",
        f"- feasibility_status={pilot.get('feasibility_status')}",
        f"- feasibility_reason={pilot.get('feasibility_reason')}",
        f"- qualified_local_candidate_count={pilot.get('qualified_local_candidate_count')}",
        f"- ensemble_members_present={pilot.get('ensemble_members_present')}",
        "",
    ]


def _h4_md(payload: dict[str, Any]) -> list[str]:
    deltas = payload.get("heldout_deltas_from_canonical_final_logic") or {}
    contract = payload.get("representation_contract") or {}
    brier = (payload.get("metrics") or {}).get("delta_brier_market_minus_market_forecast") or {}
    ci = brier.get("bootstrap_ci") or {}
    orientation = payload.get("orientation") or {}
    return [
        "# Statistical Power (H4)",
        "",
        f"- status={payload.get('status')}",
        f"- power_category={payload.get('power_category')}",
        f"- practical_threshold={payload.get('practical_threshold')}",
        f"- comparable_labelled_priced_count={payload.get('comparable_labelled_priced_count')}",
        f"- event_family_cluster_count={payload.get('event_family_cluster_count')}",
        f"- orientation_delta_positive_means={orientation.get('delta_positive_means')}",
        (
            "- delta_brier_market_minus_market_forecast="
            f"{deltas.get('delta_brier_market_minus_market_forecast')}"
        ),
        (
            "- delta_log_loss_market_minus_market_forecast="
            f"{deltas.get('delta_log_loss_market_minus_market_forecast')}"
        ),
        f"- bootstrap_ci_95_low={ci.get('ci_low')}",
        f"- bootstrap_ci_95_high={ci.get('ci_high')}",
        f"- bootstrap_median={ci.get('median')}",
        (
            "- P_delta_greater_than_0="
            f"{(brier.get('P_delta_greater_than_0') or {}).get('probability')}"
        ),
        (
            "- P_delta_greater_than_practical_threshold="
            f"{(brier.get('P_delta_greater_than_practical_threshold') or {}).get('probability')}"
        ),
        (f"- phase45_final_json_sha256={contract.get('phase45_final_json_sha256')}"),
        f"- float64_json_exact_match={contract.get('float64_json_exact_match')}",
        f"- decimal_diagnostic_role={contract.get('decimal_diagnostic_role')}",
        "",
    ]


def _decision_md(payload: dict[str, Any]) -> list[str]:
    return [
        "# Postmortem Decision",
        "",
        f"- prespecified_contract_decision={payload.get('prespecified_contract_decision')}",
        f"- prespecified_contract_continue_reasons={payload.get('prespecified_contract_continue_reasons')}",
        f"- decision={payload.get('decision')}",
        f"- decision_authority={payload.get('decision_authority')}",
        f"- frozen_decision_contract_status={payload.get('frozen_decision_contract_status')}",
        f"- decision_overlay_rationale={payload.get('decision_overlay_rationale')}",
        f"- decision_confidence={payload.get('decision_confidence')}",
        f"- credible_authorized_path_established={payload.get('credible_authorized_path_established')}",
        f"- HIGHEST_VALUE_NEXT_EXPERIMENT={payload.get('HIGHEST_VALUE_NEXT_EXPERIMENT')}",
        f"- h4_uncertainty_alone_continues={payload.get('h4_uncertainty_alone_continues')}",
        f"- continue_reasons={payload.get('continue_reasons')}",
        f"- opportunity_cost={payload.get('opportunity_cost')}",
        "",
        "## Re-open evidence",
        "",
        *[f"- {item}" for item in payload.get("re_open_evidence") or []],
        "",
    ]


def _project_gap_md(payload: dict[str, Any]) -> list[str]:
    lines = ["# Project Gap Analysis", ""]
    for gap in payload.get("gaps") or []:
        root_cause = gap.get("root_cause_id")
        suffix = f" [root cause {root_cause}]" if root_cause else ""
        lines.append(f"- {gap['gap_id']}: {gap['local_status']} ({gap['category']}){suffix}")
    lines.extend(
        ["", str((payload.get("hypothetical_competitor_advantage") or {}).get("statement")), ""]
    )
    return lines


def write_postmortem_diagnostics(
    *,
    output_root: Path,
    snapshot: PostmortemSnapshotBundle,
) -> PostmortemArtifacts:
    root = _assert_output_root_allowed(output_root)
    root.mkdir(parents=True, exist_ok=True)
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)

    write_postmortem_snapshot_artifacts(output_root=root, bundle=snapshot)

    contract = load_prespecified_method_contract()
    method_path = root / "postmortem_method_contract.json"
    method_path.write_text(serialize_method_contract(contract), encoding="utf-8")
    h4_numerical_contract = build_h4_numerical_contract()
    _write_json(root / "h4_numerical_contract.json", h4_numerical_contract)

    source_binding = dict(snapshot.source_binding)
    h1 = evaluate_h1_forecast_target_quality(capability_payload=snapshot.capability_payload)
    if snapshot.frozen_selected_candidate != PHASE45_FROZEN_SELECTED_POLICY:
        raise ValueError(
            f"postmortem requires frozen policy {PHASE45_FROZEN_SELECTED_POLICY!r}, "
            f"got {snapshot.frozen_selected_candidate!r}"
        )
    assert_h2_input_has_no_settlement_fields(snapshot.h2_repricing_rows)
    h2 = evaluate_h2_market_repricing(
        repricing_rows=snapshot.h2_repricing_rows,
        clob_points_by_identity=snapshot.clob_points_by_identity,
        probability_provenance=snapshot.h2_probability_provenance,
    )
    h3 = evaluate_h3_ensemble_pilot(
        preheldout_rows=snapshot.preheldout_rows,
    )
    assert_canonical_heldout_deltas_match_pinned_phase45_final(snapshot.canonical_heldout_deltas)
    h4 = evaluate_h4_statistical_power(
        heldout_score_rows=snapshot.h4_heldout_score_rows,
        canonical_heldout_deltas=snapshot.canonical_heldout_deltas,
        comparable_labelled_priced_count=snapshot.comparable_labelled_priced_count,
        frozen_selected_candidate=snapshot.frozen_selected_candidate,
        snapshot_provenance={
            "phase45_artifact_binding": dict(snapshot.phase45_artifact_binding),
            "materialization_report": dict(snapshot.materialization_report),
        },
    )
    inventory = build_hypothesis_inventory(h1=h1, h2=h2, h3=h3, h4=h4)
    decision = decide_postmortem(h1=h1, h2=h2, h3=h3, h4=h4)

    for name, payload in (
        ("forecast_target_quality", h1),
        ("market_repricing", h2),
        ("ensemble_pilot", h3),
        ("statistical_power", h4),
        ("postmortem_decision", decision),
    ):
        payload = {
            **payload,
            "method_contract_version": contract.version,
            "source_binding": source_binding,
        }
        json_path = root / f"{name}.json"
        md_path = root / f"{name}.md"
        _write_json(json_path, payload)
        md_fn = {
            "forecast_target_quality": _h1_md,
            "market_repricing": _h2_md,
            "ensemble_pilot": _h3_md,
            "statistical_power": _h4_md,
            "postmortem_decision": _decision_md,
        }[name]
        _write_md(md_path, md_fn(payload))

    inventory_path = root / "hypothesis_inventory.json"
    _write_json(inventory_path, inventory)

    _write_csv(tables / "h2_horizon_summary.csv", _h2_table_rows(h2))
    _write_csv(tables / "h3_pilot_strata.csv", _h3_table_rows(h3))
    _write_csv(tables / "h4_bootstrap_summary.csv", _h4_table_rows(h4))
    _write_csv(tables / "hypothesis_inventory.csv", inventory["hypotheses"])

    diagnostics_bundle = {
        "decision": decision,
        "h1": h1,
        "h2": h2,
        "h3": h3,
        "h4": h4,
        "h4_numerical_contract": h4_numerical_contract,
        "inventory": inventory,
        "method_contract": contract.as_dict(),
    }
    root_cause_matrix = build_root_cause_matrix(report_root=root, diagnostics=diagnostics_bundle)
    project_gap = build_project_gap_analysis(report_root=root, diagnostics=diagnostics_bundle)
    root_cause_ranking = build_root_cause_ranking(matrix=root_cause_matrix)
    final_report = build_weather_alpha_postmortem_final(
        diagnostics=diagnostics_bundle,
        root_cause_matrix=root_cause_matrix,
        project_gap=project_gap,
        root_cause_ranking=root_cause_ranking,
    )

    _write_json(root / "root_cause_matrix.json", root_cause_matrix)
    _write_json(root / "project_gap_analysis.json", project_gap)
    _write_json(root / "root_cause_ranking.json", root_cause_ranking)
    _write_json(root / "weather_alpha_postmortem_final.json", final_report)
    _write_md(root / "project_gap_analysis.md", _project_gap_md(project_gap))
    _write_md(root / "weather_alpha_postmortem_final.md", final_report["markdown"].splitlines())

    _write_csv(
        tables / "root_cause_matrix.csv",
        [
            {
                "cause_id": cause_id,
                "taxonomy": entry["taxonomy"],
                "classification": entry["classification"],
                "statement": entry["statement"],
                "classification_rationale": entry["classification_rationale"],
            }
            for cause_id, entry in root_cause_matrix["causes"].items()
        ],
    )
    _write_csv(
        tables / "project_gap_matrix.csv",
        [
            {
                "gap_id": gap["gap_id"],
                "root_cause_id": gap.get("root_cause_id"),
                "category": gap["category"],
                "local_status": gap["local_status"],
                "hypothesis_blocked": gap["hypothesis_blocked"],
                "description": gap["description"],
            }
            for gap in project_gap["gaps"]
        ],
    )

    return PostmortemArtifacts(
        output_root=root,
        forecast_target_quality_json=root / "forecast_target_quality.json",
        forecast_target_quality_md=root / "forecast_target_quality.md",
        market_repricing_json=root / "market_repricing.json",
        market_repricing_md=root / "market_repricing.md",
        ensemble_pilot_json=root / "ensemble_pilot.json",
        ensemble_pilot_md=root / "ensemble_pilot.md",
        statistical_power_json=root / "statistical_power.json",
        statistical_power_md=root / "statistical_power.md",
        h4_numerical_contract_json=root / "h4_numerical_contract.json",
        hypothesis_inventory_json=inventory_path,
        postmortem_decision_json=root / "postmortem_decision.json",
        postmortem_decision_md=root / "postmortem_decision.md",
        root_cause_matrix_json=root / "root_cause_matrix.json",
        root_cause_matrix_csv=tables / "root_cause_matrix.csv",
        project_gap_analysis_json=root / "project_gap_analysis.json",
        project_gap_analysis_md=root / "project_gap_analysis.md",
        project_gap_matrix_csv=tables / "project_gap_matrix.csv",
        root_cause_ranking_json=root / "root_cause_ranking.json",
        weather_alpha_postmortem_final_json=root / "weather_alpha_postmortem_final.json",
        weather_alpha_postmortem_final_md=root / "weather_alpha_postmortem_final.md",
    )


def _h2_table_rows(h2: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for horizon, block in sorted((h2.get("horizons") or {}).items()):
        overall = block.get("overall") or {}
        rows.append(
            {
                "horizon_hours": horizon,
                "paired_row_count": block.get("paired_row_count"),
                "pearson": overall.get("pearson_disagreement_delta"),
                "rank": overall.get("rank_disagreement_delta"),
                "directional_hit_rate": (overall.get("directional_hit") or {}).get("hit_rate"),
                "slope_standardized": (overall.get("ols_standardized_slope") or {}).get(
                    "slope_standardized_disagreement"
                ),
                "slope_ci_low": (overall.get("slope_bootstrap_ci") or {}).get("ci_low"),
                "slope_ci_high": (overall.get("slope_bootstrap_ci") or {}).get("ci_high"),
            }
        )
    return rows


def _h3_table_rows(h3: dict[str, Any]) -> list[dict[str, Any]]:
    pilot = h3.get("pilot") or {}
    rows: list[dict[str, Any]] = []
    for city, block in sorted((pilot.get("strata") or {}).items()):
        rows.append({"city": city, **block})
    return rows


def _h4_table_rows(h4: dict[str, Any]) -> list[dict[str, Any]]:
    metrics = h4.get("metrics") or {}
    brier = metrics.get("delta_brier_market_minus_market_forecast") or {}
    logloss = metrics.get("delta_log_loss_market_minus_market_forecast") or {}
    brier_ci = brier.get("bootstrap_ci") or {}
    logloss_ci = logloss.get("bootstrap_ci") or {}
    return [
        {
            "metric": "delta_brier_market_minus_market_forecast",
            "mean": brier_ci.get("mean"),
            "median": brier_ci.get("median"),
            "ci_low": brier_ci.get("ci_low"),
            "ci_high": brier_ci.get("ci_high"),
            "P_delta_gt_0": (brier.get("P_delta_greater_than_0") or {}).get("probability"),
            "P_delta_gt_threshold": (
                brier.get("P_delta_greater_than_practical_threshold") or {}
            ).get("probability"),
            "power_category": h4.get("power_category"),
            "status": h4.get("status"),
        },
        {
            "metric": "delta_log_loss_market_minus_market_forecast",
            "mean": logloss_ci.get("mean"),
            "median": logloss_ci.get("median"),
            "ci_low": logloss_ci.get("ci_low"),
            "ci_high": logloss_ci.get("ci_high"),
            "P_delta_gt_0": None,
            "P_delta_gt_threshold": None,
            "power_category": h4.get("power_category"),
            "status": h4.get("status"),
        },
    ]


def write_postmortem_diagnostics_from_frozen_baseline(
    *,
    output_root: Path,
    correction_namespace: Path | None = None,
    authorize_heldout_evaluation: bool = False,
) -> PostmortemArtifacts:
    if not authorize_heldout_evaluation:
        raise ValueError(
            "refusing postmortem held-out diagnostics without authorize_heldout_evaluation=True"
        )
    snapshot = materialize_postmortem_source_snapshots(
        correction_namespace=correction_namespace,
        authorize_heldout_evaluation=True,
    )
    return write_postmortem_diagnostics(output_root=output_root, snapshot=snapshot)
