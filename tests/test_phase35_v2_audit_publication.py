"""Focused V2 authoritative audit publication contract tests."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest

from tests.test_phase35_v2_dataset_freeze import (
    CORRECTED_AUDIT_VIEW_NAME,
    REAL_CORRECTION,
    V2_FREEZE_NAME,
    _build_v2_freeze_ready_fixture,
    _fingerprint,
    _fixture_root_for_correction,
    _patch_live_executor_commit,
    _provenance_digest_for_materialized,
    _publish_authoritative_v2_audit_for_ready_fixture,
    _write_json,
)
from weather_alpha.phase35.full_collection.correction_recovery import CorrectionOverlayService
from weather_alpha.phase35.full_collection.freeze import (
    DatasetFreezeStatus,
    build_production_v2_dataset_freeze,
    derive_v2_audit_publication_bind_context,
    preflight_production_v2_dataset_freeze,
)
from weather_alpha.phase35.full_collection.manifest import payload_sha256
from weather_alpha.phase35.full_collection.policy import (
    CORRECTION_RAW_STORAGE_NAMESPACE,
    RECOVERY_RAW_STORAGE_NAMESPACE,
)
from weather_alpha.phase35.full_collection.v2_audit_publication import (
    V2AuditPublicationStatus,
    load_v2_authoritative_audit_publication,
    publish_v2_authoritative_audit,
    v2_audit_publication_dir,
)
from weather_alpha.phase35.full_collection.v2_protocol import offline_v2_corpus_audit

LEGACY_V2_AUDIT = "phase35_v2_audit.json"


def _bind_for_ready_fixture(
    correction_ns: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, dict[str, Any]]:
    executor = _patch_live_executor_commit(monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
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
    with tempfile.TemporaryDirectory(prefix="phase35-v2-publication-test-bind-") as tmp:
        materialized = Path(tmp) / CORRECTED_AUDIT_VIEW_NAME
        CorrectionOverlayService(
            first_recovery_namespace=first,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=materialized)
        bind = derive_v2_audit_publication_bind_context(
            correction_namespace=correction_ns,
            correction_id=correction_ns.name,
            manifest_sha256=payload_sha256(manifest),
            receipt_sha256=payload_sha256(receipt),
            lineage_sha256=payload_sha256(lineage),
            corrected_audit_view=view,
            materialized_view=materialized,
            provenance_digest=_provenance_digest_for_materialized(
                materialized_view=materialized,
                correction_ns=correction_ns,
                first_recovery=first,
            ),
            audit_source=str(lineage["V2_CORRECTION_AUDIT_SOURCE"]),
            executor_commit=executor,
        )
    return executor, {"audit": audit, "bind": bind}


def test_preflight_missing_publication_reports_explicit_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    preflight = preflight_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert preflight.ready is False
    assert preflight.reason == "authoritative_audit_publication_missing"


def test_malformed_publication_directory_identity_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
    sha = payload_sha256(audit)
    for bad in ("CA632" + "a" * 58, "not-hex", "..", f"../{sha}", sha.upper()):
        with pytest.raises(ValueError):
            v2_audit_publication_dir(correction_ns, bad)


def test_create_only_content_addressed_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    executor, ctx = _bind_for_ready_fixture(correction_ns, monkeypatch)
    audit = ctx["audit"]
    bind = ctx["bind"]
    sha = payload_sha256(audit)
    result = publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=audit,
        bind=bind,
    )
    assert result.status is V2AuditPublicationStatus.CREATED, result.reason
    pub_dir = v2_audit_publication_dir(correction_ns, sha)
    assert pub_dir.name == sha
    assert (pub_dir / "audit.json").is_file()
    assert (pub_dir / "publication.json").is_file()
    assert payload_sha256(json.loads((pub_dir / "audit.json").read_text(encoding="utf-8"))) == sha
    envelope = json.loads((pub_dir / "publication.json").read_text(encoding="utf-8"))
    assert envelope["AUDIT_PAYLOAD_SHA256"] == sha
    assert envelope["AUDIT_PUBLICATION_EXECUTOR_GIT_COMMIT"] == executor
    assert envelope["CORRECTION_EXECUTION_GIT_COMMIT"] != executor


def test_matching_existing_publication_idempotent_no_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    audit_sha, pub_dir = _publish_authoritative_v2_audit_for_ready_fixture(
        correction_ns, monkeypatch
    )
    before = _fingerprint(pub_dir)
    _, ctx = _bind_for_ready_fixture(correction_ns, monkeypatch)
    second = publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=ctx["audit"],
        bind=ctx["bind"],
    )
    assert second.status is V2AuditPublicationStatus.IDEMPOTENT
    assert audit_sha == payload_sha256(ctx["audit"])
    assert _fingerprint(pub_dir) == before


def test_publication_conflict_rejects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _, ctx = _bind_for_ready_fixture(correction_ns, monkeypatch)
    audit = ctx["audit"]
    bind = ctx["bind"]
    publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=audit,
        bind=bind,
    )
    pub_dir = v2_audit_publication_dir(correction_ns, payload_sha256(audit))
    tampered = json.loads((pub_dir / "audit.json").read_text(encoding="utf-8"))
    tampered["UNRESOLVED_CORRECTION_CLOB_IDENTITY_COUNT"] = 99
    _write_json(pub_dir / "audit.json", tampered)
    result = publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=audit,
        bind=bind,
    )
    assert result.status is V2AuditPublicationStatus.REFUSED
    assert result.reason == "publication_conflict"


def test_envelope_manifest_mismatch_refuses_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    audit_sha, pub_dir = _publish_authoritative_v2_audit_for_ready_fixture(
        correction_ns, monkeypatch
    )
    envelope = json.loads((pub_dir / "publication.json").read_text(encoding="utf-8"))
    envelope["CORRECTION_MANIFEST_SHA256"] = "f" * 64
    _write_json(pub_dir / "publication.json", envelope)
    _, ctx = _bind_for_ready_fixture(correction_ns, monkeypatch)
    loaded = load_v2_authoritative_audit_publication(
        correction_namespace=correction_ns,
        expected_audit_payload_sha256=audit_sha,
        bind=ctx["bind"],
    )
    assert loaded.status is V2AuditPublicationStatus.REFUSED
    assert loaded.reason == "publication_envelope_mismatch"


def test_legacy_fixed_report_not_selected_even_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    legacy_path = correction_ns / "reports" / LEGACY_V2_AUDIT
    assert legacy_path.is_file()
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    _write_json(legacy_path, offline_v2_corpus_audit(view))
    preflight = preflight_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert preflight.ready is False
    assert preflight.reason == "authoritative_audit_publication_missing"


def test_freeze_derives_selection_from_fresh_recompute_stored_mismatch_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    audit_sha, pub_dir = _publish_authoritative_v2_audit_for_ready_fixture(
        correction_ns, monkeypatch
    )
    tampered = json.loads((pub_dir / "audit.json").read_text(encoding="utf-8"))
    tampered["PHASE35B_V2_DATASET_READY"] = "NO"
    _write_json(pub_dir / "audit.json", tampered)
    result = build_production_v2_dataset_freeze(correction_namespace=correction_ns)
    assert result.status is DatasetFreezeStatus.REFUSED
    assert result.reason == "authoritative_audit_publication_mismatch"
    assert not (correction_ns / "reports" / V2_FREEZE_NAME).exists()
    assert audit_sha == payload_sha256(
        offline_v2_corpus_audit(correction_ns / CORRECTED_AUDIT_VIEW_NAME)
    )


def test_real_preflight_refuses_reader_version_coupling_without_writing_artifacts() -> None:
    if not REAL_CORRECTION.is_dir():
        pytest.skip("real correction namespace absent")
    before = _fingerprint(REAL_CORRECTION)
    preflight = preflight_production_v2_dataset_freeze(correction_namespace=REAL_CORRECTION)
    assert preflight.ready is False
    assert preflight.reason == "publication_envelope_mismatch"
    assert _fingerprint(REAL_CORRECTION) == before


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


def _bind_with_optional_namespace_override(
    correction_ns: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    relative_namespace: str | None = None,
    executor_commit: str | None = None,
    historical_commit: str | None = None,
) -> tuple[str, dict[str, Any]]:
    executor = executor_commit or _patch_live_executor_commit(monkeypatch)
    view = correction_ns / CORRECTED_AUDIT_VIEW_NAME
    audit = offline_v2_corpus_audit(view)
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
    with tempfile.TemporaryDirectory(prefix="phase35-v2-publication-test-bind-") as tmp:
        materialized = Path(tmp) / CORRECTED_AUDIT_VIEW_NAME
        CorrectionOverlayService(
            first_recovery_namespace=first,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=materialized)
        kwargs: dict[str, Any] = {
            "correction_namespace": correction_ns,
            "correction_id": correction_ns.name,
            "manifest_sha256": payload_sha256(manifest),
            "receipt_sha256": payload_sha256(receipt),
            "lineage_sha256": payload_sha256(lineage),
            "corrected_audit_view": view,
            "materialized_view": materialized,
            "provenance_digest": _provenance_digest_for_materialized(
                materialized_view=materialized,
                correction_ns=correction_ns,
                first_recovery=first,
            ),
            "audit_source": str(lineage["V2_CORRECTION_AUDIT_SOURCE"]),
            "executor_commit": executor,
        }
        if relative_namespace is not None:
            kwargs["relative_namespace"] = relative_namespace
        if historical_commit is not None:
            kwargs["correction_execution_git_commit"] = historical_commit
        bind = derive_v2_audit_publication_bind_context(**kwargs)
    return executor, {"audit": audit, "bind": bind}


def test_publication_accepts_canonical_correction_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    executor, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    historical = _historical_commit_from_fixture(correction_ns)
    bind = ctx["bind"]
    assert bind.relative_namespace == f"{CORRECTION_RAW_STORAGE_NAMESPACE}{correction_ns.name}"
    result = publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=ctx["audit"],
        bind=bind,
    )
    assert result.status is V2AuditPublicationStatus.CREATED, result.reason
    envelope = json.loads(
        (
            v2_audit_publication_dir(correction_ns, payload_sha256(ctx["audit"]))
            / "publication.json"
        ).read_text(encoding="utf-8")
    )
    assert envelope["CORRECTION_EXECUTION_GIT_COMMIT"] == historical
    assert envelope["AUDIT_PUBLICATION_EXECUTOR_GIT_COMMIT"] == executor
    assert (
        envelope["CORRECTION_EXECUTION_GIT_COMMIT"]
        != envelope["AUDIT_PUBLICATION_EXECUTOR_GIT_COMMIT"]
    )


def test_publication_rejects_malformed_correction_id_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    bad_root = tmp_path / CORRECTION_RAW_STORAGE_NAMESPACE.rstrip("/")
    malformed = bad_root / "not-a-phase35-correction-id"
    malformed.mkdir(parents=True)
    for name in (
        "correction-manifest.json",
        "correction-authorization.json",
        "correction_lineage.json",
        "progress.json",
    ):
        shutil.copy2(correction_ns / name, malformed / name)
    shutil.copytree(
        correction_ns / CORRECTED_AUDIT_VIEW_NAME, malformed / CORRECTED_AUDIT_VIEW_NAME
    )
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    result = publish_v2_authoritative_audit(
        correction_namespace=malformed,
        audit_payload=ctx["audit"],
        bind=ctx["bind"],
    )
    assert result.status is V2AuditPublicationStatus.REFUSED
    assert result.reason in {"publication_identity_invalid", "namespace_mismatch"}


def test_publication_rejects_nested_correction_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    nested = tmp_path / CORRECTION_RAW_STORAGE_NAMESPACE.rstrip("/") / "nested" / correction_ns.name
    nested.mkdir(parents=True)
    for name in (
        "correction-manifest.json",
        "correction-authorization.json",
        "correction_lineage.json",
        "progress.json",
    ):
        shutil.copy2(correction_ns / name, nested / name)
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    result = publish_v2_authoritative_audit(
        correction_namespace=nested,
        audit_payload=ctx["audit"],
        bind=ctx["bind"],
    )
    assert result.status is V2AuditPublicationStatus.REFUSED
    assert result.reason in {"publication_identity_invalid", "namespace_mismatch"}


def test_publication_rejects_traversal_correction_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    outside = tmp_path / "outside-correction-root" / correction_ns.name
    outside.mkdir(parents=True)
    for name in (
        "correction-manifest.json",
        "correction-authorization.json",
        "correction_lineage.json",
        "progress.json",
    ):
        shutil.copy2(correction_ns / name, outside / name)
    shutil.copytree(correction_ns / CORRECTED_AUDIT_VIEW_NAME, outside / CORRECTED_AUDIT_VIEW_NAME)
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    result = publish_v2_authoritative_audit(
        correction_namespace=outside,
        audit_payload=ctx["audit"],
        bind=ctx["bind"],
    )
    assert result.status is V2AuditPublicationStatus.REFUSED
    assert result.reason in {"publication_identity_invalid", "namespace_mismatch"}


def test_publication_rejects_persisted_correction_id_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    manifest_path = correction_ns / "correction-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["CORRECTION_ID"] = "phase35-clob-correction-" + ("f" * 12)
    _write_json(manifest_path, manifest)
    result = publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=ctx["audit"],
        bind=ctx["bind"],
    )
    assert result.status is V2AuditPublicationStatus.REFUSED
    assert result.reason == "namespace_mismatch"


def test_publication_rejects_serialized_namespace_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    tampered_ns = f"{CORRECTION_RAW_STORAGE_NAMESPACE}attacker-other-id"
    for name in ("correction_lineage.json", "correction-authorization.json", "progress.json"):
        path = correction_ns / name
        payload = json.loads(path.read_text(encoding="utf-8"))
        if "CORRECTION_NAMESPACE" in payload:
            payload["CORRECTION_NAMESPACE"] = tampered_ns
        if "correction_namespace" in payload:
            payload["correction_namespace"] = tampered_ns
        _write_json(path, payload)
    result = publish_v2_authoritative_audit(
        correction_namespace=correction_ns,
        audit_payload=ctx["audit"],
        bind=ctx["bind"],
    )
    assert result.status is V2AuditPublicationStatus.REFUSED
    assert result.reason == "namespace_mismatch"


def test_publication_rejects_caller_selected_relative_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    alternate = f"{CORRECTION_RAW_STORAGE_NAMESPACE}attacker-other-id"
    with pytest.raises(ValueError, match="relative_namespace"):
        _bind_with_optional_namespace_override(
            correction_ns,
            monkeypatch,
            relative_namespace=alternate,
        )


def test_publication_rejects_caller_override_historical_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="correction_execution_git_commit"):
        _bind_with_optional_namespace_override(
            correction_ns,
            monkeypatch,
            historical_commit="caller-forged-commit-" + ("c" * 40),
        )


def test_envelope_tamper_historical_commit_refuses_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    audit_sha, pub_dir = _publish_authoritative_v2_audit_for_ready_fixture(
        correction_ns, monkeypatch
    )
    envelope = json.loads((pub_dir / "publication.json").read_text(encoding="utf-8"))
    envelope["CORRECTION_EXECUTION_GIT_COMMIT"] = "tampered-historical-" + ("h" * 40)
    _write_json(pub_dir / "publication.json", envelope)
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    loaded = load_v2_authoritative_audit_publication(
        correction_namespace=correction_ns,
        expected_audit_payload_sha256=audit_sha,
        bind=ctx["bind"],
    )
    assert loaded.status is V2AuditPublicationStatus.REFUSED
    assert loaded.reason == "publication_envelope_mismatch"


def test_envelope_tamper_executor_commit_refuses_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    correction_ns = _build_v2_freeze_ready_fixture(tmp_path, monkeypatch)
    audit_sha, pub_dir = _publish_authoritative_v2_audit_for_ready_fixture(
        correction_ns, monkeypatch
    )
    envelope = json.loads((pub_dir / "publication.json").read_text(encoding="utf-8"))
    envelope["AUDIT_PUBLICATION_EXECUTOR_GIT_COMMIT"] = "tampered-executor-" + ("x" * 40)
    _write_json(pub_dir / "publication.json", envelope)
    _, ctx = _bind_with_optional_namespace_override(correction_ns, monkeypatch)
    loaded = load_v2_authoritative_audit_publication(
        correction_namespace=correction_ns,
        expected_audit_payload_sha256=audit_sha,
        bind=ctx["bind"],
    )
    assert loaded.status is V2AuditPublicationStatus.REFUSED
    assert loaded.reason == "publication_envelope_mismatch"
