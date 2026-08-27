"""Phase 4 immutable frozen baseline binding.

Validates the archived Phase35B V2 freeze tuple directly against physical
artifacts. Authority is the immutable SHA tuple and provenance files, not a
post-freeze recognition flag and not current git HEAD.
Never mutates historical evidence.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from weather_alpha.phase35.full_collection.v2_audit_publication import (
    canonical_physical_correction_namespace,
)

PHASE4_CANONICAL_CORRECTION_ID = "phase35-clob-correction-738f3d48dd0f"
PHASE4_CANONICAL_CORRECTION_NAMESPACE = (
    "data/phase35/historical/corrections/phase35-clob-correction-738f3d48dd0f"
)
PHASE4_FREEZE_ARTIFACT_RELATIVE = "reports/phase35_v2_dataset_freeze.json"
PHASE4_FREEZE_FILE_SHA256 = "e04e11acc23e52d90c6ea506ec435d7bdc56ccb13fa9782160a9ac016d16266d"
PHASE4_V2_CANONICAL_SHA256 = "839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca"
PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256 = (
    "98a2eec7e496c3aa4b2f144a20ffbcbd775cdc8af198144ed0a757695c040950"
)
PHASE4_CORRECTION_MANIFEST_FILE_SHA256 = (
    "eee34234de07da0a7a88f0d027a9e6fcf13489ebb520bee06677b1c87f63e553"
)
PHASE4_CORRECTION_RECEIPT_FILE_SHA256 = (
    "fc94c36caccfad12ecd48e6e4f751cd5448bf2c25e93fbc5a2842d1f85649e3b"
)
PHASE4_CORRECTION_LINEAGE_FILE_SHA256 = (
    "4b7bb8222618411661a3d427ccc595a4d67d99848e3e5883ca0a8540f9b0ee46"
)
PHASE4_CORRECTION_PROGRESS_FILE_SHA256 = (
    "0e6c18170c389edd77e518588a5f93f3f833ccd542645f11b88ad9ccab734c49"
)

_V2_FREEZE_NAME = "phase35_v2_dataset_freeze.json"
_MANIFEST_NAME = "correction-manifest.json"
_RECEIPT_NAME = "correction-authorization.json"
_LINEAGE_NAME = "correction_lineage.json"
_PROGRESS_NAME = "progress.json"
_PUBLICATION_NAME = "publication.json"


class FrozenBaselineBindError(ValueError):
    """Raised when the immutable Phase 4 baseline tuple cannot be bound."""


@dataclass(frozen=True, slots=True)
class FrozenBaselineBinding:
    correction_namespace: Path
    canonical_namespace: str
    freeze_path: Path
    freeze_file_sha256: str
    v2_canonical_sha256: str
    authoritative_publication_path: Path
    authoritative_publication_file_sha256: str
    manifest_file_sha256: str
    receipt_file_sha256: str
    lineage_file_sha256: str
    progress_file_sha256: str
    parent_ecmwf_namespace: str
    freeze_payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "AUTHORITATIVE_PUBLICATION_FILE_SHA256": self.authoritative_publication_file_sha256,
            "CANONICAL_CORRECTION_NAMESPACE": self.canonical_namespace,
            "CORRECTION_LINEAGE_FILE_SHA256": self.lineage_file_sha256,
            "CORRECTION_MANIFEST_FILE_SHA256": self.manifest_file_sha256,
            "CORRECTION_PROGRESS_FILE_SHA256": self.progress_file_sha256,
            "CORRECTION_RECEIPT_FILE_SHA256": self.receipt_file_sha256,
            "FREEZE_FILE_SHA256": self.freeze_file_sha256,
            "PARENT_ECMWF_NAMESPACE": self.parent_ecmwf_namespace,
            "V2_CANONICAL_SHA256": self.v2_canonical_sha256,
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require_file(path: Path, label: str) -> Path:
    if not path.is_file():
        raise FrozenBaselineBindError(f"missing {label}: {path.as_posix()}")
    return path


def _require_sha(path: Path, expected: str, label: str) -> str:
    actual = _file_sha256(path)
    if actual != expected:
        raise FrozenBaselineBindError(f"{label} sha mismatch: expected {expected}, got {actual}")
    return actual


def _load_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FrozenBaselineBindError(f"unreadable json: {path.as_posix()}") from exc
    if not isinstance(payload, dict):
        raise FrozenBaselineBindError(f"expected json object: {path.as_posix()}")
    return payload


def _default_correction_namespace() -> Path:
    return Path(PHASE4_CANONICAL_CORRECTION_NAMESPACE)


def bind_frozen_baseline(
    correction_namespace: Path | None = None,
) -> FrozenBaselineBinding:
    """Bind Phase 4 research to the immutable freeze tuple.

    Fail closed on alternate/copied roots, missing artifacts, or SHA mismatch.
    Does not read post-freeze recognition flags and does not resolve git HEAD.
    """

    namespace = (correction_namespace or _default_correction_namespace()).resolve()
    if not namespace.is_dir():
        raise FrozenBaselineBindError(f"correction namespace is not a directory: {namespace}")

    canonical = canonical_physical_correction_namespace(namespace)
    if canonical is None:
        raise FrozenBaselineBindError(
            "correction namespace is outside the canonical Phase35 correction root"
        )
    if canonical != PHASE4_CANONICAL_CORRECTION_NAMESPACE:
        raise FrozenBaselineBindError(
            f"correction namespace mismatch: expected {PHASE4_CANONICAL_CORRECTION_NAMESPACE}, "
            f"got {canonical}"
        )
    if namespace.name != PHASE4_CANONICAL_CORRECTION_ID:
        raise FrozenBaselineBindError("correction id does not match canonical baseline")

    freeze_path = _require_file(namespace / "reports" / _V2_FREEZE_NAME, "freeze artifact")
    freeze_sha = _require_sha(freeze_path, PHASE4_FREEZE_FILE_SHA256, "freeze file")
    freeze_payload = _load_json_object(freeze_path)

    if str(freeze_payload.get("CORRECTION_NAMESPACE") or "") != (
        PHASE4_CANONICAL_CORRECTION_NAMESPACE
    ):
        raise FrozenBaselineBindError("freeze CORRECTION_NAMESPACE mismatch")
    if str(freeze_payload.get("CORRECTION_ID") or "") != PHASE4_CANONICAL_CORRECTION_ID:
        raise FrozenBaselineBindError("freeze CORRECTION_ID mismatch")
    if str(freeze_payload.get("CORRECTED_AUDIT_CANONICAL_SHA256") or "") != (
        PHASE4_V2_CANONICAL_SHA256
    ):
        raise FrozenBaselineBindError("freeze V2 canonical sha mismatch")
    if str(freeze_payload.get("AUTHORITATIVE_AUDIT_PUBLICATION_PAYLOAD_SHA256") or "") != (
        PHASE4_V2_CANONICAL_SHA256
    ):
        raise FrozenBaselineBindError("freeze authoritative payload sha mismatch")
    if str(freeze_payload.get("AUTHORITATIVE_AUDIT_PUBLICATION_ENVELOPE_FILE_SHA256") or "") != (
        PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256
    ):
        raise FrozenBaselineBindError("freeze authoritative publication file sha mismatch")

    publication_path = _require_file(
        namespace / "reports" / "v2_audits" / PHASE4_V2_CANONICAL_SHA256 / _PUBLICATION_NAME,
        "authoritative publication",
    )
    publication_sha = _require_sha(
        publication_path,
        PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256,
        "authoritative publication file",
    )

    audit_path = _require_file(
        namespace / "reports" / "v2_audits" / PHASE4_V2_CANONICAL_SHA256 / "audit.json",
        "authoritative audit",
    )
    audit_sha = _file_sha256(audit_path)
    if audit_sha != PHASE4_V2_CANONICAL_SHA256:
        raise FrozenBaselineBindError(
            f"authoritative audit file sha mismatch: expected {PHASE4_V2_CANONICAL_SHA256}, "
            f"got {audit_sha}"
        )

    manifest_sha = _require_sha(
        _require_file(namespace / _MANIFEST_NAME, "manifest"),
        PHASE4_CORRECTION_MANIFEST_FILE_SHA256,
        "manifest file",
    )
    receipt_sha = _require_sha(
        _require_file(namespace / _RECEIPT_NAME, "receipt"),
        PHASE4_CORRECTION_RECEIPT_FILE_SHA256,
        "receipt file",
    )
    lineage_sha = _require_sha(
        _require_file(namespace / _LINEAGE_NAME, "lineage"),
        PHASE4_CORRECTION_LINEAGE_FILE_SHA256,
        "lineage file",
    )
    progress_sha = _require_sha(
        _require_file(namespace / _PROGRESS_NAME, "progress"),
        PHASE4_CORRECTION_PROGRESS_FILE_SHA256,
        "progress file",
    )

    for field, expected in (
        ("CORRECTION_MANIFEST_FILE_SHA256", PHASE4_CORRECTION_MANIFEST_FILE_SHA256),
        ("CORRECTION_RECEIPT_FILE_SHA256", PHASE4_CORRECTION_RECEIPT_FILE_SHA256),
        ("CORRECTION_LINEAGE_FILE_SHA256", PHASE4_CORRECTION_LINEAGE_FILE_SHA256),
    ):
        if str(freeze_payload.get(field) or "") != expected:
            raise FrozenBaselineBindError(f"freeze {field} mismatch")

    parent = str(freeze_payload.get("PARENT_ECMWF_NAMESPACE") or "").strip()
    if not parent:
        raise FrozenBaselineBindError("freeze missing PARENT_ECMWF_NAMESPACE")

    return FrozenBaselineBinding(
        correction_namespace=namespace,
        canonical_namespace=canonical,
        freeze_path=freeze_path,
        freeze_file_sha256=freeze_sha,
        v2_canonical_sha256=PHASE4_V2_CANONICAL_SHA256,
        authoritative_publication_path=publication_path,
        authoritative_publication_file_sha256=publication_sha,
        manifest_file_sha256=manifest_sha,
        receipt_file_sha256=receipt_sha,
        lineage_file_sha256=lineage_sha,
        progress_file_sha256=progress_sha,
        parent_ecmwf_namespace=parent,
        freeze_payload=dict(freeze_payload),
    )
