"""Phase 4.1 immutable frozen baseline binding. Offline; no freeze mutations."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from weather_alpha.phase4.baseline import (
    PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256,
    PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    PHASE4_CORRECTION_LINEAGE_FILE_SHA256,
    PHASE4_CORRECTION_MANIFEST_FILE_SHA256,
    PHASE4_CORRECTION_PROGRESS_FILE_SHA256,
    PHASE4_CORRECTION_RECEIPT_FILE_SHA256,
    PHASE4_FREEZE_FILE_SHA256,
    PHASE4_V2_CANONICAL_SHA256,
    FrozenBaselineBindError,
    bind_frozen_baseline,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_CORRECTION = _REPO_ROOT / PHASE4_CANONICAL_CORRECTION_NAMESPACE
_FREEZE = _REAL_CORRECTION / "reports" / "phase35_v2_dataset_freeze.json"


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = _file_sha(path)
    return rows


@pytest.fixture(scope="module")
def real_correction() -> Path:
    if not _REAL_CORRECTION.is_dir() or not _FREEZE.is_file():
        pytest.skip("canonical frozen correction namespace absent")
    return _REAL_CORRECTION


def test_bind_frozen_baseline_accepts_canonical_immutable_tuple(real_correction: Path) -> None:
    before = _fingerprint(real_correction)
    binding = bind_frozen_baseline(real_correction)
    assert binding.correction_namespace == real_correction.resolve()
    assert binding.freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    assert binding.v2_canonical_sha256 == PHASE4_V2_CANONICAL_SHA256
    assert (
        binding.authoritative_publication_file_sha256
        == PHASE4_AUTHORITATIVE_PUBLICATION_FILE_SHA256
    )
    assert binding.manifest_file_sha256 == PHASE4_CORRECTION_MANIFEST_FILE_SHA256
    assert binding.receipt_file_sha256 == PHASE4_CORRECTION_RECEIPT_FILE_SHA256
    assert binding.lineage_file_sha256 == PHASE4_CORRECTION_LINEAGE_FILE_SHA256
    assert binding.progress_file_sha256 == PHASE4_CORRECTION_PROGRESS_FILE_SHA256
    assert binding.canonical_namespace == PHASE4_CANONICAL_CORRECTION_NAMESPACE
    assert _fingerprint(real_correction) == before


def test_bind_does_not_consult_phase35b_v2_frozen_flag(real_correction: Path) -> None:
    """Authority is the immutable SHA tuple, not a recognition flag / HEAD."""
    binding = bind_frozen_baseline(real_correction)
    assert "PHASE35B_V2_FROZEN" not in binding.as_dict()
    source = Path("src/weather_alpha/phase4/baseline.py").read_text(encoding="utf-8")
    assert "PHASE35B_V2_FROZEN" not in source
    assert "resolve_code_commit" not in source
    assert "offline_v2_corpus_audit" not in source


def test_refuse_copied_alternate_root(tmp_path: Path, real_correction: Path) -> None:
    before = _fingerprint(real_correction)
    copied = tmp_path / "copied-correction"
    shutil.copytree(real_correction, copied)
    with pytest.raises(FrozenBaselineBindError, match=r"canonical|namespace|root"):
        bind_frozen_baseline(copied)
    assert _fingerprint(real_correction) == before


def test_refuse_tampered_freeze_file(
    tmp_path: Path, real_correction: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tamper only a temp copy under a patched correction root; never mutate history."""
    before = _fingerprint(real_correction)
    corr_root = tmp_path / "data/phase35/historical/corrections"
    corr_root.mkdir(parents=True)
    nested = corr_root / real_correction.name
    shutil.copytree(real_correction, nested)
    monkeypatch.setattr(
        "weather_alpha.phase35.full_collection.v2_audit_publication.CORRECTION_RAW_STORAGE_NAMESPACE",
        corr_root.as_posix().rstrip("/") + "/",
    )
    freeze = nested / "reports" / "phase35_v2_dataset_freeze.json"
    payload = json.loads(freeze.read_text(encoding="utf-8"))
    payload["PROVIDER_REQUESTS"] = 999
    freeze.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(FrozenBaselineBindError, match="freeze file sha mismatch"):
        bind_frozen_baseline(nested)
    assert _fingerprint(real_correction) == before


def test_refuse_missing_publication(
    tmp_path: Path, real_correction: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _fingerprint(real_correction)
    corr_root = tmp_path / "data/phase35/historical/corrections"
    corr_root.mkdir(parents=True)
    alt = corr_root / real_correction.name
    shutil.copytree(real_correction, alt)
    monkeypatch.setattr(
        "weather_alpha.phase35.full_collection.v2_audit_publication.CORRECTION_RAW_STORAGE_NAMESPACE",
        corr_root.as_posix().rstrip("/") + "/",
    )
    pub_path = alt / "reports" / "v2_audits" / PHASE4_V2_CANONICAL_SHA256 / "publication.json"
    pub_path.unlink()
    with pytest.raises(FrozenBaselineBindError, match="missing authoritative publication"):
        bind_frozen_baseline(alt)
    assert _fingerprint(real_correction) == before


def test_default_bind_uses_canonical_namespace(real_correction: Path) -> None:
    binding = bind_frozen_baseline()
    assert binding.canonical_namespace == PHASE4_CANONICAL_CORRECTION_NAMESPACE
    assert binding.freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
