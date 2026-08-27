"""Content-addressed V2 authoritative audit publication (create-only, fail-closed)."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from weather_alpha.phase35.full_collection.correction_recovery import (
    _deterministic_correction_namespace,
)
from weather_alpha.phase35.full_collection.manifest import canonical_json, payload_sha256
from weather_alpha.phase35.full_collection.policy import CORRECTION_RAW_STORAGE_NAMESPACE
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots

V2_AUDITS_RELATIVE = "reports/v2_audits"
AUDIT_FILENAME = "audit.json"
PUBLICATION_FILENAME = "publication.json"
V2_AUDIT_PUBLICATION_PROTOCOL_VERSION = "phase35-v2-audit-publication-v1"
_V2_CORRECTION_ID_PREFIX = "phase35-clob-correction-"


class V2AuditPublicationStatus(StrEnum):
    CREATED = "CREATED"
    IDEMPOTENT = "IDEMPOTENT"
    LOADED = "LOADED"
    REFUSED = "REFUSED"


@dataclass(frozen=True, slots=True)
class V2AuditPublicationBindContext:
    correction_id: str
    relative_namespace: str
    manifest_sha256: str
    manifest_file_sha256: str
    receipt_sha256: str
    receipt_file_sha256: str
    lineage_sha256: str
    lineage_file_sha256: str
    progress_file_sha256: str
    corrected_overlay_view_index_sha256: str
    materialized_view_index_sha256: str
    materialized_clob_provenance_digest: str
    v2_correction_audit_source: str
    correction_execution_git_commit: str
    audit_publication_executor_git_commit: str


@dataclass(frozen=True, slots=True)
class V2AuditPublicationWriteResult:
    status: V2AuditPublicationStatus
    reason: str | None
    publication_dir: Path | None
    audit_payload_sha256: str | None


@dataclass(frozen=True, slots=True)
class V2AuditPublicationLoadResult:
    status: V2AuditPublicationStatus
    reason: str | None
    audit_payload: dict[str, Any] | None
    publication_dir: Path | None
    audit_payload_sha256: str | None


def _is_content_address_sha256(value: str) -> bool:
    return (
        len(value) == 64
        and value == value.lower()
        and all(char in "0123456789abcdef" for char in value)
    )


def _phase35_correction_storage_root() -> Path:
    return Path(CORRECTION_RAW_STORAGE_NAMESPACE.rstrip("/"))


def canonical_physical_correction_namespace(namespace: Path) -> str | None:
    """Derive canonical relative CORRECTION_NAMESPACE from a physical path.

    Fail closed when the candidate is outside the defined correction root,
    escapes via ``..``, is not exactly one correction-id segment under root,
    or does not use the canonical Phase35 correction ID prefix.
    """

    try:
        root = _phase35_correction_storage_root().resolve()
        physical = namespace.resolve()
    except OSError:
        return None
    try:
        relative = physical.relative_to(root)
    except ValueError:
        return None
    if len(relative.parts) != 1:
        return None
    correction_id = relative.parts[0]
    if not correction_id or correction_id in {".", ".."} or "/" in correction_id:
        return None
    if not correction_id.startswith(_V2_CORRECTION_ID_PREFIX):
        return None
    if physical.name != correction_id:
        return None
    return _deterministic_correction_namespace(correction_id)


def _validate_correction_namespace_provenance(
    correction_namespace: Path,
) -> tuple[str, str] | None:
    """Return canonical namespace and agreed historical commit, or None when incoherent."""

    canonical = canonical_physical_correction_namespace(correction_namespace)
    if canonical is None:
        return None
    correction_id = correction_namespace.name

    manifest = _load_json_object(correction_namespace / "correction-manifest.json")
    receipt = _load_json_object(correction_namespace / "correction-authorization.json")
    lineage = _load_json_object(correction_namespace / "correction_lineage.json")
    progress = _load_json_object(correction_namespace / "progress.json")
    if manifest is None or receipt is None or lineage is None:
        return None

    if str(manifest.get("CORRECTION_ID") or "") != correction_id:
        return None
    if str(receipt.get("CORRECTION_ID") or "") != correction_id:
        return None
    if str(lineage.get("CORRECTION_ID") or "") != correction_id:
        return None
    if progress is not None:
        progress_id = str(progress.get("correction_id") or progress.get("collection_id") or "")
        if progress_id != correction_id:
            return None

    if str(receipt.get("CORRECTION_NAMESPACE") or "") != canonical:
        return None
    if str(lineage.get("CORRECTION_NAMESPACE") or "") != canonical:
        return None
    if "CORRECTION_NAMESPACE" in manifest and str(manifest["CORRECTION_NAMESPACE"]) != canonical:
        return None
    if progress is not None and str(progress.get("correction_namespace") or "") != canonical:
        return None

    code_commit = str(manifest.get("CORRECTION_CODE_COMMIT") or "")
    if not code_commit or code_commit != str(receipt.get("CORRECTION_CODE_COMMIT") or ""):
        return None
    if code_commit != str(lineage.get("CORRECTION_CODE_COMMIT") or ""):
        return None
    if progress is not None and code_commit != str(progress.get("correction_code_commit") or ""):
        return None

    if Path(canonical).is_absolute():
        return None
    return canonical, code_commit


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_json_object(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _create_only_write_json(path: Path, payload: dict[str, Any]) -> str:
    if path.exists():
        raise FileExistsError(path)
    encoded = canonical_json(payload) + "\n"
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded.encode("utf-8"))
    except Exception:
        if path.exists():
            path.unlink(missing_ok=True)
        raise
    return digest


def validate_content_address_sha256(value: str) -> None:
    if not _is_content_address_sha256(value):
        raise ValueError(f"invalid content-address sha256 identity: {value!r}")
    if "/" in value or "\\" in value or ".." in value:
        raise ValueError(f"invalid content-address sha256 identity: {value!r}")


def v2_audit_publication_dir(correction_namespace: Path, audit_payload_sha256: str) -> Path:
    validate_content_address_sha256(audit_payload_sha256)
    canonical = canonical_physical_correction_namespace(correction_namespace)
    if canonical is None:
        raise ValueError("correction namespace is not under canonical correction root")
    return correction_namespace / V2_AUDITS_RELATIVE / audit_payload_sha256


def _audit_relative_path(*, relative_namespace: str, audit_payload_sha256: str) -> str:
    return f"{relative_namespace}/{V2_AUDITS_RELATIVE}/{audit_payload_sha256}/{AUDIT_FILENAME}"


def _publication_relative_path(*, relative_namespace: str, audit_payload_sha256: str) -> str:
    return (
        f"{relative_namespace}/{V2_AUDITS_RELATIVE}/{audit_payload_sha256}/{PUBLICATION_FILENAME}"
    )


def build_v2_audit_publication_envelope(
    *,
    bind: V2AuditPublicationBindContext,
    audit_payload_sha256: str,
    audit_file_sha256: str,
) -> dict[str, Any]:
    rel_ns = bind.relative_namespace
    payload: dict[str, Any] = {
        "AUDIT_FILE_SHA256": audit_file_sha256,
        "AUDIT_PAYLOAD_SHA256": audit_payload_sha256,
        "AUDIT_RELATIVE_PATH": _audit_relative_path(
            relative_namespace=rel_ns,
            audit_payload_sha256=audit_payload_sha256,
        ),
        "CORRECTED_OVERLAY_VIEW_INDEX_SHA256": bind.corrected_overlay_view_index_sha256,
        "CORRECTION_ID": bind.correction_id,
        "CORRECTION_LINEAGE_FILE_SHA256": bind.lineage_file_sha256,
        "CORRECTION_LINEAGE_RELATIVE_PATH": f"{rel_ns}/correction_lineage.json",
        "CORRECTION_LINEAGE_SHA256": bind.lineage_sha256,
        "CORRECTION_MANIFEST_FILE_SHA256": bind.manifest_file_sha256,
        "CORRECTION_MANIFEST_RELATIVE_PATH": f"{rel_ns}/correction-manifest.json",
        "CORRECTION_MANIFEST_SHA256": bind.manifest_sha256,
        "CORRECTION_NAMESPACE": rel_ns,
        "CORRECTION_RECEIPT_FILE_SHA256": bind.receipt_file_sha256,
        "CORRECTION_RECEIPT_RELATIVE_PATH": f"{rel_ns}/correction-authorization.json",
        "CORRECTION_RECEIPT_SHA256": bind.receipt_sha256,
        "CORRECTION_EXECUTION_GIT_COMMIT": bind.correction_execution_git_commit,
        "AUDIT_PUBLICATION_EXECUTOR_GIT_COMMIT": bind.audit_publication_executor_git_commit,
        "MATERIALIZED_CLOB_PROVENANCE_DIGEST": bind.materialized_clob_provenance_digest,
        "MATERIALIZED_VIEW_INDEX_SHA256": bind.materialized_view_index_sha256,
        "PROGRESS_FILE_SHA256": bind.progress_file_sha256,
        "PUBLICATION_RELATIVE_PATH": _publication_relative_path(
            relative_namespace=rel_ns,
            audit_payload_sha256=audit_payload_sha256,
        ),
        "V2_AUDIT_PUBLICATION_PROTOCOL_VERSION": V2_AUDIT_PUBLICATION_PROTOCOL_VERSION,
        "V2_CORRECTION_AUDIT_SOURCE": bind.v2_correction_audit_source,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    assert_text_has_no_machine_roots(encoded)
    return payload


def _envelope_matches(
    *,
    envelope: dict[str, Any],
    expected: dict[str, Any],
) -> bool:
    return envelope == expected


def _bind_matches_correction_provenance(
    *,
    correction_namespace: Path,
    bind: V2AuditPublicationBindContext,
) -> bool:
    provenance = _validate_correction_namespace_provenance(correction_namespace)
    if provenance is None:
        return False
    canonical, historical_commit = provenance
    if bind.relative_namespace != canonical:
        return False
    if bind.correction_id != correction_namespace.name:
        return False
    if bind.correction_execution_git_commit != historical_commit:
        return False
    return bind.correction_execution_git_commit != bind.audit_publication_executor_git_commit


def _validate_loaded_publication(
    *,
    correction_namespace: Path,
    expected_audit_payload_sha256: str,
    bind: V2AuditPublicationBindContext,
) -> V2AuditPublicationLoadResult:
    try:
        validate_content_address_sha256(expected_audit_payload_sha256)
    except ValueError:
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_identity_invalid",
            audit_payload=None,
            publication_dir=None,
            audit_payload_sha256=None,
        )
    if not _bind_matches_correction_provenance(
        correction_namespace=correction_namespace,
        bind=bind,
    ):
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="namespace_mismatch",
            audit_payload=None,
            publication_dir=None,
            audit_payload_sha256=None,
        )
    publication_dir = v2_audit_publication_dir(correction_namespace, expected_audit_payload_sha256)
    if publication_dir.parent.name != "v2_audits":
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_identity_invalid",
            audit_payload=None,
            publication_dir=None,
            audit_payload_sha256=None,
        )
    audit_path = publication_dir / AUDIT_FILENAME
    envelope_path = publication_dir / PUBLICATION_FILENAME
    if not audit_path.is_file() or not envelope_path.is_file():
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="authoritative_audit_publication_missing",
            audit_payload=None,
            publication_dir=publication_dir,
            audit_payload_sha256=expected_audit_payload_sha256,
        )
    audit_payload = _load_json_object(audit_path)
    envelope = _load_json_object(envelope_path)
    if audit_payload is None or envelope is None:
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_incomplete",
            audit_payload=None,
            publication_dir=publication_dir,
            audit_payload_sha256=expected_audit_payload_sha256,
        )
    if payload_sha256(audit_payload) != expected_audit_payload_sha256:
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="authoritative_audit_publication_mismatch",
            audit_payload=audit_payload,
            publication_dir=publication_dir,
            audit_payload_sha256=expected_audit_payload_sha256,
        )
    audit_file_sha256 = _file_sha256(audit_path)
    expected_envelope = build_v2_audit_publication_envelope(
        bind=bind,
        audit_payload_sha256=expected_audit_payload_sha256,
        audit_file_sha256=audit_file_sha256,
    )
    if not _envelope_matches(envelope=envelope, expected=expected_envelope):
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_envelope_mismatch",
            audit_payload=audit_payload,
            publication_dir=publication_dir,
            audit_payload_sha256=expected_audit_payload_sha256,
        )
    if envelope.get("AUDIT_FILE_SHA256") != audit_file_sha256:
        return V2AuditPublicationLoadResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_audit_tampered",
            audit_payload=audit_payload,
            publication_dir=publication_dir,
            audit_payload_sha256=expected_audit_payload_sha256,
        )
    return V2AuditPublicationLoadResult(
        status=V2AuditPublicationStatus.LOADED,
        reason=None,
        audit_payload=audit_payload,
        publication_dir=publication_dir,
        audit_payload_sha256=expected_audit_payload_sha256,
    )


def load_v2_authoritative_audit_publication(
    *,
    correction_namespace: Path,
    expected_audit_payload_sha256: str,
    bind: V2AuditPublicationBindContext,
) -> V2AuditPublicationLoadResult:
    return _validate_loaded_publication(
        correction_namespace=correction_namespace,
        expected_audit_payload_sha256=expected_audit_payload_sha256,
        bind=bind,
    )


def publish_v2_authoritative_audit(
    *,
    correction_namespace: Path,
    audit_payload: dict[str, Any],
    bind: V2AuditPublicationBindContext,
) -> V2AuditPublicationWriteResult:
    if not _bind_matches_correction_provenance(
        correction_namespace=correction_namespace,
        bind=bind,
    ):
        return V2AuditPublicationWriteResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="namespace_mismatch",
            publication_dir=None,
            audit_payload_sha256=None,
        )
    audit_payload_sha256 = payload_sha256(audit_payload)
    try:
        publication_dir = v2_audit_publication_dir(correction_namespace, audit_payload_sha256)
    except ValueError:
        return V2AuditPublicationWriteResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_identity_invalid",
            publication_dir=None,
            audit_payload_sha256=None,
        )
    audit_path = publication_dir / AUDIT_FILENAME
    envelope_path = publication_dir / PUBLICATION_FILENAME
    expected_envelope = build_v2_audit_publication_envelope(
        bind=bind,
        audit_payload_sha256=audit_payload_sha256,
        audit_file_sha256=hashlib.sha256(
            (canonical_json(audit_payload) + "\n").encode("utf-8")
        ).hexdigest(),
    )
    if audit_path.exists() and envelope_path.exists():
        loaded = _validate_loaded_publication(
            correction_namespace=correction_namespace,
            expected_audit_payload_sha256=audit_payload_sha256,
            bind=bind,
        )
        if loaded.status is V2AuditPublicationStatus.LOADED:
            if payload_sha256(loaded.audit_payload or {}) != audit_payload_sha256:
                return V2AuditPublicationWriteResult(
                    status=V2AuditPublicationStatus.REFUSED,
                    reason="publication_conflict",
                    publication_dir=publication_dir,
                    audit_payload_sha256=audit_payload_sha256,
                )
            return V2AuditPublicationWriteResult(
                status=V2AuditPublicationStatus.IDEMPOTENT,
                reason=None,
                publication_dir=publication_dir,
                audit_payload_sha256=audit_payload_sha256,
            )
        return V2AuditPublicationWriteResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason=(
                "publication_conflict"
                if loaded.reason
                in {
                    "authoritative_audit_publication_mismatch",
                    "publication_envelope_mismatch",
                    "publication_audit_tampered",
                    "publication_incomplete",
                }
                else (loaded.reason or "publication_conflict")
            ),
            publication_dir=publication_dir,
            audit_payload_sha256=audit_payload_sha256,
        )
    if publication_dir.exists() and (not audit_path.exists() or not envelope_path.exists()):
        return V2AuditPublicationWriteResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_incomplete",
            publication_dir=publication_dir,
            audit_payload_sha256=audit_payload_sha256,
        )
    try:
        audit_file_sha256 = _create_only_write_json(audit_path, audit_payload)
        expected_envelope = build_v2_audit_publication_envelope(
            bind=bind,
            audit_payload_sha256=audit_payload_sha256,
            audit_file_sha256=audit_file_sha256,
        )
        _create_only_write_json(envelope_path, expected_envelope)
    except FileExistsError:
        return V2AuditPublicationWriteResult(
            status=V2AuditPublicationStatus.REFUSED,
            reason="publication_conflict",
            publication_dir=publication_dir,
            audit_payload_sha256=audit_payload_sha256,
        )
    return V2AuditPublicationWriteResult(
        status=V2AuditPublicationStatus.CREATED,
        reason=None,
        publication_dir=publication_dir,
        audit_payload_sha256=audit_payload_sha256,
    )
