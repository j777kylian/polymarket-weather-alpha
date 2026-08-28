"""Source-bound ECMWF ensemble member evidence for H3 qualification.

Qualification accepts only parsed member arrays bound to frozen raw provenance.
Caller booleans, arbitrary namespaces, and model probabilities cannot substitute.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from weather_alpha.collectors.weather.parser import parse_open_meteo_response
from weather_alpha.phase4.baseline import bind_frozen_baseline
from weather_alpha.phase35.full_collection.ledger import AppendOnlyLedger, ResultClassification
from weather_alpha.phase35.full_collection.provenance import assert_canonical_path_safe
from weather_alpha.postmortem.method_contract import FROZEN_PARENT_ECMWF_NAMESPACE
from weather_alpha.storage.raw import payload_digest

_MEMBER_KEY_RE = re.compile(r"^.+_member\d+$")
IMMUTABLE_RAW_BYTE_DIGEST_MAPPING_UNAVAILABLE = "immutable_raw_byte_digest_mapping_unavailable"


class _EvidenceConstructionProof:
    """Private construction token; not constructible outside this module."""


@dataclass(frozen=True, slots=True)
class SourceBoundEnsembleMemberSeries:
    event_family_id: str
    ecmwf_identity: str
    content_sha256: str
    stable_raw_provenance_path: str
    member_variable: str
    member_count: int

    def __post_init__(self) -> None:
        if self.member_count <= 0:
            raise ValueError("source-bound ensemble series requires member_count > 0")


@dataclass(frozen=True, slots=True)
class SourceBoundEnsembleCorpusEvidence:
    """Evidence container; empty member_series => NOT_FEASIBLE for H3."""

    member_series: tuple[SourceBoundEnsembleMemberSeries, ...]
    bound_event_family_ids: frozenset[str]
    _proof: _EvidenceConstructionProof = field(repr=False, compare=False)
    feasibility_reason: str | None = None

    def __post_init__(self) -> None:
        if type(self._proof) is not _EvidenceConstructionProof:
            raise TypeError(
                "SourceBoundEnsembleCorpusEvidence must be constructed via "
                "load_source_bound_ensemble_member_evidence()"
            )

    @property
    def ensemble_members_present(self) -> bool:
        return bool(self.member_series)

    def as_dict(self) -> dict[str, Any]:
        return {
            "bound_event_family_ids": sorted(self.bound_event_family_ids),
            "ensemble_members_present": self.ensemble_members_present,
            "feasibility_reason": self.feasibility_reason,
            "member_series": [
                {
                    "content_sha256": item.content_sha256,
                    "ecmwf_identity": item.ecmwf_identity,
                    "event_family_id": item.event_family_id,
                    "member_count": item.member_count,
                    "member_variable": item.member_variable,
                    "stable_raw_provenance_path": item.stable_raw_provenance_path,
                }
                for item in self.member_series
            ],
        }


def _load_json_list(path: Path) -> list[Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"expected json list: {path.as_posix()}")
    return payload


def _load_json_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected json object: {path.as_posix()}")
    return payload


def _assert_frozen_parent_ecmwf_namespace(parent: Path) -> Path:
    resolved = parent.resolve()
    expected = (Path.cwd() / FROZEN_PARENT_ECMWF_NAMESPACE).resolve()
    if resolved != expected:
        raise ValueError(
            "H3 ensemble evidence refused: parent ECMWF namespace mismatch against "
            f"frozen constant {FROZEN_PARENT_ECMWF_NAMESPACE!r}"
        )
    binding = bind_frozen_baseline(None)
    bound_parent = Path(binding.parent_ecmwf_namespace)
    if not bound_parent.is_absolute():
        bound_parent = Path.cwd() / bound_parent
    if resolved != bound_parent.resolve():
        raise ValueError("H3 ensemble evidence refused: parent namespace disagrees with baseline")
    return resolved


def _identity_family_map(parent: Path) -> dict[str, str]:
    cell_map = _load_json_object(parent / "plans" / "ecmwf_cell_map.json")
    out: dict[str, str] = {}
    for identity, cells in cell_map.items():
        if not isinstance(cells, list):
            continue
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            family_id = str(cell.get("event_family_id") or "")
            if family_id:
                out.setdefault(str(identity), family_id)
    return out


def _raw_has_member_arrays(payload: Mapping[str, Any]) -> tuple[str, int] | None:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        return None
    for key, series in hourly.items():
        if key == "time":
            continue
        if not _MEMBER_KEY_RE.match(str(key)):
            continue
        if isinstance(series, list) and series:
            variable = str(key).rsplit("_member", 1)[0]
            return variable, len(series)
    return None


def _sha256_raw_bytes(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def _immutable_raw_byte_digest_bindings(
    parent: Path,
    ledger: AppendOnlyLedger,
) -> dict[str, tuple[str, str]] | None:
    """Bind ECMWF identities to immutable ledger raw-byte digests only.

    Returns None when the frozen ledger/manifest exposes only canonical JSON
    content digests (payload_digest) rather than authoritative on-disk byte
    SHA256 bindings.
    """

    bindings: dict[str, tuple[str, str]] = {}
    seen_identities: set[str] = set()
    for record in ledger.records():
        identity = record.canonical_request_identity
        if not identity.startswith("ecmwf:"):
            continue
        if record.result_classification != ResultClassification.SUCCESS:
            continue
        if not record.content_sha256 or not record.stable_raw_provenance_path:
            continue
        if identity in seen_identities:
            continue
        seen_identities.add(identity)
        stable = record.stable_raw_provenance_path
        assert_canonical_path_safe(stable)
        runtime = parent / Path(stable)
        if not runtime.is_file():
            return None
        raw_bytes = runtime.read_bytes()
        expected = record.content_sha256.lower()
        observed_bytes = _sha256_raw_bytes(raw_bytes)
        if observed_bytes == expected:
            bindings[identity] = (stable, expected)
            continue
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        if isinstance(payload, dict) and payload_digest(payload) == expected:
            return None
        return None
    if not bindings:
        return None
    return bindings


def _load_byte_digest_bound_raw_payload(
    *,
    parent: Path,
    stable_raw_provenance_path: str,
    expected_raw_byte_sha256: str,
    identity: str,
) -> dict[str, Any]:
    runtime = parent / Path(stable_raw_provenance_path)
    if not runtime.is_file():
        raise ValueError(f"ensemble evidence missing raw payload for {identity}")
    raw_bytes = runtime.read_bytes()
    observed_digest = _sha256_raw_bytes(raw_bytes)
    expected_digest = expected_raw_byte_sha256.lower()
    if observed_digest != expected_digest:
        raise ValueError(
            f"ensemble evidence raw-byte digest mismatch for {identity}: "
            f"ledger={expected_digest} on_disk={observed_digest}"
        )
    payload = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"ensemble evidence raw payload must be object for {identity}")
    return payload


def _empty_evidence(*, feasibility_reason: str) -> SourceBoundEnsembleCorpusEvidence:
    return SourceBoundEnsembleCorpusEvidence(
        member_series=(),
        bound_event_family_ids=frozenset(),
        feasibility_reason=feasibility_reason,
        _proof=_EvidenceConstructionProof(),
    )


def load_source_bound_ensemble_member_evidence() -> SourceBoundEnsembleCorpusEvidence:
    """Bind ensemble member arrays from the frozen ECMWF parent namespace only."""

    parent = _assert_frozen_parent_ecmwf_namespace(Path(FROZEN_PARENT_ECMWF_NAMESPACE))
    ledger_path = parent / "ledger.jsonl"
    if not ledger_path.is_file():
        return _empty_evidence(
            feasibility_reason=IMMUTABLE_RAW_BYTE_DIGEST_MAPPING_UNAVAILABLE,
        )
    ledger = AppendOnlyLedger(ledger_path)
    bindings = _immutable_raw_byte_digest_bindings(parent, ledger)
    if bindings is None:
        return _empty_evidence(
            feasibility_reason=IMMUTABLE_RAW_BYTE_DIGEST_MAPPING_UNAVAILABLE,
        )

    identity_to_family = _identity_family_map(parent)
    series: list[SourceBoundEnsembleMemberSeries] = []
    seen_families: set[str] = set()

    for identity, (stable, digest) in sorted(bindings.items()):
        family_id = identity_to_family.get(identity)
        if not family_id or family_id in seen_families:
            continue
        payload = _load_byte_digest_bound_raw_payload(
            parent=parent,
            stable_raw_provenance_path=stable,
            expected_raw_byte_sha256=digest,
            identity=identity,
        )
        member_info = _raw_has_member_arrays(payload)
        if member_info is None:
            continue
        variable, member_count = member_info
        station_id = identity.split(":")[1] if ":" in identity else ""
        parsed = parse_open_meteo_response(
            dict(payload),
            station_id=station_id,
            provider="open_meteo_single_runs",
            request_url="offline://frozen-ecmwf-ensemble-evidence",
            raw_path=stable,
            content_sha256=digest,
        )
        if not parsed.ensemble_members:
            continue
        seen_families.add(family_id)
        series.append(
            SourceBoundEnsembleMemberSeries(
                event_family_id=family_id,
                ecmwf_identity=identity,
                content_sha256=digest,
                stable_raw_provenance_path=stable,
                member_variable=variable,
                member_count=member_count,
            )
        )

    bound = frozenset(item.event_family_id for item in series)
    return SourceBoundEnsembleCorpusEvidence(
        member_series=tuple(series),
        bound_event_family_ids=bound,
        feasibility_reason=None if series else IMMUTABLE_RAW_BYTE_DIGEST_MAPPING_UNAVAILABLE,
        _proof=_EvidenceConstructionProof(),
    )
