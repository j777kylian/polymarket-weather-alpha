"""Phase35B V2 correction-recovery path tests.

Offline only: fake local artifacts and the immutable first-recovery corpus.
Does not contact providers, authorize real recovery, or mutate historical data.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.fakes import RecordingGetTransport
from weather_alpha.http.readonly import ReadOnlyHttpClient, ReadOnlyTransport
from weather_alpha.phase35.full_collection.clob_contract import canonical_clob_identity
from weather_alpha.phase35.full_collection.corpus import FullCollectionCorpusAssembler
from weather_alpha.phase35.full_collection.correction_recovery import (
    CorrectionAuthorizationError,
    CorrectionOverlayService,
    CorrectionRecoveryService,
    _bind_parent_ecmwf_namespace,
    create_correction_authorization_receipt,
    create_correction_recovery_manifest,
    derive_v2_correction_targets,
    load_authorized_correction_manifest,
)
from weather_alpha.phase35.full_collection.orchestrator import CollectionStage
from weather_alpha.phase35.full_collection.policy import (
    CORRECTION_RAW_STORAGE_NAMESPACE,
    CORRECTION_REASON_MISSING_CANONICAL_FAMILY_OWNED_HISTORY,
    FIRST_RECOVERY_COLLECTION_ID,
    RECOVERY_RAW_STORAGE_NAMESPACE,
    V2_CORRECTION_PROVENANCE_COUNT,
    V2_CORRECTION_TARGET_COUNT,
)
from weather_alpha.phase35.full_collection.provenance import persist_raw_atomically
from weather_alpha.phase35.full_collection.v2_protocol import offline_v2_corpus_audit

REAL_FIRST_RECOVERY = Path("data/phase35/historical/recoveries") / FIRST_RECOVERY_COLLECTION_ID
REAL_CORRECTION = Path("data/phase35/historical/corrections/phase35-clob-correction-8d49dedc30d6")
CORRECTION_COMMIT = "correction-test-commit-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _clock() -> datetime:
    return datetime(2026, 8, 20, 16, 0, tzinfo=UTC)


def _http(transport: ReadOnlyTransport) -> ReadOnlyHttpClient:
    return ReadOnlyHttpClient(
        transport=transport,
        max_retries=0,
        retry_statuses=frozenset(),
        sleeper=lambda _seconds: None,
    )


def _clob_history_payload() -> dict[str, object]:
    return {
        "history": [
            {"t": int(datetime(2026, 5, 18, 12, tzinfo=UTC).timestamp()), "p": 0.41},
        ]
    }


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        rows[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


def _ledger_line(
    *,
    identity: str,
    market: str,
    start_ts: int,
    end_ts: int,
    classification: str,
    collection_id: str = "synthetic-first-recovery",
) -> str:
    row = {
        "attempt_number": 1,
        "attempt_timestamp_utc": "2026-05-19T12:00:00+00:00",
        "canonical_request_identity": identity,
        "collection_id": collection_id,
        "collection_status": None,
        "content_sha256": None,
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
        "stable_raw_provenance_path": None,
    }
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


def _write_synthetic_first_recovery(root: Path) -> Path:
    """Cross-assigned family with ledger authoritative over lying map/parsed."""

    start_ts = 1_748_000_000
    end_ts = 1_748_100_000
    wrong_token = "tok-wrong"
    correct_token = "tok-family"
    wrong_identity = canonical_clob_identity(
        market=wrong_token, start_ts=start_ts, end_ts=end_ts, fidelity=60
    )
    namespace = root / "synthetic-first-recovery"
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
    (namespace / "events" / "accepted.json").write_text(
        json.dumps(families, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (namespace / "expected_cells.json").write_text("[]\n", encoding="utf-8")
    # Map/parsed deliberately disagree with ledger market/window.
    cell_map = {wrong_identity: [{"event_family_id": "fam-a", "checkpoint": 24, "city": "london"}]}
    (namespace / "plans" / "clob_cell_map.json").write_text(
        json.dumps(cell_map, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    parsed = [
        {
            "identity": wrong_identity,
            "params": {"market": "tok-parsed-lie", "startTs": 1, "endTs": 2, "fidelity": 60},
            "points": [{"observed_at": "2026-05-18T12:00:00+00:00", "price": 0.4}],
            "classification": "SUCCESS",
        }
    ]
    (namespace / "parsed" / "clob.json").write_text(
        json.dumps(parsed, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (namespace / "ledger.jsonl").write_text(
        _ledger_line(
            identity=wrong_identity,
            market=wrong_token,
            start_ts=start_ts,
            end_ts=end_ts,
            classification="SUCCESS",
        )
        + "\n",
        encoding="utf-8",
    )
    (namespace / "progress.json").write_text(
        json.dumps(
            {
                "collection_id": "synthetic-first-recovery",
                "manifest_sha256": "a" * 64,
                "stage": "COMPLETE",
                "terminal": True,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return namespace


def test_real_first_recovery_derives_exactly_five_correction_identities() -> None:
    assert REAL_FIRST_RECOVERY.is_dir()
    derivation = derive_v2_correction_targets(REAL_FIRST_RECOVERY)
    assert derivation.correction_clob_identity_count == V2_CORRECTION_TARGET_COUNT
    assert derivation.correction_gamma_identity_count == 0
    assert derivation.correction_ecmwf_identity_count == 0
    assert len(derivation.identities) == V2_CORRECTION_TARGET_COUNT
    assert len(derivation.provenance) == V2_CORRECTION_PROVENANCE_COUNT
    assert set(derivation.identities) == {
        "clob:range:0e5e70dd308314b2852f0b07b63a8be38ee83a8d09bd138e494fda05b6a34ca5",
        "clob:range:4ba45ae25dc365d0ec3198b1b90be361a9ad04edaecba25e1a9b67290d4d00a3",
        "clob:range:85b91fa405262a54698ad649c576b0881e55d97ad4fb21d9b8bd6974c0f2a789",
        "clob:range:bec243e7a820d4f77e3fe0dec77b0c841611bd9948ef7e4b11e94c4f6ea7ac9b",
        "clob:range:fae1e9afa121cb5f71ef855966406b30b8e5001637146bf425580d5f2351e4c9",
    }
    for row in derivation.provenance:
        assert row.incorrect_old_identity
        assert row.incorrect_old_token
        assert row.correct_token
        assert row.correct_token != row.incorrect_old_token
        assert row.ledger_evidence_collection_id == FIRST_RECOVERY_COLLECTION_ID
        assert row.reason == CORRECTION_REASON_MISSING_CANONICAL_FAMILY_OWNED_HISTORY


def test_ledger_wins_when_map_and_parsed_conflict(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    start_ts = 1_748_000_000
    end_ts = 1_748_100_000
    correct_identity = canonical_clob_identity(
        market="tok-family", start_ts=start_ts, end_ts=end_ts, fidelity=60
    )
    wrong_identity = canonical_clob_identity(
        market="tok-wrong", start_ts=start_ts, end_ts=end_ts, fidelity=60
    )
    derivation = derive_v2_correction_targets(namespace)
    assert derivation.identities == (correct_identity,)
    assert derivation.provenance[0].incorrect_old_identity == wrong_identity
    assert derivation.provenance[0].incorrect_old_token == "tok-wrong"
    assert derivation.provenance[0].correct_token == "tok-family"
    assert derivation.provenance[0].start_ts == start_ts
    assert derivation.provenance[0].end_ts == end_ts


def test_correction_path_never_uses_legacy_435_recovery_builder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from weather_alpha.phase35.full_collection import correction_recovery as mod
    from weather_alpha.phase35.full_collection import recovery as legacy

    banned = MagicMock(side_effect=AssertionError("legacy 435 recovery planner must not be used"))
    monkeypatch.setattr(legacy, "derive_clob_recovery_targets", banned)
    monkeypatch.setattr(legacy, "create_clob_recovery_manifest", banned)
    if hasattr(mod, "derive_clob_recovery_targets"):
        monkeypatch.setattr(mod, "derive_clob_recovery_targets", banned)
    if hasattr(mod, "create_clob_recovery_manifest"):
        monkeypatch.setattr(mod, "create_clob_recovery_manifest", banned)

    namespace = _write_synthetic_first_recovery(tmp_path)
    derivation = derive_v2_correction_targets(namespace)
    assert derivation.correction_clob_identity_count == 1
    created = create_correction_recovery_manifest(
        destination=tmp_path / "correction-manifest.json",
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    assert created.written is True
    assert created.payload["CLOB_CORRECTION_IDENTITIES"] == 1
    assert created.payload["GAMMA_CORRECTION_IDENTITIES"] == 0
    assert created.payload["ECMWF_CORRECTION_IDENTITIES"] == 0
    banned.assert_not_called()
    source = inspect.getsource(mod.derive_v2_correction_targets)
    assert "derive_clob_recovery_targets" not in source
    assert "PARENT_CLOB_HTTP_FAILURE_SCALE" not in source
    assert "create_clob_recovery_manifest" not in source


def test_manifest_proves_identity_ownership_reason_and_provenance(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    dest = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=dest,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    entries = created.payload["CORRECTION_ENTRIES"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["original_requested_identity"]
    assert entry["incorrect_old_identity"] == entry["original_requested_identity"]
    assert entry["incorrect_old_token"]
    assert entry["corrected_canonical_token"]
    assert entry["corrected_identity"]
    assert entry["correction_reason"] == CORRECTION_REASON_MISSING_CANONICAL_FAMILY_OWNED_HISTORY
    assert entry["provenance_source"] == "synthetic-first-recovery"
    assert entry["ledger_evidence_collection_id"] == "synthetic-first-recovery"
    assert created.payload["FIRST_RECOVERY_COLLECTION_ID"] == "synthetic-first-recovery"
    assert created.payload["V2_CORRECTION_AUDIT_SOURCE"] == "synthetic-first-recovery"


def test_receipt_binds_namespace_manifest_identities_and_v2_source(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    manifest_path = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    receipt_path = tmp_path / "correction-authorization.json"
    receipt = create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
        authorized_at=datetime(2026, 8, 20, 12, 5, tzinfo=UTC),
    )
    assert receipt.correction_id == created.correction_id
    assert receipt.correction_manifest_sha256 == created.manifest_sha256
    assert tuple(receipt.correction_identities) == created.identities
    assert receipt.v2_correction_audit_source == "synthetic-first-recovery"
    assert receipt.correction_namespace.endswith(created.correction_id)
    authorized = load_authorized_correction_manifest(
        manifest_path,
        authorization_path=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
    )
    assert authorized.network_authorized is True
    assert authorized.correction_identities == created.identities


def test_manifest_tamper_refuses_authorization(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    manifest_path = tmp_path / "correction-manifest.json"
    create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    receipt_path = tmp_path / "correction-authorization.json"
    create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["PLANNED_GETS"].append(payload["PLANNED_GETS"][0])
    payload["CLOB_CORRECTION_IDENTITIES"] = len(payload["PLANNED_GETS"])
    manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(CorrectionAuthorizationError, match="manifest_sha_mismatch"):
        load_authorized_correction_manifest(
            manifest_path,
            authorization_path=receipt_path,
            expected_code_commit=CORRECTION_COMMIT,
        )


def test_receipt_tamper_refuses_authorization(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    manifest_path = tmp_path / "correction-manifest.json"
    create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    receipt_path = tmp_path / "correction-authorization.json"
    create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
    )
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["CORRECTION_MANIFEST_SHA256"] = "0" * 64
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(CorrectionAuthorizationError, match="manifest_sha_mismatch"):
        load_authorized_correction_manifest(
            manifest_path,
            authorization_path=receipt_path,
            expected_code_commit=CORRECTION_COMMIT,
        )


def test_correction_namespace_tamper_refuses_authorization_fail_closed(tmp_path: Path) -> None:
    """CORRECTION_NAMESPACE must be deterministic; caller override / tamper is refuse-closed."""

    namespace = _write_synthetic_first_recovery(tmp_path)
    manifest_path = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    receipt_path = tmp_path / "correction-authorization.json"
    receipt = create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
    )
    expected_namespace = f"{CORRECTION_RAW_STORAGE_NAMESPACE}{created.correction_id}"
    assert receipt.correction_namespace == expected_namespace

    # Change only CORRECTION_NAMESPACE in the persisted receipt.
    persisted = json.loads(receipt_path.read_text(encoding="utf-8"))
    persisted["CORRECTION_NAMESPACE"] = "data/phase35/historical/corrections/attacker-chosen"
    assert persisted["CORRECTION_NAMESPACE"] != expected_namespace
    receipt_path.write_text(
        json.dumps(persisted, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    with pytest.raises(CorrectionAuthorizationError, match="namespace_mismatch") as caught:
        load_authorized_correction_manifest(
            manifest_path,
            authorization_path=receipt_path,
            expected_code_commit=CORRECTION_COMMIT,
        )

    assert caught.value.code == "namespace_mismatch"
    create_params = inspect.signature(create_correction_authorization_receipt).parameters
    assert "correction_namespace" not in create_params
    # Fail-closed: never returns an AuthorizedCorrectionManifest / network_authorized=True.


def test_first_recovery_artifacts_remain_immutable_through_manifest_and_overlay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_ns, correction_ns, parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    before_first = _fingerprint(first_ns)
    before_parent = _fingerprint(parent_ns)
    view_root = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view_root)
    assert _fingerprint(first_ns) == before_first
    assert _fingerprint(parent_ns) == before_parent
    assert view_root.resolve() != first_ns.resolve()


def test_overlay_precedence_feeds_corrected_v2_audit_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    correct_identity = canonical_clob_identity(
        market=CORRECT_TOKEN, start_ts=START_TS, end_ts=END_TS, fidelity=60
    )
    view_root = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view_root)

    first_parsed = json.loads((first_ns / "parsed" / "clob.json").read_text(encoding="utf-8"))
    assert any(row["identity"] != correct_identity for row in first_parsed)

    audit = offline_v2_corpus_audit(view_root)
    assert audit["UNRESOLVED_CORRECTION_CLOB_IDENTITY_COUNT"] == 0
    assert audit["CORRECTION_GAMMA_IDENTITY_COUNT"] == 0
    assert audit["CORRECTION_ECMWF_IDENTITY_COUNT"] == 0
    view_map = json.loads((view_root / "plans" / "clob_cell_map.json").read_text(encoding="utf-8"))
    assert correct_identity in view_map
    assert view_map[correct_identity][0]["event_family_id"] == "fam-a"


def test_execution_refused_without_receipt_and_no_network(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    manifest_path = tmp_path / "correction-manifest.json"
    create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    http = MagicMock()
    service = CorrectionRecoveryService(
        manifest_path=manifest_path,
        authorization_path=tmp_path / "absent-correction-authorization.json",
        correction_root=tmp_path / "corrections",
        first_recovery_namespace=namespace,
        http=http,
        expected_code_commit=CORRECTION_COMMIT,
    )
    with pytest.raises(CorrectionAuthorizationError, match="missing_authorization"):
        service.run()
    http.get.assert_not_called()
    http.request.assert_not_called()
    params = inspect.signature(CorrectionRecoveryService.__init__).parameters
    for forbidden in ("network_authorized", "enable_network", "force_network", "allow_network"):
        assert forbidden not in params


def test_plan_audit_overlay_paths_have_no_network_methods(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    http = MagicMock()
    derive_v2_correction_targets(first_ns)
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")
    offline_v2_corpus_audit(correction_ns / "corrected_audit_view")
    http.get.assert_not_called()
    http.request.assert_not_called()


def test_real_five_identity_manifest_shape_offline(tmp_path: Path) -> None:
    """Manifest from real first recovery is offline-only and exactly-five bound."""

    before = _fingerprint(REAL_FIRST_RECOVERY)
    created = create_correction_recovery_manifest(
        destination=tmp_path / "real-correction-manifest.json",
        first_recovery_namespace=REAL_FIRST_RECOVERY,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 15, 0, tzinfo=UTC),
    )
    assert created.payload["CLOB_CORRECTION_IDENTITIES"] == V2_CORRECTION_TARGET_COUNT
    assert created.payload["GAMMA_CORRECTION_IDENTITIES"] == 0
    assert created.payload["ECMWF_CORRECTION_IDENTITIES"] == 0
    assert len(created.payload["CORRECTION_ENTRIES"]) == V2_CORRECTION_PROVENANCE_COUNT
    assert created.payload["FIRST_RECOVERY_COLLECTION_ID"] == FIRST_RECOVERY_COLLECTION_ID
    assert created.payload["V2_CORRECTION_AUDIT_SOURCE"] == FIRST_RECOVERY_COLLECTION_ID
    assert set(created.identities) == set(
        row["corrected_identity"] for row in created.payload["CORRECTION_ENTRIES"]
    )
    after = _fingerprint(REAL_FIRST_RECOVERY)
    assert after == before


def _authorize_five_identity_correction(tmp_path: Path) -> tuple[Path, Path, str, tuple[str, ...]]:
    manifest_path = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=REAL_FIRST_RECOVERY,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 15, 0, tzinfo=UTC),
    )
    assert created.correction_id is not None
    receipt_path = tmp_path / "correction-authorization.json"
    create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
        authorized_at=_clock(),
    )
    return manifest_path, receipt_path, created.correction_id, created.identities


def test_authorized_five_identity_execution_isolates_planned_gets_and_parent(
    tmp_path: Path,
) -> None:
    """Fake transport only: exactly five manifest GETs; first recovery + real artifacts untouched."""

    assert REAL_FIRST_RECOVERY.is_dir()
    assert REAL_CORRECTION.is_dir()
    before_first = _fingerprint(REAL_FIRST_RECOVERY)
    before_correction = _fingerprint(REAL_CORRECTION)

    manifest_path, receipt_path, correction_id, identities = _authorize_five_identity_correction(
        tmp_path
    )
    assert len(identities) == V2_CORRECTION_TARGET_COUNT

    transport = RecordingGetTransport({"/prices-history": _clob_history_payload()})
    service = CorrectionRecoveryService(
        manifest_path=manifest_path,
        authorization_path=receipt_path,
        correction_root=tmp_path / "corrections",
        first_recovery_namespace=REAL_FIRST_RECOVERY,
        http=_http(transport),
        expected_code_commit=CORRECTION_COMMIT,
    )
    result = service.run()

    assert result.correction_id == correction_id
    assert result.planned_gets == V2_CORRECTION_TARGET_COUNT
    assert result.recovered_gets == V2_CORRECTION_TARGET_COUNT
    assert result.failed_gets == 0
    assert result.new_gets == V2_CORRECTION_TARGET_COUNT
    assert result.stage is CollectionStage.COMPLETE
    assert result.terminal is True

    clob_calls = [call for call in transport.calls if "/prices-history" in call[1]]
    assert len(clob_calls) == V2_CORRECTION_TARGET_COUNT
    assert all(method == "GET" for method, _url in transport.calls)
    assert not any("public-search" in url for _method, url in transport.calls)
    assert not any("open-meteo" in url for _method, url in transport.calls)

    namespace = tmp_path / "corrections" / correction_id
    assert namespace.is_dir()
    parsed = json.loads((namespace / "parsed" / "clob.json").read_text(encoding="utf-8"))
    assert {row["identity"] for row in parsed} == set(identities)
    assert (namespace / "plans" / "clob_cell_map.json").is_file()
    assert (namespace / "ledger.jsonl").is_file()
    progress = json.loads((namespace / "progress.json").read_text(encoding="utf-8"))
    assert progress["terminal"] is True
    assert progress["stage"] == CollectionStage.COMPLETE.value
    lineage = json.loads((namespace / "correction_lineage.json").read_text(encoding="utf-8"))
    assert lineage["CORRECTION_ID"] == correction_id
    assert lineage["V2_CORRECTION_AUDIT_SOURCE"] == FIRST_RECOVERY_COLLECTION_ID
    assert lineage["CORRECTION_NAMESPACE"] == f"{CORRECTION_RAW_STORAGE_NAMESPACE}{correction_id}"

    assert _fingerprint(REAL_FIRST_RECOVERY) == before_first
    assert _fingerprint(REAL_CORRECTION) == before_correction
    assert REAL_CORRECTION.resolve() != namespace.resolve()


def test_execution_refuses_non_five_correction_manifest(tmp_path: Path) -> None:
    namespace = _write_synthetic_first_recovery(tmp_path)
    manifest_path = tmp_path / "correction-manifest.json"
    created = create_correction_recovery_manifest(
        destination=manifest_path,
        first_recovery_namespace=namespace,
        code_commit=CORRECTION_COMMIT,
        created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
    )
    assert created.payload["CLOB_CORRECTION_IDENTITIES"] == 1
    receipt_path = tmp_path / "correction-authorization.json"
    create_correction_authorization_receipt(
        manifest_path=manifest_path,
        destination=receipt_path,
        expected_code_commit=CORRECTION_COMMIT,
    )
    transport = RecordingGetTransport({"/prices-history": _clob_history_payload()})
    service = CorrectionRecoveryService(
        manifest_path=manifest_path,
        authorization_path=receipt_path,
        correction_root=tmp_path / "corrections",
        first_recovery_namespace=namespace,
        http=_http(transport),
        expected_code_commit=CORRECTION_COMMIT,
    )
    with pytest.raises(CorrectionAuthorizationError, match="target_count_mismatch") as caught:
        service.run()
    assert caught.value.code == "target_count_mismatch"
    assert transport.calls == []


def test_execution_refuses_preexisting_correction_execution_artifacts(tmp_path: Path) -> None:
    manifest_path, receipt_path, correction_id, _identities = _authorize_five_identity_correction(
        tmp_path
    )
    namespace = tmp_path / "corrections" / correction_id
    namespace.mkdir(parents=True)
    (namespace / "ledger.jsonl").write_text("{}\n", encoding="utf-8")
    transport = RecordingGetTransport({"/prices-history": _clob_history_payload()})
    service = CorrectionRecoveryService(
        manifest_path=manifest_path,
        authorization_path=receipt_path,
        correction_root=tmp_path / "corrections",
        first_recovery_namespace=REAL_FIRST_RECOVERY,
        http=_http(transport),
        expected_code_commit=CORRECTION_COMMIT,
    )
    with pytest.raises(CorrectionAuthorizationError, match="preexisting_execution") as caught:
        service.run()
    assert caught.value.code == "preexisting_execution"
    assert transport.calls == []


PARENT_COLLECTION_ID = "synthetic-parent-collection"
FIRST_RECOVERY_ID = "synthetic-first-recovery"
EVENT_DATE = "2026-05-19"
START_TS = 1_748_000_000
END_TS = 1_748_100_000
CORRECT_TOKEN = "tok-family"


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ecmwf_payload_for_event(event_date: str) -> dict[str, object]:
    times = [f"{event_date}T{hour:02d}:00" for hour in range(24)]
    temps = [12.0 + hour * 0.1 for hour in range(24)]
    return {
        "hourly": {"temperature_2m": temps, "time": times},
        "hourly_units": {"temperature_2m": "°C"},
        "timezone": "UTC",
        "utc_offset_seconds": 0,
    }


def _ledger_line_with_raw(
    *,
    identity: str,
    market: str | None,
    start_ts: int | None,
    end_ts: int | None,
    classification: str,
    collection_id: str,
    content_sha256: str | None,
    stable_raw_provenance_path: str | None,
    provider: str = "polymarket_clob",
    endpoint: str = "https://clob.polymarket.com/prices-history",
) -> str:
    params: dict[str, object] = {}
    if market is not None:
        params = {
            "fidelity": 60,
            "market": market,
            "startTs": start_ts,
            "endTs": end_ts,
        }
    row = {
        "attempt_number": 1,
        "attempt_timestamp_utc": "2026-05-17T12:00:00+00:00",
        "canonical_request_identity": identity,
        "collection_id": collection_id,
        "collection_status": None,
        "content_sha256": content_sha256,
        "endpoint": endpoint,
        "error_class": None,
        "error_detail": None,
        "hash_algorithm": "sha256",
        "http_method": "GET",
        "http_status": 200,
        "latency_ms": 1.0,
        "normalized_request_parameters": params,
        "parser_schema_version": "phase35-full-collection-parser-v1",
        "provider": provider,
        "result_classification": classification,
        "retry_after_seconds": None,
        "stable_raw_provenance_path": stable_raw_provenance_path,
    }
    return json.dumps(row, sort_keys=True, separators=(",", ":"))


def _build_observation_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    clob_points: list[dict[str, object]] | None = None,
    clob_classification: str = "SUCCESS",
    include_base_clob_identity: bool = False,
    with_correction_authorization: bool = True,
) -> tuple[Path, Path, Path]:
    """Canonical parent ECMWF + first recovery + correction overlay under chdir root."""

    monkeypatch.chdir(tmp_path)
    parent_ns = tmp_path / "data/phase35/historical/collections" / PARENT_COLLECTION_ID
    first_ns = tmp_path / RECOVERY_RAW_STORAGE_NAMESPACE / FIRST_RECOVERY_ID
    correction_id = "phase35-clob-correction-obsfixture"
    correction_ns = tmp_path / CORRECTION_RAW_STORAGE_NAMESPACE / correction_id

    family = {
        "event_family_id": "fam-a",
        "date": EVENT_DATE,
        "city": "london",
        "station": "EGLC",
        "timezone_name": "UTC",
        "yes_token_ids": [CORRECT_TOKEN],
        "has_settlement": True,
    }
    base_family = {
        "event_family_id": "fam-b",
        "date": EVENT_DATE,
        "city": "paris",
        "station": "LFPG",
        "timezone_name": "UTC",
        "yes_token_ids": ["tok-base-family"],
        "has_settlement": True,
    }
    expected_cell = {
        "date": EVENT_DATE,
        "city": "london",
        "station": "EGLC",
        "checkpoint": 24,
        "event_family_id": "fam-a",
        "month": "2026-05",
        "ecmwf_run_cycle": "2026-05-17T12:00",
    }
    base_expected_cell = {
        "date": EVENT_DATE,
        "city": "paris",
        "station": "LFPG",
        "checkpoint": 24,
        "event_family_id": "fam-b",
        "month": "2026-05",
        "ecmwf_run_cycle": "2026-05-17T12:00",
    }
    ecmwf_identity = "ecmwf:EGLC:2026-05-17T12:00"
    ecmwf_payload = _ecmwf_payload_for_event(EVENT_DATE)
    ecmwf_raw = persist_raw_atomically(
        parent_ns,
        provider="open_meteo_single_runs",
        day=EVENT_DATE,
        payload=ecmwf_payload,
    )
    parent_families = [family, base_family] if include_base_clob_identity else [family]
    parent_expected = (
        [expected_cell, base_expected_cell] if include_base_clob_identity else [expected_cell]
    )
    _write_json(parent_ns / "events" / "accepted.json", parent_families)
    _write_json(parent_ns / "expected_cells.json", parent_expected)
    _write_json(
        parent_ns / "parsed" / "ecmwf.json",
        [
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
        ],
    )
    ecmwf_map: dict[str, list[dict[str, object]]] = {ecmwf_identity: [expected_cell]}
    if include_base_clob_identity:
        ecmwf_map[ecmwf_identity] = [expected_cell, base_expected_cell]
    _write_json(parent_ns / "plans" / "ecmwf_cell_map.json", ecmwf_map)
    (parent_ns / "ledger.jsonl").write_text(
        _ledger_line_with_raw(
            identity=ecmwf_identity,
            market=None,
            start_ts=None,
            end_ts=None,
            classification="SUCCESS",
            collection_id=PARENT_COLLECTION_ID,
            content_sha256=ecmwf_raw.content_sha256,
            stable_raw_provenance_path=ecmwf_raw.stable_path,
            provider="open_meteo_single_runs",
            endpoint="https://customer-api.open-meteo.com/v1/forecast",
        )
        + "\n",
        encoding="utf-8",
    )

    wrong_identity = canonical_clob_identity(
        market="tok-wrong", start_ts=START_TS, end_ts=END_TS, fidelity=60
    )
    correct_identity = canonical_clob_identity(
        market=CORRECT_TOKEN, start_ts=START_TS, end_ts=END_TS, fidelity=60
    )
    base_start_ts = START_TS + 1_000
    base_end_ts = END_TS + 1_000
    base_identity = canonical_clob_identity(
        market="tok-base-family",
        start_ts=base_start_ts,
        end_ts=base_end_ts,
        fidelity=60,
    )
    first_ns.mkdir(parents=True)
    _write_json(
        first_ns / "events" / "accepted.json",
        [family, base_family] if include_base_clob_identity else [family],
    )
    _write_json(
        first_ns / "expected_cells.json",
        [expected_cell, base_expected_cell] if include_base_clob_identity else [expected_cell],
    )
    first_map: dict[str, list[dict[str, object]]] = {wrong_identity: [expected_cell]}
    first_parsed: list[dict[str, object]] = [
        {
            "identity": wrong_identity,
            "params": {
                "market": "tok-wrong",
                "startTs": START_TS,
                "endTs": END_TS,
                "fidelity": 60,
            },
            "points": [{"observed_at": "2026-05-17T10:00:00+00:00", "price": 0.4}],
            "classification": "SUCCESS",
        }
    ]
    first_ledger_lines = [
        _ledger_line(
            identity=wrong_identity,
            market="tok-wrong",
            start_ts=START_TS,
            end_ts=END_TS,
            classification="SUCCESS",
            collection_id=FIRST_RECOVERY_ID,
        )
    ]
    if include_base_clob_identity:
        base_raw = persist_raw_atomically(
            first_ns,
            provider="polymarket_clob_prices_history",
            day=EVENT_DATE,
            payload={"history": [{"t": base_start_ts + 3600, "p": 0.31}]},
        )
        base_cell = dict(base_expected_cell)
        first_map[base_identity] = [base_cell]
        first_parsed.append(
            {
                "identity": base_identity,
                "params": {
                    "market": "tok-base-family",
                    "startTs": base_start_ts,
                    "endTs": base_end_ts,
                    "fidelity": 60,
                },
                "points": [{"observed_at": "2026-05-17T11:00:00+00:00", "price": 0.31}],
                "classification": "SUCCESS",
                "schema_status": "ok",
                "stable_raw_provenance_path": base_raw.stable_path,
                "content_sha256": base_raw.content_sha256,
            }
        )
        first_ledger_lines.append(
            _ledger_line_with_raw(
                identity=base_identity,
                market="tok-base-family",
                start_ts=base_start_ts,
                end_ts=base_end_ts,
                classification="SUCCESS",
                collection_id=FIRST_RECOVERY_ID,
                content_sha256=base_raw.content_sha256,
                stable_raw_provenance_path=base_raw.stable_path,
            )
        )
    _write_json(first_ns / "plans" / "clob_cell_map.json", first_map)
    _write_json(first_ns / "parsed" / "clob.json", first_parsed)
    (first_ns / "ledger.jsonl").write_text("\n".join(first_ledger_lines) + "\n", encoding="utf-8")
    _write_json(
        first_ns / "progress.json",
        {
            "collection_id": FIRST_RECOVERY_ID,
            "manifest_sha256": "a" * 64,
            "stage": "COMPLETE",
            "terminal": True,
        },
    )
    _write_json(
        first_ns / "recovery_lineage.json",
        {
            "CLOB_WINDOW_RULE_VERSION": "phase35-clob-window-rule-v1",
            "PARENT_COLLECTION_ID": PARENT_COLLECTION_ID,
            "PARENT_MANIFEST_SHA256": "b" * 64,
            "RECOVERY_ID": FIRST_RECOVERY_ID,
            "RECOVERY_SCOPE": "CLOB_ONLY",
        },
    )

    points = clob_points
    if points is None:
        points = [{"observed_at": "2026-05-17T10:00:00+00:00", "price": 0.55}]
    clob_body: dict[str, object]
    if clob_classification == "VALID_EMPTY":
        clob_body = {"history": []}
    else:
        clob_body = {
            "history": [
                {
                    "t": int(datetime.fromisoformat(str(point["observed_at"])).timestamp()),
                    "p": point["price"],
                }
                for point in points
                if isinstance(point, dict)
            ]
        }
    correction_ns.mkdir(parents=True)
    clob_raw = persist_raw_atomically(
        correction_ns,
        provider="polymarket_clob_prices_history",
        day=EVENT_DATE,
        payload=clob_body,
    )
    cell = {
        "event_family_id": "fam-a",
        "checkpoint": 24,
        "city": "london",
        "date": EVENT_DATE,
        "station": "EGLC",
        "month": "2026-05",
    }
    _write_json(
        correction_ns / "plans" / "clob_cell_map.json",
        {correct_identity: [cell]},
    )
    parsed_row = {
        "identity": correct_identity,
        "params": {
            "market": CORRECT_TOKEN,
            "startTs": START_TS,
            "endTs": END_TS,
            "fidelity": 60,
        },
        "points": points,
        "classification": clob_classification,
        "schema_status": "empty" if clob_classification == "VALID_EMPTY" else "ok",
        "stable_raw_provenance_path": clob_raw.stable_path,
        "content_sha256": clob_raw.content_sha256,
    }
    _write_json(correction_ns / "parsed" / "clob.json", [parsed_row])
    (correction_ns / "ledger.jsonl").write_text(
        _ledger_line_with_raw(
            identity=correct_identity,
            market=CORRECT_TOKEN,
            start_ts=START_TS,
            end_ts=END_TS,
            classification=clob_classification,
            collection_id=correction_id,
            content_sha256=clob_raw.content_sha256,
            stable_raw_provenance_path=clob_raw.stable_path,
        )
        + "\n",
        encoding="utf-8",
    )
    lineage_payload = {
        "CORRECTION_CODE_COMMIT": CORRECTION_COMMIT,
        "CORRECTION_ID": correction_id,
        "CORRECTION_MANIFEST_SHA256": "c" * 64,
        "CORRECTION_NAMESPACE": f"{CORRECTION_RAW_STORAGE_NAMESPACE}{correction_id}",
        "CORRECTION_SCOPE": "CLOB_CORRECTION_V2",
        "FIRST_RECOVERY_COLLECTION_ID": FIRST_RECOVERY_ID,
        "REQUEST_POLICY_VERSION": "phase35-full-collection-request-policy-v2",
        "V2_CORRECTION_AUDIT_SOURCE": FIRST_RECOVERY_ID,
    }
    if with_correction_authorization:
        manifest_path = tmp_path / f"{correction_id}-manifest.json"
        created = create_correction_recovery_manifest(
            destination=manifest_path,
            first_recovery_namespace=first_ns,
            code_commit=CORRECTION_COMMIT,
            created_at=datetime(2026, 8, 20, 12, 0, tzinfo=UTC),
        )
        receipt_path = tmp_path / f"{correction_id}-authorization.json"
        create_correction_authorization_receipt(
            manifest_path=manifest_path,
            destination=receipt_path,
            expected_code_commit=CORRECTION_COMMIT,
            authorized_at=datetime(2026, 8, 20, 12, 1, tzinfo=UTC),
        )
        shutil.copy2(manifest_path, correction_ns / "correction-manifest.json")
        shutil.copy2(receipt_path, correction_ns / "correction-authorization.json")
        assert created.manifest_sha256 is not None
        lineage_payload["CORRECTION_MANIFEST_SHA256"] = created.manifest_sha256
    _write_json(correction_ns / "correction_lineage.json", lineage_payload)
    return first_ns, correction_ns, parent_ns


def _set_parent_collection_id(first_ns: Path, parent_id: str) -> None:
    path = first_ns / "recovery_lineage.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["PARENT_COLLECTION_ID"] = parent_id
    _write_json(path, payload)


def test_bind_parent_ecmwf_namespace_accepts_canonical_collection_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    bound = _bind_parent_ecmwf_namespace(
        correction_namespace=correction_ns,
        first_recovery_namespace=first_ns,
    )
    assert bound.resolve() == parent_ns.resolve()
    assert (
        bound.as_posix()
        == (
            Path(RECOVERY_RAW_STORAGE_NAMESPACE).parent / "collections" / PARENT_COLLECTION_ID
        ).as_posix()
    )


def test_bind_parent_ecmwf_namespace_rejects_absolute_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    absolute_escape = (tmp_path / "absolute-escape-parent").resolve()
    absolute_escape.mkdir()
    _set_parent_collection_id(first_ns, str(absolute_escape))
    with pytest.raises(ValueError, match="PARENT_COLLECTION_ID"):
        _bind_parent_ecmwf_namespace(
            correction_namespace=correction_ns,
            first_recovery_namespace=first_ns,
        )


def test_bind_parent_ecmwf_namespace_rejects_dotdot_traversal_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    escape_ns = tmp_path / "data/phase35/historical/traversal-escape"
    escape_ns.mkdir(parents=True)
    _set_parent_collection_id(first_ns, "../traversal-escape")
    with pytest.raises(ValueError, match="PARENT_COLLECTION_ID"):
        _bind_parent_ecmwf_namespace(
            correction_namespace=correction_ns,
            first_recovery_namespace=first_ns,
        )


def test_bind_parent_ecmwf_namespace_rejects_nested_path_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    nested = tmp_path / "data/phase35/historical/collections" / "nested-parent" / "child"
    nested.mkdir(parents=True)
    _set_parent_collection_id(first_ns, "nested-parent/child")
    with pytest.raises(ValueError, match="PARENT_COLLECTION_ID"):
        _bind_parent_ecmwf_namespace(
            correction_namespace=correction_ns,
            first_recovery_namespace=first_ns,
        )


@pytest.mark.parametrize("parent_id", [".", ".."])
def test_bind_parent_ecmwf_namespace_rejects_dot_and_dotdot_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parent_id: str
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    _set_parent_collection_id(first_ns, parent_id)
    with pytest.raises(ValueError, match="PARENT_COLLECTION_ID"):
        _bind_parent_ecmwf_namespace(
            correction_namespace=correction_ns,
            first_recovery_namespace=first_ns,
        )


def test_bind_parent_ecmwf_namespace_rejects_root_escape_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    # From collections/, ../../ lands at data/phase35/ — outside the collections root.
    outside = tmp_path / "data/phase35/outside-collections-root"
    outside.mkdir()
    _set_parent_collection_id(first_ns, "../../outside-collections-root")
    with pytest.raises(ValueError, match="PARENT_COLLECTION_ID"):
        _bind_parent_ecmwf_namespace(
            correction_namespace=correction_ns,
            first_recovery_namespace=first_ns,
        )


def test_bind_parent_ecmwf_namespace_rejects_symlink_escape_parent_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    outside = tmp_path / "symlink-escape-target"
    outside.mkdir()
    collections_root = tmp_path / "data/phase35/historical/collections"
    link_id = "symlink-escape-parent"
    os.symlink(outside.resolve(), collections_root / link_id)
    _set_parent_collection_id(first_ns, link_id)
    with pytest.raises(ValueError, match=r"PARENT_COLLECTION_ID|escapes|canonical"):
        _bind_parent_ecmwf_namespace(
            correction_namespace=correction_ns,
            first_recovery_namespace=first_ns,
        )


def test_materialize_refuses_missing_base_ledger_with_mixed_overlay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mixed merged view: base CLOB + overlay; absent base ledger must refuse before observations."""

    first_ns, correction_ns, _parent = _build_observation_fixture(
        tmp_path,
        monkeypatch,
        include_base_clob_identity=True,
    )
    base_identity = canonical_clob_identity(
        market="tok-base-family",
        start_ts=START_TS + 1_000,
        end_ts=END_TS + 1_000,
        fidelity=60,
    )
    lines = [
        line
        for line in (first_ns / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line)["canonical_request_identity"] != base_identity
    ]
    (first_ns / "ledger.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    view = correction_ns / "corrected_audit_view"
    with pytest.raises(ValueError, match="base recovery ledger provenance missing"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=view)
    assert not (view / "observations.json").exists()


def test_materialize_classifies_canonical_base_recovery_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(
        tmp_path,
        monkeypatch,
        include_base_clob_identity=True,
    )
    base_identity = canonical_clob_identity(
        market="tok-base-family",
        start_ts=START_TS + 1_000,
        end_ts=END_TS + 1_000,
        fidelity=60,
    )
    overlay_identity = canonical_clob_identity(
        market=CORRECT_TOKEN, start_ts=START_TS, end_ts=END_TS, fidelity=60
    )
    view = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)
    merged_parsed = json.loads((view / "parsed" / "clob.json").read_text(encoding="utf-8"))
    merged_identities = {row["identity"] for row in merged_parsed}
    assert base_identity in merged_identities
    assert overlay_identity in merged_identities
    assert (view / "observations.json").is_file()


