"""V2-aware production freeze adapter tests. Temp fixtures only; no real freeze.

Does not contact providers, mutate historical correction artifacts, or execute
freeze against real correction paths. Failure-only: real unmocked
offline_v2_corpus_audit; no fabricated readiness / success freeze writes.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

import weather_alpha.phase35.full_collection.freeze as freeze_mod
from weather_alpha.cli import main
from weather_alpha.phase35.full_collection.clob_contract import canonical_clob_identity
from weather_alpha.phase35.full_collection.correction_recovery import (
    CorrectionOverlayService,
    create_correction_authorization_receipt,
    create_correction_recovery_manifest,
)
from weather_alpha.phase35.full_collection.freeze import (
    V2_FREEZE_ARTIFACT_NAME,
    DatasetFreezeStatus,
    build_production_v2_dataset_freeze,
    derive_v2_audit_publication_bind_context,
    is_phase35b_v2_production_freeze_namespace,
    preflight_production_v2_dataset_freeze,
)
from weather_alpha.phase35.full_collection.manifest import payload_sha256
from weather_alpha.phase35.full_collection.policy import (
    CORRECTION_RAW_STORAGE_NAMESPACE,
    RECOVERY_RAW_STORAGE_NAMESPACE,
    V2_CORRECTION_TARGET_COUNT,
)
from weather_alpha.phase35.full_collection.provenance import persist_raw_atomically
from weather_alpha.phase35.full_collection.v2_audit_publication import (
    V2AuditPublicationStatus,
    publish_v2_authoritative_audit,
    v2_audit_publication_dir,
)
from weather_alpha.phase35.full_collection.v2_protocol import offline_v2_corpus_audit

_REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_CORRECTION = (
    _REPO_ROOT / "data/phase35/historical/corrections/phase35-clob-correction-738f3d48dd0f"
)
CORRECTION_COMMIT = "v2-freeze-test-commit-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
CORRECTED_AUDIT_VIEW_NAME = "corrected_audit_view"
V2_FREEZE_NAME = "phase35_v2_dataset_freeze.json"
CANONICAL_CORRECTION_ROOT = Path(CORRECTION_RAW_STORAGE_NAMESPACE.rstrip("/"))
PARENT_COLLECTION_ID = "synthetic-parent-collection"
FIRST_RECOVERY_ID = "synthetic-first-recovery"


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        rows[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _canonical_sha256(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ledger_line(
    *,
    identity: str,
    market: str,
    start_ts: int,
    end_ts: int,
    classification: str,
    collection_id: str,
    content_sha256: str | None = None,
    stable_raw_provenance_path: str | None = None,
) -> str:
    row = {
        "attempt_number": 1,
        "attempt_timestamp_utc": "2026-05-19T12:00:00+00:00",
        "canonical_request_identity": identity,
        "collection_id": collection_id,
        "collection_status": None,
        "content_sha256": content_sha256,
        "endpoint": "https://clob.polymarket.com/prices-history",
        "error_class": None,
        "error_detail": None,
        "hash_algorithm": "sha256",
        "http_method": "GET",
        "http_status": 200 if classification == "SUCCESS" else 400,
        "latency_ms": 1.0,
        "normalized_request_parameters": {
            "fidelity": 60,
            "market": market,
            "startTs": start_ts,
            "endTs": end_ts,
        },
        "parser_schema_version": "phase35-full-collection-parser-v1",
        "provider": "polymarket_clob",
        "result_classification": classification,
        "retry_after_seconds": None,
        "stable_raw_provenance_path": stable_raw_provenance_path,
    }
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


def _write_synthetic_parent_collection(root: Path) -> Path:
    namespace = root / "data/phase35/historical/collections" / PARENT_COLLECTION_ID
    namespace.mkdir(parents=True)
    _write_json(namespace / "parsed" / "ecmwf.json", [])
    _write_json(namespace / "plans" / "ecmwf_cell_map.json", {})
    (namespace / "ledger.jsonl").write_text("", encoding="utf-8")
    return namespace


def _write_synthetic_first_recovery(root: Path) -> Path:
    start_ts = 1_748_000_000
    end_ts = 1_748_100_000
    wrong_token = "tok-wrong"
    correct_token = "tok-family"
    wrong_identity = canonical_clob_identity(
        market=wrong_token, start_ts=start_ts, end_ts=end_ts, fidelity=60
    )
    namespace = root / RECOVERY_RAW_STORAGE_NAMESPACE / FIRST_RECOVERY_ID
    (namespace / "events").mkdir(parents=True)
    (namespace / "plans").mkdir(parents=True)
    (namespace / "parsed").mkdir(parents=True)
    families = [
        {
            "event_family_id": "fam-a",
            "date": "2026-05-19",
            "city": "london",
            "station": "EGLC",
            "timezone_name": "UTC",
            "yes_token_ids": [correct_token],
            "has_settlement": True,
        }
    ]
    _write_json(namespace / "events" / "accepted.json", families)
    _write_json(namespace / "expected_cells.json", [])
    cell_map = {
        wrong_identity: [
            {
                "event_family_id": "fam-a",
                "checkpoint": 24,
                "city": "london",
                "date": "2026-05-19",
                "station": "EGLC",
                "month": "2026-05",
            }
        ]
    }
    _write_json(namespace / "plans" / "clob_cell_map.json", cell_map)
    parsed = [
        {
            "identity": wrong_identity,
            "params": {"market": "tok-parsed-lie", "startTs": 1, "endTs": 2, "fidelity": 60},
            "points": [{"observed_at": "2026-05-18T12:00:00+00:00", "price": 0.4}],
            "classification": "SUCCESS",
        }
    ]
    _write_json(namespace / "parsed" / "clob.json", parsed)
    (namespace / "ledger.jsonl").write_text(
        _ledger_line(
            identity=wrong_identity,
            market=wrong_token,
            start_ts=start_ts,
            end_ts=end_ts,
            classification="SUCCESS",
            collection_id=FIRST_RECOVERY_ID,
        )
        + "\n",
        encoding="utf-8",
    )
    _write_json(
        namespace / "recovery_lineage.json",
        {
            "CLOB_WINDOW_RULE_VERSION": "phase35-clob-window-rule-v1",
            "PARENT_COLLECTION_ID": PARENT_COLLECTION_ID,
            "PARENT_MANIFEST_SHA256": "b" * 64,
            "RECOVERY_ID": FIRST_RECOVERY_ID,
            "RECOVERY_SCOPE": "CLOB_ONLY",
        },
    )
    return namespace


def _seed_correction_overlay(
    namespace: Path,
    *,
    corrected_identity: str,
    family_id: str,
    token: str,
    start_ts: int,
    end_ts: int,
) -> None:
    (namespace / "plans").mkdir(parents=True)
    (namespace / "parsed").mkdir(parents=True)
    cell_map = {
        corrected_identity: [
            {
                "event_family_id": family_id,
                "checkpoint": 24,
                "city": "london",
                "date": "2026-05-19",
                "station": "EGLC",
                "month": "2026-05",
            }
        ]
    }
    _write_json(namespace / "plans" / "clob_cell_map.json", cell_map)
    points = [{"observed_at": "2026-05-18T10:00:00+00:00", "price": 0.55}]
    raw = persist_raw_atomically(
        namespace,
        provider="polymarket_clob_prices_history",
        day="2026-05-19",
        payload={"history": [{"t": 1_747_546_800, "p": 0.55}]},
    )
    parsed = [
        {
            "identity": corrected_identity,
            "params": {
                "market": token,
                "startTs": start_ts,
                "endTs": end_ts,
                "fidelity": 60,
            },
            "points": points,
            "classification": "SUCCESS",
            "schema_status": "ok",
            "stable_raw_provenance_path": raw.stable_path,
            "content_sha256": raw.content_sha256,
        }
    ]
    _write_json(namespace / "parsed" / "clob.json", parsed)
    (namespace / "ledger.jsonl").write_text(
        _ledger_line(
            identity=corrected_identity,
            market=token,
            start_ts=start_ts,
            end_ts=end_ts,
            classification="SUCCESS",
            collection_id=namespace.name,
            content_sha256=raw.content_sha256,
            stable_raw_provenance_path=raw.stable_path,
        )
        + "\n",
        encoding="utf-8",
    )


def _patch_live_executor_commit(monkeypatch: pytest.MonkeyPatch) -> str:
    """Tests chdir into non-git temp roots; keep live resolve_code_commit contract."""

    executor = "freeze-executor-commit-" + ("e" * 40)

    def _resolve(explicit: str | None = None) -> str:
        return explicit or executor

    monkeypatch.setattr(
        "weather_alpha.phase35.full_collection.freeze.resolve_code_commit",
        _resolve,
    )
    return executor


def _fixture_root_for_correction(correction_ns: Path) -> Path:
    depth = len(Path(CORRECTION_RAW_STORAGE_NAMESPACE.rstrip("/")).parts)
    return correction_ns.parents[depth]


def _provenance_digest_for_materialized(
    *,
    materialized_view: Path,
    correction_ns: Path,
    first_recovery: Path,
) -> str:
    wrong_payload = json.loads(
        (materialized_view / "correction_overlay" / "wrong_evidence_preserved.json").read_text(
            encoding="utf-8"
        )
    )
    overlay_identities = {
        str(item) for item in (wrong_payload.get("overlay_identities") or []) if item
    }
    clob_parsed = json.loads((materialized_view / "parsed" / "clob.json").read_text())
    clob_map = json.loads((materialized_view / "plans" / "clob_cell_map.json").read_text())
    bindings = freeze_mod._resolve_and_validate_merged_clob_provenance(
        clob_parsed=[row for row in clob_parsed if isinstance(row, dict)],
        clob_map=clob_map,
        overlay_identities=overlay_identities,
        first_recovery_namespace=first_recovery,
        correction_namespace=correction_ns,
    )
    return freeze_mod._canonical_sha256(
        [
            {
                "identity": identity,
                "source_kind": bindings[identity].source_kind.value,
            }
            for identity in sorted(bindings)
        ]
    )


def _publish_authoritative_v2_audit_for_ready_fixture(
    correction_ns: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, Path]:
    executor = _patch_live_executor_commit(monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    audit_sha = payload_sha256(audit)
    lineage = json.loads((correction_ns / "correction_lineage.json").read_text(encoding="utf-8"))
    manifest = json.loads((correction_ns / "correction-manifest.json").read_text(encoding="utf-8"))
    receipt = json.loads(
        (correction_ns / "correction-authorization.json").read_text(encoding="utf-8")
    )
    first = (
        _fixture_root_for_correction(correction_ns)
        / RECOVERY_RAW_STORAGE_NAMESPACE
        / str(lineage["FIRST_RECOVERY_COLLECTION_ID"])
    )
    with tempfile.TemporaryDirectory(prefix="phase35-v2-publication-bind-") as tmp:
        materialized = Path(tmp) / CORRECTED_AUDIT_VIEW_NAME
        CorrectionOverlayService(
            first_recovery_namespace=first,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=materialized)
        provenance_digest = _provenance_digest_for_materialized(
            materialized_view=materialized,
            correction_ns=correction_ns,
            first_recovery=first,
        )
        bind = derive_v2_audit_publication_bind_context(
            correction_namespace=correction_ns,
            correction_id=correction_ns.name,
            manifest_sha256=payload_sha256(manifest),
            receipt_sha256=payload_sha256(receipt),
            lineage_sha256=payload_sha256(lineage),
            corrected_audit_view=view,
            materialized_view=materialized,
            provenance_digest=provenance_digest,
            audit_source=str(lineage["V2_CORRECTION_AUDIT_SOURCE"]),
            executor_commit=executor,
        )
        result = publish_v2_authoritative_audit(
            correction_namespace=correction_ns,
            audit_payload=audit,
            bind=bind,
        )
    assert result.status is V2AuditPublicationStatus.CREATED, result.reason
    pub_dir = v2_audit_publication_dir(correction_ns, audit_sha)
    return audit_sha, pub_dir


def _build_complete_correction_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, dict[str, str]]:
    """Temp correction under canonical Phase35 correction root (real NOT_YET audit)."""

    monkeypatch.chdir(tmp_path)
    _patch_live_executor_commit(monkeypatch)
    _write_synthetic_parent_collection(tmp_path)
    first = _write_synthetic_first_recovery(tmp_path)
    start_ts = 1_748_000_000
    end_ts = 1_748_100_000
    correct_token = "tok-family"
    correct_identity = canonical_clob_identity(
        market=correct_token, start_ts=start_ts, end_ts=end_ts, fidelity=60
    )
    manifest_path = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=first,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    assert created.correction_id is not None
    receipt_path = tmp_path / "correction-authorization.json"
    create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
        authorized_at=datetime(2026, 8, 20, 12, 1, tzinfo=UTC),
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    correction_id = created.correction_id
    correction_ns = tmp_path / CANONICAL_CORRECTION_ROOT / correction_id
    correction_ns.mkdir(parents=True)
    manifest_dest = correction_ns / "correction-manifest.json"
    receipt_dest = correction_ns / "correction-authorization.json"
    manifest_dest.write_bytes(manifest_path.read_bytes())
    receipt_dest.write_bytes(receipt_path.read_bytes())

    _seed_correction_overlay(
        correction_ns,
        corrected_identity=correct_identity,
        family_id="fam-a",
        token=correct_token,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    lineage = {
        "CORRECTION_CODE_COMMIT": CORRECTION_COMMIT,
        "CORRECTION_ID": correction_id,
        "CORRECTION_MANIFEST_SHA256": created.manifest_sha256,
        "CORRECTION_NAMESPACE": str(receipt["CORRECTION_NAMESPACE"]),
        "CORRECTION_SCOPE": "CLOB_CORRECTION_V2",
        "FIRST_RECOVERY_COLLECTION_ID": FIRST_RECOVERY_ID,
        "REQUEST_POLICY_VERSION": "phase35-full-collection-request-policy-v2",
        "V2_CORRECTION_AUDIT_SOURCE": str(receipt["V2_CORRECTION_AUDIT_SOURCE"]),
    }
    _write_json(correction_ns / "correction_lineage.json", lineage)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    CorrectionOverlayService(
        first_recovery_namespace=first,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)

    progress = {
        "collection_id": correction_id,
        "correction_code_commit": CORRECTION_COMMIT,
        "correction_id": correction_id,
        "correction_namespace": lineage["CORRECTION_NAMESPACE"],
        "first_recovery_collection_id": lineage["FIRST_RECOVERY_COLLECTION_ID"],
        "interrupt_reason": None,
        "manifest_sha256": created.manifest_sha256,
        "stage": "COMPLETE",
        "terminal": True,
        "updated_at": "2026-08-20T12:02:00+00:00",
        "v2_correction_audit_source": lineage["V2_CORRECTION_AUDIT_SOURCE"],
    }
    _write_json(correction_ns / "progress.json", progress)

    audit = offline_v2_corpus_audit(view)
    _write_json(correction_ns / "reports" / "phase35_v2_audit.json", audit)

    hashes = {
        "manifest": created.manifest_sha256 or "",
        "manifest_file": _file_sha256(manifest_dest),
        "receipt": payload_sha256(receipt),
        "receipt_file": _file_sha256(receipt_dest),
        "lineage": payload_sha256(lineage),
        "lineage_file": _file_sha256(correction_ns / "correction_lineage.json"),
        "audit_canonical": _canonical_sha256(audit),
        "audit_file": _file_sha256(correction_ns / "reports" / "phase35_v2_audit.json"),
        "wrong_evidence_file": _file_sha256(
            view / "correction_overlay" / "wrong_evidence_preserved.json"
        ),
        "ledger_file": _file_sha256(correction_ns / "ledger.jsonl"),
    }
    assert lineage["CORRECTION_NAMESPACE"] == f"{CORRECTION_RAW_STORAGE_NAMESPACE}{correction_id}"
    assert (
        correction_ns.resolve() == (tmp_path / CANONICAL_CORRECTION_ROOT / correction_id).resolve()
    )
    return correction_ns, view, hashes


def test_no_fabricated_readiness_helpers_or_audit_mocks_in_module() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    defined = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "_affirmative_v2_audit" not in defined
    assert "_seed_generic_ready_corpus" not in defined
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module)
    assert "unittest.mock" not in imported_modules
    patched_targets: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_patch = (isinstance(func, ast.Name) and func.id == "patch") or (
            isinstance(func, ast.Attribute) and func.attr == "patch"
        )
        if not is_patch:
            continue
        if (
            node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            patched_targets.append(node.args[0].value)
    assert not any("offline_v2_corpus_audit" in target for target in patched_targets)


def test_matching_not_yet_established_v2_audit_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_real = _fingerprint(REAL_CORRECTION) if REAL_CORRECTION.is_dir() else {}
    correction_ns, view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    audit = json.loads(
        (correction_ns / "reports" / "phase35_v2_audit.json").read_text(encoding="utf-8")
    )
    assert audit["PHASE35B_V2_DATASET_READY"] == "NOT_YET_ESTABLISHED"
    assert _canonical_sha256(audit) == _canonical_sha256(offline_v2_corpus_audit(view))

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert result.reason == "v2_dataset_not_ready"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    if REAL_CORRECTION.is_dir():
        assert _fingerprint(REAL_CORRECTION) == before_real


def test_v2_adapter_rejects_caller_selected_corrected_audit_view_param() -> None:
    params = inspect.signature(build_production_v2_dataset_freeze).parameters
    assert "corrected_audit_view" not in params
    assert "correction_namespace" in params


def test_external_corrected_audit_view_cannot_redirect_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    external = tmp_path / "external_unrelated_view"
    external.mkdir(parents=True)
    (external / "correction_overlay").mkdir(parents=True)
    (external / "correction_overlay" / "wrong_evidence_preserved.json").write_text(
        '{"overlay_identities": ["external-only"]}\n',
        encoding="utf-8",
    )
    (external / "correction_overlay" / "original_parsed_clob_snapshot.json").write_text(
        "{}\n",
        encoding="utf-8",
    )

    # Remove lineage-bound derived view; external decoy must not be usable.
    for path in sorted(view.rglob("*"), reverse=True):
        if path.is_file():
            path.unlink()
        elif path.is_dir():
            path.rmdir()
    view.rmdir()
    assert not view.exists()
    assert external.is_dir()

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert result.reason == "missing_corrected_view"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


def test_tampered_correction_lineage_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    lineage_path = correction_ns / "correction_lineage.json"
    lineage = json.loads(lineage_path.read_text(encoding="utf-8"))
    lineage["CORRECTION_CODE_COMMIT"] = "tampered-commit-" + ("c" * 40)
    _write_json(lineage_path, lineage)

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert result.reason in {"lineage_mismatch", "provenance_mismatch"}
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


def test_tampered_v2_audit_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    pub_dir = v2_audit_publication_dir(correction_ns, payload_sha256(audit))
    audit_path = pub_dir / "audit.json"
    tampered = json.loads(audit_path.read_text(encoding="utf-8"))
    tampered["UNRESOLVED_CORRECTION_CLOB_IDENTITY_COUNT"] = 99
    _write_json(audit_path, tampered)

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert result.reason == "authoritative_audit_publication_mismatch"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


def test_v2_freeze_makes_zero_network_calls_on_not_ready_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    import weather_alpha.phase35.full_collection.freeze as freeze_mod

    source = Path(freeze_mod.__file__).read_text(encoding="utf-8")
    assert "httpx" not in source
    assert "requests" not in source
    assert "urllib" not in source
    assert "ReadOnlyHttpClient" not in source
    assert "_authoritative_v2_audit_for_freeze" not in source
    assert "v2_readiness_state" not in source


def test_build_production_v2_dataset_freeze_has_no_readiness_override_params() -> None:
    params = inspect.signature(build_production_v2_dataset_freeze).parameters
    for forbidden in (
        "allow",
        "force",
        "override_ready",
        "dataset_ready",
        "v2_ready",
        "skip_readiness",
        "force_freeze",
        "corrected_audit_view",
    ):
        assert forbidden not in params


def test_cli_phase35_freeze_dataset_routes_v2_and_refuses_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_real = _fingerprint(REAL_CORRECTION) if REAL_CORRECTION.is_dir() else {}
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    collection_root = correction_ns.parent
    collection_id = correction_ns.name
    runner = CliRunner()
    invoked = runner.invoke(
        main,
        [
            "phase35-freeze-dataset",
            "--collection-id",
            collection_id,
            "--collection-root",
            str(collection_root),
        ],
    )
    assert invoked.exit_code == 2, invoked.output
    json_start = invoked.output.find("{")
    assert json_start >= 0, invoked.output
    payload = json.loads(invoked.output[json_start:])
    assert payload.get("DATASET_FREEZE_CREATED") == "NO"
    assert payload.get("status") == "REFUSED"
    assert payload.get("reason") == "v2_dataset_not_ready"
    assert payload.get("CORRECTION_ID") == collection_id
    assert "DATASET_ID" not in payload
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    assert not (correction_ns / "reports" / "phase35_dataset_freeze.json").exists()
    if REAL_CORRECTION.is_dir():
        assert _fingerprint(REAL_CORRECTION) == before_real


def test_classifier_rejects_arbitrary_directory_with_matching_filenames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    decoy = tmp_path / "arbitrary-not-corrections" / "looks-like-correction"
    decoy.mkdir(parents=True)
    _write_json(decoy / "correction-manifest.json", {"CORRECTION_ID": "looks-like-correction"})
    _write_json(decoy / "correction_lineage.json", {"CORRECTION_ID": "looks-like-correction"})
    assert (decoy / "correction-manifest.json").is_file()
    assert (decoy / "correction_lineage.json").is_file()
    assert is_phase35b_v2_production_freeze_namespace(decoy) is False


def test_classifier_rejects_legacy_non_v2_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    legacy = tmp_path / "collections" / "phase35-legacy-collection"
    legacy.mkdir(parents=True)
    _write_json(legacy / "correction-manifest.json", {"note": "filename bait"})
    _write_json(legacy / "correction_lineage.json", {"note": "filename bait"})
    (legacy / "progress.json").write_text("{}\n", encoding="utf-8")
    assert is_phase35b_v2_production_freeze_namespace(legacy) is False

    runner = CliRunner()
    # Legacy path must not enter V2 adapter (no CORRECTION_ID V2 refusal payload).
    invoked = runner.invoke(
        main,
        [
            "phase35-freeze-dataset",
            "--collection-id",
            legacy.name,
            "--collection-root",
            str(legacy.parent),
        ],
    )
    assert invoked.exit_code == 2, invoked.output
    payload = json.loads(invoked.output[invoked.output.find("{") :])
    assert "CORRECTION_ID" not in payload
    assert payload.get("DATASET_ID") == f"phase35-dataset-{legacy.name}"


def test_classifier_accepts_valid_synthetic_canonical_correction_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    assert is_phase35b_v2_production_freeze_namespace(correction_ns) is True
    # Dispatch is V2 but must only refuse (no freeze write).
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.reason == "v2_dataset_not_ready"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


def test_adapter_rejects_copied_valid_files_in_alternate_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    alternate = tmp_path / "stolen-copy" / correction_ns.name
    shutil.copytree(correction_ns, alternate)
    assert (alternate / "correction-manifest.json").is_file()
    assert (alternate / "correction_lineage.json").is_file()

    result = build_production_v2_dataset_freeze(correction_namespace=alternate)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert result.reason == "namespace_mismatch"
    assert not (alternate / "reports" / V2_FREEZE_NAME).exists()
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    assert is_phase35b_v2_production_freeze_namespace(alternate) is False


def test_adapter_rejects_tampered_correction_namespace_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    tampered_ns = f"{CORRECTION_RAW_STORAGE_NAMESPACE}attacker-other-id"
    for name in (
        "correction_lineage.json",
        "correction-authorization.json",
        "progress.json",
    ):
        path = correction_ns / name
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "CORRECTION_NAMESPACE" in payload:
            payload["CORRECTION_NAMESPACE"] = tampered_ns
        if "correction_namespace" in payload:
            payload["correction_namespace"] = tampered_ns
        _write_json(path, payload)

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.dataset_freeze_created is False
    assert result.reason == "namespace_mismatch"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


def test_canonical_physical_namespace_passes_provenance_validation_then_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, _view, _hashes = _build_complete_correction_fixture(tmp_path, monkeypatch)
    assert is_phase35b_v2_production_freeze_namespace(correction_ns) is True
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    # Provenance/physical coherence accepted; authoritative readiness still NOT_YET.
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.reason == "v2_dataset_not_ready"
    assert result.dataset_freeze_created is False
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


_READY_COMMIT = "v2-freeze-ready-commit-" + ("a" * 40)
_READY_PAIRS = (
    ("amsterdam", "EHAM"),
    ("london", "EGLC"),
    ("milan", "LIMC"),
    ("munich", "EDDM"),
    ("paris", "LFPG"),
)
_EVENT_DATE = "2026-05-19"
_START_TS = 1_748_000_000


def _ecmwf_payload_for_event(event_date: str) -> dict[str, object]:
    times = [f"{event_date}T{hour:02d}:00" for hour in range(24)]
    temps = [12.0 + hour * 0.1 for hour in range(24)]
    return {
        "hourly": {"temperature_2m": temps, "time": times},
        "hourly_units": {"temperature_2m": "°C"},
        "timezone": "UTC",
        "utc_offset_seconds": 0,
    }


def _build_v2_freeze_ready_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    include_base_clob_identity: bool = False,
) -> Path:
    """Five-identity COMPLETE correction; in-ns view lacks observations.json."""

    monkeypatch.chdir(tmp_path)
    _patch_live_executor_commit(monkeypatch)
    parent = tmp_path / "data/phase35/historical/collections" / PARENT_COLLECTION_ID
    first = tmp_path / RECOVERY_RAW_STORAGE_NAMESPACE / FIRST_RECOVERY_ID
    families: list[dict[str, Any]] = []
    expected_cells: list[dict[str, Any]] = []
    first_map: dict[str, list[dict[str, Any]]] = {}
    first_parsed: list[dict[str, Any]] = []
    first_ledger: list[str] = []
    ecmwf_parsed: list[dict[str, Any]] = []
    ecmwf_ledger: list[str] = []
    ecmwf_map: dict[str, list[dict[str, Any]]] = {}

    for index, (city, station) in enumerate(_READY_PAIRS):
        fam = f"fam-{index}"
        wrong = f"tok-wrong-{index}"
        correct = f"tok-family-{index}"
        start_ts = _START_TS + index * 10
        end_ts = start_ts + 100_000
        wrong_id = canonical_clob_identity(
            market=wrong, start_ts=start_ts, end_ts=end_ts, fidelity=60
        )
        cell = {
            "date": _EVENT_DATE,
            "city": city,
            "station": station,
            "checkpoint": 24,
            "event_family_id": fam,
            "month": "2026-05",
            "ecmwf_run_cycle": "2026-05-17T12:00",
        }
        map_cell = {
            "event_family_id": fam,
            "checkpoint": 24,
            "city": city,
            "date": _EVENT_DATE,
            "station": station,
            "month": "2026-05",
        }
        families.append(
            {
                "event_family_id": fam,
                "date": _EVENT_DATE,
                "city": city,
                "station": station,
                "timezone_name": "UTC",
                "yes_token_ids": [correct],
                "has_settlement": True,
            }
        )
        expected_cells.append(cell)
        first_map[wrong_id] = [map_cell]
        first_parsed.append(
            {
                "identity": wrong_id,
                "params": {
                    "market": wrong,
                    "startTs": start_ts,
                    "endTs": end_ts,
                    "fidelity": 60,
                },
                "points": [{"observed_at": "2026-05-17T10:00:00+00:00", "price": 0.4}],
                "classification": "SUCCESS",
            }
        )
        first_ledger.append(
            _ledger_line(
                identity=wrong_id,
                market=wrong,
                start_ts=start_ts,
                end_ts=end_ts,
                classification="SUCCESS",
                collection_id=FIRST_RECOVERY_ID,
            )
        )
        ecmwf_identity = f"ecmwf:{station}:2026-05-17T12:00"
        ecmwf_raw = persist_raw_atomically(
            parent,
            provider="open_meteo_single_runs",
            day=_EVENT_DATE,
            payload=_ecmwf_payload_for_event(_EVENT_DATE),
        )
        ecmwf_parsed.append(
            {
                "identity": ecmwf_identity,
                "kind": "ecmwf",
                "classification": "SUCCESS",
                "schema_status": "ok",
                "issued_at": "2026-05-17T12:00:00+00:00",
                "available_at": "2026-05-17T18:00:00+00:00",
                "run_param": "2026-05-17T12:00",
                "stable_raw_provenance_path": ecmwf_raw.stable_path,
                "content_sha256": ecmwf_raw.content_sha256,
            }
        )
        ecmwf_map[ecmwf_identity] = [cell]
        ecmwf_ledger.append(
            json.dumps(
                {
                    "attempt_number": 1,
                    "attempt_timestamp_utc": "2026-05-19T12:00:00+00:00",
                    "canonical_request_identity": ecmwf_identity,
                    "collection_id": PARENT_COLLECTION_ID,
                    "collection_status": None,
                    "content_sha256": ecmwf_raw.content_sha256,
                    "endpoint": "https://customer-api.open-meteo.com/v1/forecast",
                    "error_class": None,
                    "error_detail": None,
                    "hash_algorithm": "sha256",
                    "http_method": "GET",
                    "http_status": 200,
                    "latency_ms": 1.0,
                    "normalized_request_parameters": {},
                    "parser_schema_version": "phase35-full-collection-parser-v1",
                    "provider": "open_meteo_single_runs",
                    "result_classification": "SUCCESS",
                    "retry_after_seconds": None,
                    "stable_raw_provenance_path": ecmwf_raw.stable_path,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )

    if include_base_clob_identity:
        first.mkdir(parents=True, exist_ok=True)
        base_start = _START_TS + 50_000
        base_end = base_start + 100_000
        base_token = "tok-base-family"
        base_fam = "fam-base"
        base_id = canonical_clob_identity(
            market=base_token, start_ts=base_start, end_ts=base_end, fidelity=60
        )
        base_cell = {
            "date": _EVENT_DATE,
            "city": "london",
            "station": "EGLC",
            "checkpoint": 24,
            "event_family_id": base_fam,
            "month": "2026-05",
            "ecmwf_run_cycle": "2026-05-17T12:00",
        }
        families.append(
            {
                "event_family_id": base_fam,
                "date": _EVENT_DATE,
                "city": "london",
                "station": "EGLC",
                "timezone_name": "UTC",
                "yes_token_ids": [base_token],
                "has_settlement": True,
            }
        )
        expected_cells.append(base_cell)
        base_raw = persist_raw_atomically(
            first,
            provider="polymarket_clob_prices_history",
            day=_EVENT_DATE,
            payload={
                "history": [
                    {
                        "t": int(datetime(2026, 5, 17, 10, tzinfo=UTC).timestamp()),
                        "p": 0.31,
                    }
                ]
            },
        )
        first_map[base_id] = [
            {
                "event_family_id": base_fam,
                "checkpoint": 24,
                "city": "london",
                "date": _EVENT_DATE,
                "station": "EGLC",
                "month": "2026-05",
            }
        ]
        first_parsed.append(
            {
                "identity": base_id,
                "params": {
                    "market": base_token,
                    "startTs": base_start,
                    "endTs": base_end,
                    "fidelity": 60,
                },
                "points": [{"observed_at": "2026-05-17T10:00:00+00:00", "price": 0.31}],
                "classification": "SUCCESS",
                "schema_status": "ok",
                "stable_raw_provenance_path": base_raw.stable_path,
                "content_sha256": base_raw.content_sha256,
            }
        )
        first_ledger.append(
            _ledger_line(
                identity=base_id,
                market=base_token,
                start_ts=base_start,
                end_ts=base_end,
                classification="SUCCESS",
                collection_id=FIRST_RECOVERY_ID,
                content_sha256=base_raw.content_sha256,
                stable_raw_provenance_path=base_raw.stable_path,
            )
        )
        ecmwf_map["ecmwf:EGLC:2026-05-17T12:00"].append(base_cell)

    _write_json(parent / "events" / "accepted.json", families)
    _write_json(parent / "expected_cells.json", expected_cells)
    _write_json(parent / "parsed" / "ecmwf.json", ecmwf_parsed)
    _write_json(parent / "plans" / "ecmwf_cell_map.json", ecmwf_map)
    (parent / "ledger.jsonl").write_text("\n".join(ecmwf_ledger) + "\n", encoding="utf-8")

    first.mkdir(parents=True, exist_ok=True)
    _write_json(first / "events" / "accepted.json", families)
    _write_json(first / "expected_cells.json", expected_cells)
    _write_json(first / "plans" / "clob_cell_map.json", first_map)
    _write_json(first / "parsed" / "clob.json", first_parsed)
    (first / "ledger.jsonl").write_text("\n".join(first_ledger) + "\n", encoding="utf-8")
    _write_json(
        first / "recovery_lineage.json",
        {
            "CLOB_WINDOW_RULE_VERSION": "phase35-clob-window-rule-v1",
            "PARENT_COLLECTION_ID": PARENT_COLLECTION_ID,
            "PARENT_MANIFEST_SHA256": "b" * 64,
            "RECOVERY_ID": FIRST_RECOVERY_ID,
            "RECOVERY_SCOPE": "CLOB_ONLY",
        },
    )
    _write_json(
        first / "progress.json",
        {
            "collection_id": FIRST_RECOVERY_ID,
            "manifest_sha256": "a" * 64,
            "stage": "COMPLETE",
            "terminal": True,
        },
    )

    manifest_path = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=first,
        code_commit=_READY_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    assert len(created.identities) == V2_CORRECTION_TARGET_COUNT
    receipt_path = tmp_path / "correction-authorization.json"
    create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=_READY_COMMIT,
        authorized_at=datetime(2026, 8, 20, 12, 1, tzinfo=UTC),
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    correction_id = created.correction_id
    assert correction_id is not None
    correction_ns = tmp_path / CANONICAL_CORRECTION_ROOT / correction_id
    correction_ns.mkdir(parents=True)
    (correction_ns / "correction-manifest.json").write_bytes(manifest_path.read_bytes())
    (correction_ns / "correction-authorization.json").write_bytes(receipt_path.read_bytes())

    overlay_map: dict[str, list[dict[str, Any]]] = {}
    overlay_parsed: list[dict[str, Any]] = []
    overlay_ledger: list[str] = []
    for entry in created.payload["CORRECTION_ENTRIES"]:
        ident = str(entry["corrected_identity"])
        correct = str(entry["corrected_canonical_token"])
        fam = str(entry["event_family_id"])
        fam_row = next(row for row in families if row["event_family_id"] == fam)
        price_ts = int(datetime(2026, 5, 17, 10, tzinfo=UTC).timestamp())
        raw = persist_raw_atomically(
            correction_ns,
            provider="polymarket_clob_prices_history",
            day=_EVENT_DATE,
            payload={"history": [{"t": price_ts, "p": 0.55}]},
        )
        overlay_map[ident] = [
            {
                "event_family_id": fam,
                "checkpoint": 24,
                "city": fam_row["city"],
                "date": _EVENT_DATE,
                "station": fam_row["station"],
                "month": "2026-05",
            }
        ]
        overlay_parsed.append(
            {
                "identity": ident,
                "params": {
                    "market": correct,
                    "startTs": entry["start_ts"],
                    "endTs": entry["end_ts"],
                    "fidelity": 60,
                },
                "points": [{"observed_at": "2026-05-17T10:00:00+00:00", "price": 0.55}],
                "classification": "SUCCESS",
                "schema_status": "ok",
                "stable_raw_provenance_path": raw.stable_path,
                "content_sha256": raw.content_sha256,
            }
        )
        overlay_ledger.append(
            _ledger_line(
                identity=ident,
                market=correct,
                start_ts=int(entry["start_ts"]),
                end_ts=int(entry["end_ts"]),
                classification="SUCCESS",
                collection_id=correction_id,
                content_sha256=raw.content_sha256,
                stable_raw_provenance_path=raw.stable_path,
            )
        )
    _write_json(correction_ns / "plans" / "clob_cell_map.json", overlay_map)
    _write_json(correction_ns / "parsed" / "clob.json", overlay_parsed)
    (correction_ns / "ledger.jsonl").write_text("\n".join(overlay_ledger) + "\n", encoding="utf-8")
    lineage = {
        "CORRECTION_CODE_COMMIT": _READY_COMMIT,
        "CORRECTION_ID": correction_id,
        "CORRECTION_MANIFEST_SHA256": created.manifest_sha256,
        "CORRECTION_NAMESPACE": receipt["CORRECTION_NAMESPACE"],
        "CORRECTION_SCOPE": "CLOB_CORRECTION_V2",
        "FIRST_RECOVERY_COLLECTION_ID": FIRST_RECOVERY_ID,
        "REQUEST_POLICY_VERSION": "phase35-full-collection-request-policy-v2",
        "V2_CORRECTION_AUDIT_SOURCE": receipt["V2_CORRECTION_AUDIT_SOURCE"],
    }
    _write_json(correction_ns / "correction_lineage.json", lineage)
    _write_json(
        correction_ns / "progress.json",
        {
            "collection_id": correction_id,
            "correction_code_commit": _READY_COMMIT,
            "correction_id": correction_id,
            "correction_namespace": lineage["CORRECTION_NAMESPACE"],
            "first_recovery_collection_id": FIRST_RECOVERY_ID,
            "interrupt_reason": None,
            "manifest_sha256": created.manifest_sha256,
            "stage": "COMPLETE",
            "terminal": True,
            "updated_at": "2026-08-20T12:02:00+00:00",
            "v2_correction_audit_source": lineage["V2_CORRECTION_AUDIT_SOURCE"],
        },
    )
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    CorrectionOverlayService(
        first_recovery_namespace=first,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)
    audit = offline_v2_corpus_audit(view)
    assert audit["PHASE35B_V2_DATASET_READY"] == "YES"
    (view / "observations.json").unlink()
    assert not (view / "observations.json").exists()
    _write_json(correction_ns / "reports" / "phase35_v2_audit.json", audit)
    return correction_ns


def test_v2_freeze_uses_authoritative_payload_sha256_not_private_canonical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    authoritative = payload_sha256(audit)
    private = _canonical_sha256(audit)
    assert authoritative != private

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.SUCCESS
    assert result.payload is not None
    assert result.payload["CORRECTED_AUDIT_CANONICAL_SHA256"] == authoritative
    assert result.payload["CORRECTED_AUDIT_CANONICAL_SHA256"] != private


def test_materialization_from_raw_view_without_observations_reaches_generic_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    assert view.is_dir()
    assert not (view / "observations.json").exists()

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.SUCCESS
    assert result.dataset_freeze_created is True
    assert result.payload is not None
    assert result.payload["GENERIC_AUDIT_SHA256"]
    assert _is_hex64(result.payload["GENERIC_AUDIT_SHA256"])
    assert not (view / "observations.json").exists()


def test_freeze_consumes_shared_materialization_boundary_for_ownership_and_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(
        tmp_path, monkeypatch, include_base_clob_identity=True
    )
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.SUCCESS
    assert result.payload is not None
    assert result.payload["MERGED_CLOB_BASE_RECOVERY_IDENTITY_COUNT"] == 1
    assert result.payload["MERGED_CLOB_CORRECTION_OVERLAY_IDENTITY_COUNT"] == 5
    assert result.payload["MERGED_CLOB_IDENTITY_COUNT"] == 6
    assert result.payload["PARENT_ECMWF_COLLECTION_ID"] == PARENT_COLLECTION_ID
    assert result.payload["PARENT_ECMWF_NAMESPACE"] == (
        f"data/phase35/historical/collections/{PARENT_COLLECTION_ID}"
    )

    # Ambiguous overlay+base classification must refuse via shared boundary.
    ambiguous_root = tmp_path / "ambiguous"
    ambiguous_root.mkdir()
    ambiguous = _build_v2_freeze_ready_fixture(
        ambiguous_root, monkeypatch, include_base_clob_identity=True
    )
    base_identity = canonical_clob_identity(
        market="tok-base-family",
        start_ts=_START_TS + 50_000,
        end_ts=_START_TS + 150_000,
        fidelity=60,
    )
    parsed = json.loads((ambiguous / "parsed" / "clob.json").read_text(encoding="utf-8"))
    cell_map = json.loads((ambiguous / "plans" / "clob_cell_map.json").read_text(encoding="utf-8"))
    seed = parsed[0]
    parsed.append(
        {
            "identity": base_identity,
            "params": seed["params"],
            "points": seed["points"],
            "classification": "SUCCESS",
            "schema_status": "ok",
            "stable_raw_provenance_path": seed["stable_raw_provenance_path"],
            "content_sha256": seed["content_sha256"],
        }
    )
    cell_map[base_identity] = list(cell_map[next(iter(cell_map))])
    _write_json(ambiguous / "parsed" / "clob.json", parsed)
    _write_json(ambiguous / "plans" / "clob_cell_map.json", cell_map)
    refused = build_production_v2_dataset_freeze(correction_namespace=ambiguous)
    assert refused.status is DatasetFreezeStatus.REFUSED
    assert refused.dataset_freeze_created is False
    assert refused.reason in {"materialization_failed", "overlay_validation_failed"}
    assert not (ambiguous / "reports" / V2_FREEZE_NAME).exists()

    # Missing parent ECMWF binding refuses via shared boundary.
    missing_root = tmp_path / "missing-parent"
    missing_root.mkdir()
    missing_parent = _build_v2_freeze_ready_fixture(missing_root, monkeypatch)
    parent = missing_root / "data/phase35/historical/collections" / PARENT_COLLECTION_ID
    (parent / "parsed" / "ecmwf.json").unlink()
    refused_parent = build_production_v2_dataset_freeze(correction_namespace=missing_parent)
    assert refused_parent.status is DatasetFreezeStatus.REFUSED
    assert refused_parent.dataset_freeze_created is False
    assert refused_parent.reason in {"materialization_failed", "overlay_validation_failed"}
    assert not (missing_parent / "reports" / V2_FREEZE_NAME).exists()


def test_create_only_existing_target_unchanged_and_second_invocation_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    target = correction_ns / "reports" / V2_FREEZE_NAME
    first = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert first.status is DatasetFreezeStatus.SUCCESS
    assert target.is_file()
    before = target.read_bytes()
    before_mtime = target.stat().st_mtime_ns

    second = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert second.status is DatasetFreezeStatus.REFUSED
    assert second.dataset_freeze_created is False
    assert second.reason == "freeze_target_exists"
    assert target.read_bytes() == before
    assert target.stat().st_mtime_ns == before_mtime


def test_input_snapshot_mutation_before_publish_refuses_without_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import weather_alpha.phase35.full_collection.freeze as freeze_mod

    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    target = correction_ns / "reports" / V2_FREEZE_NAME
    assert not target.exists()
    captures: list[Any] = []
    real_capture = freeze_mod._capture_v2_freeze_input_snapshot

    def _flipped_capture(**kwargs: Any) -> Any:
        snap = real_capture(**kwargs)
        captures.append(snap)
        if len(captures) == 1:
            return snap
        # Second capture (pre-publish revalidate) must disagree with the first.
        mutated = dict(snap.as_dict())
        mutated["progress"] = "0" * 64
        return freeze_mod.V2FreezeInputSnapshot.from_dict(mutated)

    monkeypatch.setattr(freeze_mod, "_capture_v2_freeze_input_snapshot", _flipped_capture)
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.reason == "input_snapshot_changed"
    assert result.dataset_freeze_created is False
    assert not target.exists()
    assert len(captures) >= 2


def test_v2_freeze_payload_binds_executor_materialized_and_audit_identities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(
        tmp_path, monkeypatch, include_base_clob_identity=True
    )
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    executor = "freeze-executor-commit-" + ("e" * 40)
    assert executor != _READY_COMMIT

    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.SUCCESS
    payload = result.payload
    assert payload is not None
    assert payload["CORRECTION_CODE_COMMIT"] == _READY_COMMIT
    assert payload["FREEZE_EXECUTOR_CODE_COMMIT"] == executor
    assert payload["CORRECTION_CODE_COMMIT"] != payload["FREEZE_EXECUTOR_CODE_COMMIT"]
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    identity = dict(audit)
    identity["PHASE35B_V2_FROZEN"] = "NO"
    assert payload["CORRECTED_AUDIT_CANONICAL_SHA256"] == payload_sha256(identity)
    assert _is_hex64(payload["GENERIC_AUDIT_SHA256"])
    assert _is_hex64(payload["MATERIALIZED_VIEW_INDEX_SHA256"])
    assert payload["MATERIALIZED_VIEW_IDENTITY"] == CORRECTED_AUDIT_VIEW_NAME
    assert payload["MERGED_CLOB_IDENTITY_COUNT"] == 6
    assert payload["MERGED_CLOB_BASE_RECOVERY_IDENTITY_COUNT"] == 1
    assert payload["MERGED_CLOB_CORRECTION_OVERLAY_IDENTITY_COUNT"] == 5
    assert payload["PARENT_ECMWF_COLLECTION_ID"] == PARENT_COLLECTION_ID
    assert "MATERIALIZED_CLOB_PROVENANCE_DIGEST" in payload
    assert _is_hex64(payload["MATERIALIZED_CLOB_PROVENANCE_DIGEST"])


def test_formal_preflight_ready_produces_no_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    target = correction_ns / "reports" / V2_FREEZE_NAME
    preflight = preflight_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert preflight.ready is True
    assert preflight.reason is None
    assert preflight.payload is not None
    assert not target.exists()
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    assert preflight.payload["CORRECTED_AUDIT_CANONICAL_SHA256"] == payload_sha256(
        offline_v2_corpus_audit(view)
    )


def test_real_preflight_preserves_frozen_namespace_under_reader_version_coupling() -> None:
    if not REAL_CORRECTION.is_dir():
        pytest.skip("real correction namespace absent")
    before = _fingerprint(REAL_CORRECTION)
    freeze_before = (REAL_CORRECTION / "reports" / V2_FREEZE_NAME).exists()
    preflight = preflight_production_v2_dataset_freeze(correction_namespace=REAL_CORRECTION)
    assert preflight.ready is False
    assert preflight.reason == "publication_envelope_mismatch"
    assert freeze_before is True
    assert _fingerprint(REAL_CORRECTION) == before


def test_freeze_rejects_publication_with_mismatched_historical_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    audit_sha, pub_dir = _publish_authoritative_v2_audit_for_ready_fixture(
        correction_ns, monkeypatch
    )
    envelope = json.loads((pub_dir / "publication.json").read_text(encoding="utf-8"))
    historical = _historical_commit_from_fixture(correction_ns)
    assert envelope.get("CORRECTION_EXECUTION_GIT_COMMIT") == historical
    envelope["CORRECTION_EXECUTION_GIT_COMMIT"] = "freeze-tampered-historical-" + ("h" * 40)
    _write_json(pub_dir / "publication.json", envelope)
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.reason == "publication_envelope_mismatch"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    assert audit_sha == payload_sha256(
        offline_v2_corpus_audit(correction_ns / CORRECTED_AUDIT_VIEW_NAME)
    )


def _historical_commit_from_fixture(correction_ns: Path) -> str:
    manifest = json.loads((correction_ns / "correction-manifest.json").read_text(encoding="utf-8"))
    receipt = json.loads(
        (correction_ns / "correction-authorization.json").read_text(encoding="utf-8")
    )
    lineage = json.loads((correction_ns / "correction_lineage.json").read_text(encoding="utf-8"))
    historical = str(manifest["CORRECTION_CODE_COMMIT"])
    assert historical == str(receipt["CORRECTION_CODE_COMMIT"])
    assert historical == str(lineage["CORRECTION_CODE_COMMIT"])
    return historical


def _is_hex64(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value.lower())
    )


def _historical_commit_from_fixture(correction_ns: Path) -> str:
    manifest = json.loads((correction_ns / "correction-manifest.json").read_text(encoding="utf-8"))
    receipt = json.loads(
        (correction_ns / "correction-authorization.json").read_text(encoding="utf-8")
    )
    lineage = json.loads((correction_ns / "correction_lineage.json").read_text(encoding="utf-8"))
    historical = str(manifest["CORRECTION_CODE_COMMIT"])
    assert historical == str(receipt["CORRECTION_CODE_COMMIT"])
    assert historical == str(lineage["CORRECTION_CODE_COMMIT"])
    return historical


_PROTECTED_V2_FREEZE = REAL_CORRECTION / "reports" / V2_FREEZE_NAME
_PROTECTED_V2_FREEZE_SHA = "e04e11acc23e52d90c6ea506ec435d7bdc56ccb13fa9782160a9ac016d16266d"
_CANONICAL_V2_AUDIT_SHA = "839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca"


def _assert_protected_v2_freeze_untouched() -> None:
    if _PROTECTED_V2_FREEZE.is_file():
        assert _file_sha256(_PROTECTED_V2_FREEZE) == _PROTECTED_V2_FREEZE_SHA


def _freeze_ready_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, dict[str, Any]]:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.SUCCESS
    assert result.payload is not None
    assert (correction_ns / "reports" / V2_FREEZE_NAME).is_file()
    return correction_ns, correction_ns / CORRECTED_AUDIT_VIEW_NAME, result.payload


def test_no_freeze_artifact_stays_not_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    audit = offline_v2_corpus_audit(view)
    assert audit["PHASE35B_V2_DATASET_READY"] == "YES"
    assert audit["PHASE35B_V2_FROZEN"] == "NO"
    _assert_protected_v2_freeze_untouched()


def test_valid_canonical_freeze_sets_frozen_yes_and_preserves_identity_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _correction_ns, view, payload = _freeze_ready_view(tmp_path, monkeypatch)
    pre_freeze_identity = payload["CORRECTED_AUDIT_CANONICAL_SHA256"]
    audit = offline_v2_corpus_audit(view)
    assert audit["PHASE35B_V2_FROZEN"] == "YES"
    identity = dict(audit)
    identity["PHASE35B_V2_FROZEN"] = "NO"
    assert payload_sha256(identity) == pre_freeze_identity
    assert payload_sha256(audit) != pre_freeze_identity
    _assert_protected_v2_freeze_untouched()


def test_real_canonical_freeze_reader_version_coupling_preserves_identity() -> None:
    if not REAL_CORRECTION.is_dir() or not _PROTECTED_V2_FREEZE.is_file():
        pytest.skip("real freeze artifact absent")
    before = _fingerprint(REAL_CORRECTION)
    view = REAL_CORRECTION / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    assert audit["PHASE35B_V2_FROZEN"] == "NO"
    identity = dict(audit)
    identity["PHASE35B_V2_FROZEN"] = "NO"
    assert payload_sha256(identity) == _CANONICAL_V2_AUDIT_SHA
    assert _fingerprint(REAL_CORRECTION) == before
    assert _file_sha256(_PROTECTED_V2_FREEZE) == _PROTECTED_V2_FREEZE_SHA


@pytest.mark.parametrize(
    "field",
    [
        "CORRECTED_AUDIT_CANONICAL_SHA256",
        "AUTHORITATIVE_AUDIT_PUBLICATION_PAYLOAD_SHA256",
        "CORRECTION_NAMESPACE",
        "CORRECTION_MANIFEST_SHA256",
        "CORRECTION_MANIFEST_FILE_SHA256",
        "CORRECTION_RECEIPT_SHA256",
        "CORRECTION_RECEIPT_FILE_SHA256",
        "CORRECTION_LINEAGE_SHA256",
        "CORRECTION_LINEAGE_FILE_SHA256",
        "CORRECTION_CODE_COMMIT",
        "FREEZE_EXECUTOR_CODE_COMMIT",
        "GENERIC_AUDIT_SHA256",
        "PARENT_ECMWF_NAMESPACE",
        "PARENT_ECMWF_COLLECTION_ID",
    ],
)
def test_freeze_binding_mismatch_fails_closed_for_frozen_recognition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    correction_ns, view, _payload = _freeze_ready_view(tmp_path, monkeypatch)
    freeze_path = correction_ns / "reports" / V2_FREEZE_NAME
    frozen = json.loads(freeze_path.read_text(encoding="utf-8"))
    if field.endswith("_SHA256"):
        frozen[field] = "0" * 64
    elif field.endswith("_COMMIT"):
        frozen[field] = "tampered-commit-" + ("b" * 40)
    elif field == "CORRECTION_NAMESPACE":
        frozen[field] = "data/phase35/historical/corrections/phase35-clob-correction-deadbeef"
    elif field == "PARENT_ECMWF_NAMESPACE":
        frozen[field] = "data/phase35/historical/collections/tampered-parent"
    elif field == "PARENT_ECMWF_COLLECTION_ID":
        frozen[field] = "tampered-parent"
    else:
        frozen[field] = "tampered"
    _write_json(freeze_path, frozen)
    assert offline_v2_corpus_audit(view)["PHASE35B_V2_FROZEN"] == "NO"
    _assert_protected_v2_freeze_untouched()


def test_progress_binding_mismatch_fails_closed_for_frozen_recognition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, view, _payload = _freeze_ready_view(tmp_path, monkeypatch)
    progress_path = correction_ns / "progress.json"
    progress = json.loads(progress_path.read_text(encoding="utf-8"))
    progress["manifest_sha256"] = "0" * 64
    _write_json(progress_path, progress)
    assert offline_v2_corpus_audit(view)["PHASE35B_V2_FROZEN"] == "NO"
    _assert_protected_v2_freeze_untouched()


def test_malformed_freeze_json_fails_closed_for_frozen_recognition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, view, _payload = _freeze_ready_view(tmp_path, monkeypatch)
    freeze_path = correction_ns / "reports" / V2_FREEZE_NAME
    freeze_path.write_text("{not-json\n", encoding="utf-8")
    assert offline_v2_corpus_audit(view)["PHASE35B_V2_FROZEN"] == "NO"
    _assert_protected_v2_freeze_untouched()


def test_tampered_freeze_shape_fails_closed_for_frozen_recognition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, view, _payload = _freeze_ready_view(tmp_path, monkeypatch)
    freeze_path = correction_ns / "reports" / V2_FREEZE_NAME
    _write_json(freeze_path, {"CORRECTION_ID": correction_ns.name})
    assert offline_v2_corpus_audit(view)["PHASE35B_V2_FROZEN"] == "NO"
    _assert_protected_v2_freeze_untouched()


def test_alternate_freeze_path_not_recognized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, view, payload = _freeze_ready_view(tmp_path, monkeypatch)
    canonical = correction_ns / "reports" / V2_FREEZE_NAME
    alternate = correction_ns / "alternate" / V2_FREEZE_ARTIFACT_NAME
    alternate.parent.mkdir(parents=True)
    alternate.write_bytes(canonical.read_bytes())
    canonical.unlink()
    assert not canonical.exists()
    assert alternate.is_file()
    assert offline_v2_corpus_audit(view)["PHASE35B_V2_FROZEN"] == "NO"
    _write_json(canonical, payload)
    _assert_protected_v2_freeze_untouched()


def test_copied_correction_tree_not_frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    correction_ns, _view, _payload = _freeze_ready_view(tmp_path, monkeypatch)
    copied = tmp_path / "copied-unrelated" / correction_ns.name
    shutil.copytree(correction_ns, copied)
    assert offline_v2_corpus_audit(copied / CORRECTED_AUDIT_VIEW_NAME)["PHASE35B_V2_FROZEN"] == "NO"
    _assert_protected_v2_freeze_untouched()


def test_offline_audit_caller_cannot_force_frozen() -> None:
    params = inspect.signature(offline_v2_corpus_audit).parameters
    assert "frozen" not in params
    assert list(params) == ["collection_namespace"]


def test_prefreeze_ready_stays_not_frozen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _publish_authoritative_v2_audit_for_ready_fixture(correction_ns, monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    assert audit["PHASE35B_V2_DATASET_READY"] == "YES"
    assert audit["PHASE35B_V2_FROZEN"] == "NO"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()


def test_second_freeze_invocation_still_refuses_after_frozen_recognition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns, view, _payload = _freeze_ready_view(tmp_path, monkeypatch)
    target = correction_ns / "reports" / V2_FREEZE_NAME
    before = target.read_bytes()
    before_mtime = target.stat().st_mtime_ns
    assert offline_v2_corpus_audit(view)["PHASE35B_V2_FROZEN"] == "YES"
    second = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert second.status is DatasetFreezeStatus.REFUSED
    assert second.reason == "freeze_target_exists"
    assert second.dataset_freeze_created is False
    assert target.read_bytes() == before
    assert target.stat().st_mtime_ns == before_mtime
    _assert_protected_v2_freeze_untouched()
