"""Phase 4 deterministic QC + market-only + final held-out report artifacts.

Writes only to a caller-selected Phase 4 output root. Never under the frozen
correction namespace. Paths in serialized payloads stay relative / root-safe.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from weather_alpha.phase4.analysis import (
    evaluate_market_only_stages,
    evaluate_phase4_final_analysis,
)
from weather_alpha.phase4.baseline import (
    PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    FrozenBaselineBinding,
    bind_frozen_baseline,
)
from weather_alpha.phase4.corpus import load_frozen_research_corpus
from weather_alpha.phase4.method_contract import (
    load_prespecified_method_contract,
    serialize_method_contract,
)
from weather_alpha.phase4.qc import build_phase4_qc
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots

_HISTORICAL_ROOT = Path("data/phase35/historical")


@dataclass(frozen=True, slots=True)
class Phase4ReportArtifacts:
    output_root: Path
    baseline_freeze_file_sha256: str
    qc_json_path: Path
    analysis_json_path: Path
    report_md_path: Path
    method_contract_json_path: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "analysis_json": self.analysis_json_path.name,
            "baseline_freeze_file_sha256": self.baseline_freeze_file_sha256,
            "method_contract_json": self.method_contract_json_path.name,
            "qc_json": self.qc_json_path.name,
            "report_md": self.report_md_path.name,
        }


@dataclass(frozen=True, slots=True)
class Phase4FinalReportArtifacts:
    output_root: Path
    baseline_freeze_file_sha256: str
    qc_json_path: Path
    analysis_json_path: Path
    final_json_path: Path
    final_md_path: Path
    method_contract_json_path: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "analysis_json": self.analysis_json_path.name,
            "baseline_freeze_file_sha256": self.baseline_freeze_file_sha256,
            "final_json": self.final_json_path.name,
            "final_md": self.final_md_path.name,
            "method_contract_json": self.method_contract_json_path.name,
            "qc_json": self.qc_json_path.name,
        }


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
            "refusing to write Phase4 reports under frozen correction namespace / historical root"
        )
    return resolved


def _canonical_dumps(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    assert_text_has_no_machine_roots(encoded)
    return encoded


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_canonical_dumps(payload), encoding="utf-8")


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _stable_key(key: str) -> tuple[int, int | str]:
    try:
        return (0, int(key))
    except ValueError:
        return (1, key)


def _flatten_record(obj: dict[str, Any]) -> dict[str, Any]:
    """Flatten one-level status/value wrappers into scalar CSV columns."""

    out: dict[str, Any] = {}
    for key in sorted(obj):
        val = obj[key]
        if isinstance(val, dict):
            for sub_key in sorted(val):
                out[f"{key}_{sub_key}"] = val[sub_key]
        else:
            out[key] = val
    return out


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for row in rows for key in row})
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(
        buf,
        fieldnames=fieldnames,
        lineterminator="\n",
        extrasaction="raise",
    )
    if fieldnames:
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_cell(row.get(key)) for key in fieldnames})
        text = buf.getvalue()
    else:
        text = "\n"
    assert_text_has_no_machine_roots(text)
    if not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")


def _distribution_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": key, "value": payload[key]} for key in sorted(payload, key=_stable_key)]


def _keyed_metrics_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in sorted(payload, key=_stable_key):
        row: dict[str, Any] = {"key": key}
        row.update(_flatten_record(payload[key]))
        rows.append(row)
    return rows


def _robustness_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for group in ("by_city", "by_month", "track_b_vs_track_c"):
        block = payload.get(group) or {}
        if not isinstance(block, dict):
            continue
        for key in sorted(block, key=_stable_key):
            row: dict[str, Any] = {"group": group, "key": key}
            row.update(_flatten_record(block[key]))
            rows.append(row)
    left = payload.get("left_censored_exclusion") or {}
    if isinstance(left, dict):
        for key in sorted(left, key=_stable_key):
            val = left[key]
            row = {"group": "left_censored_exclusion", "key": key}
            if isinstance(val, dict):
                row.update(_flatten_record(val))
            else:
                row["value"] = val
            rows.append(row)
    for item in payload.get("probability_bins_min_samples") or []:
        if not isinstance(item, dict):
            continue
        row = {
            "group": "probability_bins_min_samples",
            "key": item.get("bin", ""),
        }
        row.update(_flatten_record(item))
        rows.append(row)
    for flag in (
        "market_only_not_forecast_market_evidence",
        "no_p_hacking",
        "no_threshold_selection",
        "predeclared_min_bin_samples",
    ):
        if flag in payload:
            rows.append({"group": "flags", "key": flag, "value": payload[flag]})
    return rows


def _taxonomy_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in sorted(payload, key=_stable_key):
        val = payload[key]
        if isinstance(val, dict):
            if not val:
                rows.append({"name": key, "value": ""})
            else:
                for sub_key in sorted(val, key=_stable_key):
                    rows.append({"name": f"{key}.{sub_key}", "value": val[sub_key]})
        else:
            rows.append({"name": key, "value": val})
    return rows


def _table_csv_rows(name: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
    if name.endswith("_outcome_rate_bins"):
        return [dict(row) for row in payload.get("rows") or []]
    if name in {
        "qc_city_distribution",
        "qc_month_distribution",
        "qc_checkpoint_distribution",
    }:
        return _distribution_rows(payload)
    if name == "qc_market_history_missing_taxonomy":
        return _taxonomy_rows(payload)
    if name in {
        "event_relative_market_quality",
        "held_out_event_relative_market_quality",
    }:
        return _keyed_metrics_rows(payload)
    if name == "held_out_robustness":
        return _robustness_rows(payload)
    if name == "hypothesis_inventory":
        return [dict(row) for row in payload.get("hypotheses") or []]
    # overall metrics, t0 availability, final_conclusion: one flattened row
    return [_flatten_record(payload)]


def _write_table(tables: Path, name: str, payload: dict[str, Any]) -> None:
    _write_json(tables / f"{name}.json", payload)
    _write_csv(tables / f"{name}.csv", _table_csv_rows(name, payload))


def _binding_identity(binding: FrozenBaselineBinding) -> dict[str, Any]:
    # Relative canonical fields only — never absolute machine paths.
    return {
        "AUTHORITATIVE_PUBLICATION_FILE_SHA256": binding.authoritative_publication_file_sha256,
        "CANONICAL_CORRECTION_NAMESPACE": binding.canonical_namespace,
        "CORRECTION_LINEAGE_FILE_SHA256": binding.lineage_file_sha256,
        "CORRECTION_MANIFEST_FILE_SHA256": binding.manifest_file_sha256,
        "CORRECTION_PROGRESS_FILE_SHA256": binding.progress_file_sha256,
        "CORRECTION_RECEIPT_FILE_SHA256": binding.receipt_file_sha256,
        "FREEZE_FILE_SHA256": binding.freeze_file_sha256,
        "PARENT_ECMWF_NAMESPACE": binding.parent_ecmwf_namespace,
        "V2_CANONICAL_SHA256": binding.v2_canonical_sha256,
    }


def render_phase4_markdown(
    *,
    baseline: dict[str, Any],
    qc: dict[str, Any],
    analysis: dict[str, Any],
) -> str:
    unavailable = analysis.get("controlled_unavailable") or {}
    lines = [
        "# phase4_qc_market_only_analysis",
        "",
        "## MEASURED DATA",
        f"- FREEZE_FILE_SHA256={baseline.get('FREEZE_FILE_SHA256')}",
        f"- CANONICAL_CORRECTION_NAMESPACE={baseline.get('CANONICAL_CORRECTION_NAMESPACE')}",
        f"- qc_row_count={qc.get('row_count')}",
        f"- accepted_event_family_count={qc.get('accepted_event_family_count')}",
        f"- stages_evaluated={analysis.get('stages_evaluated')}",
        f"- held_out_test_evaluated={analysis.get('held_out_test_evaluated')}",
        "",
        "## MODEL OUTPUT",
        "- market_only exploratory and validation metrics computed",
        "- event-relative checkpoint market quality tabulated separately from T0",
        "",
        "## ASSUMPTIONS",
        "- historical CLOB prices remain DESCRIPTIVE_ONLY",
        "- chronological split by unique event_date (60/20/20) declared before results",
        "- Wilson intervals use fixed z=1.959963984540054",
        "",
        "## MISSING DATA",
        f"- forecast_only={unavailable.get('forecast_only')}",
        f"- forecast_market_disagreement={unavailable.get('forecast_market_disagreement')}",
        f"- market_history_missing_taxonomy={qc.get('market_history_missing_taxonomy')}",
        "",
        "## INFERENCES",
        "- no final Phase 4 conclusion in this pass",
        "- held-out test partition intentionally unevaluated",
        "",
        "## LIMITATIONS",
        "- FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY",
        "- HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
        "- no execution, fills, or PnL",
        "",
    ]
    text = "\n".join(lines)
    assert_text_has_no_machine_roots(text)
    return text if text.endswith("\n") else text + "\n"


def render_phase4_final_markdown(
    *,
    baseline: dict[str, Any],
    qc: dict[str, Any],
    analysis: dict[str, Any],
) -> str:
    unavailable = analysis.get("controlled_unavailable") or {}
    conclusion = analysis.get("final_conclusion") or {}
    test_stage = (analysis.get("stages") or {}).get("test") or {}
    overall = test_stage.get("overall") or {}
    robustness = analysis.get("robustness") or {}
    lines = [
        "# phase4_final_research_report",
        "",
        "## MEASURED DATA",
        f"- FREEZE_FILE_SHA256={baseline.get('FREEZE_FILE_SHA256')}",
        f"- V2_CANONICAL_SHA256={baseline.get('V2_CANONICAL_SHA256')}",
        f"- AUTHORITATIVE_PUBLICATION_FILE_SHA256="
        f"{baseline.get('AUTHORITATIVE_PUBLICATION_FILE_SHA256')}",
        f"- CANONICAL_CORRECTION_NAMESPACE={baseline.get('CANONICAL_CORRECTION_NAMESPACE')}",
        f"- CORRECTION_MANIFEST_FILE_SHA256={baseline.get('CORRECTION_MANIFEST_FILE_SHA256')}",
        f"- CORRECTION_RECEIPT_FILE_SHA256={baseline.get('CORRECTION_RECEIPT_FILE_SHA256')}",
        f"- CORRECTION_LINEAGE_FILE_SHA256={baseline.get('CORRECTION_LINEAGE_FILE_SHA256')}",
        f"- CORRECTION_PROGRESS_FILE_SHA256={baseline.get('CORRECTION_PROGRESS_FILE_SHA256')}",
        f"- PARENT_ECMWF_NAMESPACE={baseline.get('PARENT_ECMWF_NAMESPACE')}",
        f"- qc_row_count={qc.get('row_count')}",
        f"- held_out_test_evaluated={analysis.get('held_out_test_evaluated')}",
        f"- held_out_test_row_count={analysis.get('held_out_test_row_count')}",
        f"- held_out_scored_labelled_priced_count={test_stage.get('scored_labelled_priced_count')}",
        f"- held_out_overall_sample_count={overall.get('sample_count')}",
        f"- stages_evaluated={analysis.get('stages_evaluated')}",
        "",
        "## MODEL OUTPUT",
        "- market-only exploratory, validation, and held-out TEST metrics computed",
        "- held-out robustness: city/month, track B vs C, left-censored exclusion, "
        f"probability bins with predeclared min samples="
        f"{robustness.get('predeclared_min_bin_samples')}",
        "- market-only scores are descriptive only and are NOT forecast-market signal evidence",
        "",
        "## ASSUMPTIONS",
        "- historical CLOB prices remain DESCRIPTIVE_ONLY",
        "- chronological split by unique event_date (60/20/20) declared before results",
        "- no threshold selection or p-hacking on held-out",
        "- research-only; no execution, fills, or PnL",
        "",
        "## MISSING DATA",
        f"- forecast_only={unavailable.get('forecast_only')}",
        f"- forecast_market_disagreement={unavailable.get('forecast_market_disagreement')}",
        f"- signed_disagreement={unavailable.get('signed_disagreement')}",
        f"- abs_disagreement={unavailable.get('abs_disagreement')}",
        f"- directionality={unavailable.get('directionality')}",
        f"- forecast_residuals={unavailable.get('forecast_residuals')}",
        f"- incremental_information={unavailable.get('incremental_information')}",
        "",
        "## INFERENCES",
        f"- final_conclusion={conclusion.get('decision')}",
        f"- basis={conclusion.get('basis')}",
        "- evidence_limitation=true",
        "- not a claim that temperature forecasts have no value",
        "- market_only_not_forecast_market_signal_evidence=true",
        "",
        "## HYPOTHESIS INVENTORY",
        f"- immutable_in_report_count={len(analysis.get('hypothesis_inventory') or [])}",
        "",
        "## LIMITATIONS",
        "- FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY",
        "- HISTORICAL_CLOB_DESCRIPTIVE_ONLY",
        "- primary incremental forecast-vs-market hypothesis unevaluable on frozen evidence",
        "- no execution, fills, or PnL",
        "",
        "## RESEARCH BOUNDARY",
        "- research_only=true",
        "- no_execution=true",
        "",
    ]
    text = "\n".join(lines)
    assert_text_has_no_machine_roots(text)
    return text if text.endswith("\n") else text + "\n"


def _write_shared_tables(
    tables: Path,
    *,
    qc_payload: dict[str, Any],
    analysis_payload: dict[str, Any],
) -> None:
    _write_table(tables, "qc_city_distribution", qc_payload["city_distribution"])
    _write_table(tables, "qc_month_distribution", qc_payload["month_distribution"])
    _write_table(tables, "qc_checkpoint_distribution", qc_payload["checkpoint_distribution"])
    _write_table(
        tables,
        "qc_market_history_missing_taxonomy",
        qc_payload["market_history_missing_taxonomy"],
    )
    _write_table(
        tables,
        "event_relative_market_quality",
        analysis_payload["timing"]["event_relative"]["market_quality_by_checkpoint"],
    )
    _write_table(
        tables,
        "t0_descriptive_availability",
        analysis_payload["timing"]["market_relative_t0"],
    )
    for stage_name, stage_payload in analysis_payload["stages"].items():
        _write_table(
            tables,
            f"market_only_{stage_name}_overall",
            stage_payload["overall"],
        )
        _write_table(
            tables,
            f"market_only_{stage_name}_outcome_rate_bins",
            {"rows": stage_payload["outcome_rate_by_market_probability_bin"]},
        )


def write_phase4_qc_analysis_reports(
    *,
    output_root: Path,
    correction_namespace: Path | None = None,
) -> Phase4ReportArtifacts:
    """Bind immutable baseline, run QC + market-only analysis, write artifacts."""

    _assert_output_root_allowed(output_root)
    # Immutable baseline direct bind must run before analysis.
    binding = bind_frozen_baseline(correction_namespace)
    corpus = load_frozen_research_corpus(correction_namespace=correction_namespace)
    if corpus.binding.freeze_file_sha256 != binding.freeze_file_sha256:
        raise ValueError("corpus binding freeze sha diverged from direct baseline bind")

    baseline = _binding_identity(binding)
    qc_payload = build_phase4_qc(corpus.rows).as_dict()
    analysis_payload = evaluate_market_only_stages(corpus.rows).as_dict()
    analysis_payload = {
        **analysis_payload,
        "baseline": baseline,
        "data_limitations": list(corpus.data_limitations),
        "price_semantics": "DESCRIPTIVE_ONLY",
    }
    method_contract = load_prespecified_method_contract()

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    qc_path = root / "phase4_qc.json"
    analysis_path = root / "phase4_analysis.json"
    md_path = root / "phase4_report.md"
    method_path = root / "phase4_method_contract.json"
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)

    _write_json(qc_path, {"baseline": baseline, "qc": qc_payload})
    _write_json(analysis_path, analysis_payload)
    method_path.write_text(serialize_method_contract(method_contract), encoding="utf-8")
    assert_text_has_no_machine_roots(method_path.read_text(encoding="utf-8"))
    _write_shared_tables(tables, qc_payload=qc_payload, analysis_payload=analysis_payload)

    md_path.write_text(
        render_phase4_markdown(
            baseline=baseline,
            qc=qc_payload,
            analysis=analysis_payload,
        ),
        encoding="utf-8",
    )

    return Phase4ReportArtifacts(
        output_root=root,
        baseline_freeze_file_sha256=binding.freeze_file_sha256,
        qc_json_path=qc_path,
        analysis_json_path=analysis_path,
        report_md_path=md_path,
        method_contract_json_path=method_path,
    )


def write_phase4_final_reports(
    *,
    output_root: Path,
    correction_namespace: Path | None = None,
) -> Phase4FinalReportArtifacts:
    """Review-approved final path: QC + held-out TEST + immutable conclusion."""

    _assert_output_root_allowed(output_root)
    binding = bind_frozen_baseline(correction_namespace)
    corpus = load_frozen_research_corpus(correction_namespace=correction_namespace)
    if corpus.binding.freeze_file_sha256 != binding.freeze_file_sha256:
        raise ValueError("corpus binding freeze sha diverged from direct baseline bind")

    baseline = _binding_identity(binding)
    qc_payload = build_phase4_qc(corpus.rows).as_dict()
    analysis_payload = evaluate_phase4_final_analysis(corpus.rows).as_dict()
    analysis_payload = {
        **analysis_payload,
        "baseline": baseline,
        "data_limitations": list(corpus.data_limitations),
        "price_semantics": "DESCRIPTIVE_ONLY",
    }
    method_contract = load_prespecified_method_contract()

    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    qc_path = root / "phase4_qc.json"
    analysis_path = root / "phase4_analysis.json"
    final_path = root / "phase4_final.json"
    md_path = root / "phase4_final.md"
    method_path = root / "phase4_method_contract.json"
    tables = root / "tables"
    tables.mkdir(parents=True, exist_ok=True)

    _write_json(qc_path, {"baseline": baseline, "qc": qc_payload})
    # Preserve pre-heldout analysis artifact shape for exploratory/validation only.
    preheldout = evaluate_market_only_stages(corpus.rows).as_dict()
    preheldout = {
        **preheldout,
        "baseline": baseline,
        "data_limitations": list(corpus.data_limitations),
        "price_semantics": "DESCRIPTIVE_ONLY",
    }
    _write_json(analysis_path, preheldout)
    _write_json(final_path, analysis_payload)
    method_path.write_text(serialize_method_contract(method_contract), encoding="utf-8")
    assert_text_has_no_machine_roots(method_path.read_text(encoding="utf-8"))
    _write_shared_tables(tables, qc_payload=qc_payload, analysis_payload=analysis_payload)
    if "robustness" in analysis_payload:
        _write_table(tables, "held_out_robustness", analysis_payload["robustness"])
    if "held_out_timing" in analysis_payload:
        _write_table(
            tables,
            "held_out_event_relative_market_quality",
            analysis_payload["held_out_timing"]["event_relative"]["market_quality_by_checkpoint"],
        )
        _write_table(
            tables,
            "held_out_t0_descriptive_availability",
            analysis_payload["held_out_timing"]["market_relative_t0"],
        )
    _write_table(
        tables,
        "hypothesis_inventory",
        {"hypotheses": analysis_payload["hypothesis_inventory"]},
    )
    _write_table(tables, "final_conclusion", analysis_payload["final_conclusion"])

    md_path.write_text(
        render_phase4_final_markdown(
            baseline=baseline,
            qc=qc_payload,
            analysis=analysis_payload,
        ),
        encoding="utf-8",
    )

    return Phase4FinalReportArtifacts(
        output_root=root,
        baseline_freeze_file_sha256=binding.freeze_file_sha256,
        qc_json_path=qc_path,
        analysis_json_path=analysis_path,
        final_json_path=final_path,
        final_md_path=md_path,
        method_contract_json_path=method_path,
    )