def test_materialize_refuses_missing_correction_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    (correction_ns / "ledger.jsonl").write_text("\n", encoding="utf-8")
    with pytest.raises(ValueError, match="correction overlay ledger provenance missing"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")


def test_materialize_refuses_overlay_identity_without_authorization_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(
        tmp_path,
        monkeypatch,
        with_correction_authorization=False,
    )
    with pytest.raises(ValueError, match="correction overlay authorization missing"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")


def test_materialize_refuses_unauthorized_overlay_identity_membership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    overlay_identity = canonical_clob_identity(
        market=CORRECT_TOKEN, start_ts=START_TS, end_ts=END_TS, fidelity=60
    )
    extra_identity = canonical_clob_identity(
        market="tok-unauthorized", start_ts=START_TS, end_ts=END_TS, fidelity=60
    )
    parsed = json.loads((correction_ns / "parsed" / "clob.json").read_text(encoding="utf-8"))
    cell_map = json.loads(
        (correction_ns / "plans" / "clob_cell_map.json").read_text(encoding="utf-8")
    )
    extra_row = dict(parsed[0])
    extra_row["identity"] = extra_identity
    extra_row["params"] = dict(extra_row["params"])
    extra_row["params"]["market"] = "tok-unauthorized"
    parsed.append(extra_row)
    cell_map[extra_identity] = list(cell_map[overlay_identity])
    _write_json(correction_ns / "parsed" / "clob.json", parsed)
    _write_json(correction_ns / "plans" / "clob_cell_map.json", cell_map)
    with pytest.raises(ValueError, match="not in authorized correction scope"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")


def test_materialize_refuses_parsed_map_identity_divergence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    parsed = json.loads((correction_ns / "parsed" / "clob.json").read_text(encoding="utf-8"))
    parsed[0]["identity"] = "clob:range:tampered"
    _write_json(correction_ns / "parsed" / "clob.json", parsed)
    with pytest.raises(ValueError, match="merged CLOB parsed/map identity coherence"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")


def test_materialize_refuses_ambiguous_overlay_and_base_classification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(
        tmp_path,
        monkeypatch,
        include_base_clob_identity=True,
    )
    base_identity = canonical_clob_identity(
        market="tok-base-family",
        start_ts=START_TS + 1_000,
        end_ts=END_TS + 1_000,
        fidelity=60,
    )
    parsed = json.loads((correction_ns / "parsed" / "clob.json").read_text(encoding="utf-8"))
    parsed.append(
        {
            "identity": base_identity,
            "params": parsed[0]["params"],
            "points": parsed[0]["points"],
            "classification": "SUCCESS",
            "schema_status": "ok",
            "stable_raw_provenance_path": parsed[0]["stable_raw_provenance_path"],
            "content_sha256": parsed[0]["content_sha256"],
        }
    )
    cell_map = json.loads(
        (correction_ns / "plans" / "clob_cell_map.json").read_text(encoding="utf-8")
    )
    cell_map[base_identity] = list(cell_map[parsed[0]["identity"]])
    _write_json(correction_ns / "parsed" / "clob.json", parsed)
    _write_json(correction_ns / "plans" / "clob_cell_map.json", cell_map)
    with pytest.raises(ValueError, match="ambiguous CLOB identity source classification"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")


def test_materialize_writes_observations_from_parent_ecmwf_and_corrected_clob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    before_parent = _fingerprint(parent_ns)
    before_first = _fingerprint(first_ns)
    before_correction_files = {
        rel: digest
        for rel, digest in _fingerprint(correction_ns).items()
        if not rel.startswith("corrected_audit_view/")
    }
    view = correction_ns / "corrected_audit_view"

    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)

    obs_path = view / "observations.json"
    assert obs_path.is_file()
    assert not (view / "selections" / "pit.json").exists()
    observations = json.loads(obs_path.read_text(encoding="utf-8"))
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    assert len(observations) == len(expected) == 1
    row = observations[0]
    assert row["has_price_history"] is True
    assert row["future_leakage"] is False
    assert row["retrospective_substitution"] is False
    assert row["topology_valid"] is True
    assert row["topology_reviewed_quarantine"] is False
    assert row["raw_hash_ok"] is True
    assert _fingerprint(parent_ns) == before_parent
    assert _fingerprint(first_ns) == before_first
    after_correction = {
        rel: digest
        for rel, digest in _fingerprint(correction_ns).items()
        if not rel.startswith("corrected_audit_view/")
    }
    assert after_correction == before_correction_files


def test_materialize_refuses_missing_parent_ecmwf_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    (parent_ns / "parsed" / "ecmwf.json").unlink()
    with pytest.raises(ValueError, match="required parent ECMWF source missing"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")
    assert not (correction_ns / "corrected_audit_view" / "observations.json").exists()


def test_materialize_refuses_parent_ecmwf_payload_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    ecmwf_row = json.loads((parent_ns / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))[0]
    raw_path = parent_ns / Path(ecmwf_row["stable_raw_provenance_path"])
    raw_path.write_text('{"tampered": true}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="parent ECMWF physical payload digest mismatch"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")
    assert not (correction_ns / "corrected_audit_view" / "observations.json").exists()


def test_materialize_refuses_corrected_clob_provenance_tamper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent_ns = _build_observation_fixture(tmp_path, monkeypatch)
    clob_row = json.loads((correction_ns / "parsed" / "clob.json").read_text(encoding="utf-8"))[0]
    raw_path = correction_ns / Path(clob_row["stable_raw_provenance_path"])
    raw_path.write_text('{"history": [{"t": 1, "p": 0.99}]}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="correction overlay physical payload digest mismatch"):
        CorrectionOverlayService(
            first_recovery_namespace=first_ns,
            correction_namespace=correction_ns,
        ).materialize_corrected_audit_view(destination=correction_ns / "corrected_audit_view")
    assert not (correction_ns / "corrected_audit_view" / "observations.json").exists()


def test_materialize_valid_empty_keeps_has_price_history_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(
        tmp_path,
        monkeypatch,
        clob_points=[],
        clob_classification="VALID_EMPTY",
    )
    view = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)
    empty_obs = json.loads((view / "observations.json").read_text(encoding="utf-8"))
    assert len(empty_obs) == 1
    assert empty_obs[0]["has_price_history"] is False
    assert "PRICE_HISTORY_EMPTY" in empty_obs[0]["missing_reasons"]


def test_materialize_no_pre_decision_keeps_has_price_history_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(
        tmp_path,
        monkeypatch,
        clob_points=[{"observed_at": "2026-05-18T10:00:00+00:00", "price": 0.55}],
    )
    view = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)
    post_obs = json.loads((view / "observations.json").read_text(encoding="utf-8"))
    assert len(post_obs) == 1
    assert post_obs[0]["has_price_history"] is False
    assert "NO_PRE_DECISION_PRICE" in post_obs[0]["missing_reasons"]
    assert post_obs[0]["future_leakage"] is False


def test_materialize_observations_match_expected_and_preserve_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    view = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    first = json.loads((view / "observations.json").read_text(encoding="utf-8"))
    second = json.loads((view / "observations.json").read_text(encoding="utf-8"))
    assert len(first) == len(expected)
    assert first == second
    for row in first:
        assert row["retrospective_substitution"] is False
        assert row["future_leakage"] is False
        assert row["topology_valid"] is True
        assert row["topology_reviewed_quarantine"] is False


def test_full_collection_corpus_assembler_consumes_observations_canonical_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ns, correction_ns, _parent = _build_observation_fixture(tmp_path, monkeypatch)
    view = correction_ns / "corrected_audit_view"
    CorrectionOverlayService(
        first_recovery_namespace=first_ns,
        correction_namespace=correction_ns,
    ).materialize_corrected_audit_view(destination=view)
    corpus = FullCollectionCorpusAssembler(
        collection_root=view.parent,
        collection_id=view.name,
    ).assemble()
    assert len(corpus.observations) == len(corpus.expected) == 1
    assert corpus.observations[0].has_price_history is True
    assert corpus.observations[0].retrospective_substitution is False
    assert corpus.observations[0].topology_valid is True
    assert corpus.observations[0].topology_reviewed_quarantine is False
