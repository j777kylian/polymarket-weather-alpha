"""Phase45 Stage0: capability audit + pre-heldout method contract (TDD).

No forecast probability calculation. No Phase4 rerun. Offline only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.phase4.baseline import PHASE4_CANONICAL_CORRECTION_NAMESPACE
from weather_alpha.phase4.metrics import PHASE4_SAFE_EPSILON
from weather_alpha.phase35.full_collection.provenance import assert_text_has_no_machine_roots

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_CORRECTION = _REPO_ROOT / PHASE4_CANONICAL_CORRECTION_NAMESPACE


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _fixture_parent(tmp_path: Path) -> Path:
    """Minimal parent ECMWF namespace matching frozen evidence shape."""

    parent = tmp_path / "parent_ecmwf"
    plans = [
        {
            "day": "2026-03-01",
            "endpoint": "https://single-runs-api.open-meteo.com/v1/forecast",
            "identity": f"ecmwf:EGLC:2026-02-26T18:00:{i}",
            "params": {
                "hourly": (
                    "temperature_2m,dew_point_2m,relative_humidity_2m,cloud_cover,"
                    "wind_speed_10m,wind_direction_10m,precipitation,surface_pressure"
                ),
                "latitude": 51.5053,
                "longitude": 0.0553,
                "models": "ecmwf_ifs",
                "run": "2026-02-26T18:00",
                "temperature_unit": "celsius",
                "timezone": "Europe/London",
            },
            "provider": "open_meteo_single_runs",
        }
        for i in range(3)
    ]
    parsed = [
        {
            "available_at": "2026-02-27T00:00:00+00:00",
            "classification": "SUCCESS",
            "content_sha256": f"{i:064x}",
            "identity": plan["identity"],
            "issued_at": "2026-02-26T18:00:00+00:00",
            "kind": "ecmwf",
            "model": "ecmwf_ifs",
            "params": plan["params"],
            "run_param": "2026-02-26T18:00",
            "schema_status": "ok",
            "skipped": False,
            "stable_raw_provenance_path": (
                f"historical/raw/open_meteo_single_runs/2026-03-01/{i:064x}.json"
            ),
        }
        for i, plan in enumerate(plans)
    ]
    raw_payload = {
        "elevation": 5.0,
        "hourly": {
            "temperature_2m": [10.1, 11.2, 12.3],
            "time": [
                "2026-03-01T00:00",
                "2026-03-01T01:00",
                "2026-03-01T02:00",
            ],
        },
        "hourly_units": {"temperature_2m": "°C"},
        "latitude": 51.5053,
        "longitude": 0.0553,
        "timezone": "Europe/London",
    }
    for row in parsed:
        stable = str(row["stable_raw_provenance_path"])
        raw_path = parent / stable
        _write_json(raw_path, raw_payload)
    _write_json(parent / "plans" / "ecmwf.json", plans)
    _write_json(parent / "parsed" / "ecmwf.json", parsed)
    _write_json(
        parent / "expected_cells.json",
        [{"event_family_id": f"fam-{i}", "checkpoint": 24} for i in range(6)],
    )
    _write_json(
        parent / "events" / "accepted.json",
        [{"event_family_id": f"fam-{i}", "has_settlement": True} for i in range(2)],
    )
    return parent


def test_target_alignment_defines_grid_input_and_station_bucket_outcome_bridge() -> None:
    from weather_alpha.phase45.target_alignment import (
        FORECAST_INPUT_ID,
        MODEL_BRIDGE_KIND,
        OUTCOME_ID,
        build_target_alignment,
    )

    alignment = build_target_alignment()
    assert FORECAST_INPUT_ID == "PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX"
    assert OUTCOME_ID == "WUNDERGROUND_STATION_LOCAL_DAY_HIGHEST_TEMP_BUCKET"
    assert alignment.input_id == FORECAST_INPUT_ID
    assert alignment.outcome_id == OUTCOME_ID
    assert alignment.bridge_kind == MODEL_BRIDGE_KIND
    assert alignment.bridge_kind == "EXPLICIT_MODEL_BRIDGE"
    assert alignment.equivalence_asserted is False
    assert "grid" in alignment.non_equivalence_statement.lower()
    assert "station" in alignment.non_equivalence_statement.lower()
    payload = alignment.as_dict()
    assert payload["input_id"] == FORECAST_INPUT_ID
    assert payload["outcome_id"] == OUTCOME_ID
    assert "EQUIVALENCE" not in payload["bridge_kind"]


def test_target_alignment_fail_closed_on_parser_identity_mismatch() -> None:
    from weather_alpha.phase45.target_alignment import (
        TargetAlignmentError,
        build_target_alignment,
        validate_outcome_parser_identity,
    )

    alignment = build_target_alignment()
    validate_outcome_parser_identity(alignment)
    with pytest.raises(TargetAlignmentError, match=r"parser|identity|refuse|fail"):
        validate_outcome_parser_identity(
            alignment,
            claimed_outcome_id="ECMWF_GRID_LOCAL_DAY_HOURLY_MAX_AS_SETTLEMENT",
        )
    with pytest.raises(TargetAlignmentError, match=r"equivalen|refuse|fail"):
        validate_outcome_parser_identity(alignment, allow_equivalence=True)


def test_target_alignment_match_settlement_bucket_validates_open_tails_and_rounding() -> None:
    from datetime import UTC, datetime

    from weather_alpha.phase45.target_alignment import (
        TargetAlignmentError,
        _assert_match_settlement_bucket_geometry,
    )
    from weather_alpha.research.types import ResearchSnapshot

    decision = datetime(2026, 3, 1, tzinfo=UTC)

    def _snap(
        *,
        token: str,
        label: str,
        kind: str,
        unit: str,
        native_min: float | None,
        native_max: float | None,
        c_min: float | None,
        c_max: float | None,
    ) -> ResearchSnapshot:
        return ResearchSnapshot(
            condition_id=f"cond-{token}",
            market_id=None,
            token_id=token,
            city="london",
            station_icao="EGLC",
            event_date="2026-03-01",
            bucket_label=label,
            bucket_kind=kind,
            temperature_celsius_min=c_min,
            temperature_celsius_max=c_max,
            decision_ts=decision,
            market_probability=None,
            executable_entry_price=None,
            best_bid=None,
            best_ask=None,
            midpoint=None,
            spread=None,
            volume=None,
            liquidity=None,
            weather_issued_at=None,
            weather_available_at=None,
            forecast_daily_max_c=None,
            observation_max_so_far_c=None,
            observation_as_of=None,
            settlement_label="No",
            diagnostic_actual_max_c=None,
            provenance_urls=("https://gamma-api.polymarket.com",),
            raw_paths=("historical/raw/x.json",),
            content_hashes=("a" * 64,),
            limitations=(),
            temperature_unit=unit,
            temperature_native_min=native_min,
            temperature_native_max=native_max,
        )

    family = [
        _snap(
            token="below",
            label="6°C or below",
            kind="below",
            unit="C",
            native_min=None,
            native_max=6.0,
            c_min=None,
            c_max=6.0,
        ),
        _snap(
            token="exact",
            label="7°C",
            kind="exact",
            unit="C",
            native_min=7.0,
            native_max=7.0,
            c_min=7.0,
            c_max=7.0,
        ),
        _snap(
            token="above",
            label="8°C or higher",
            kind="above",
            unit="C",
            native_min=8.0,
            native_max=None,
            c_min=8.0,
            c_max=None,
        ),
    ]
    _assert_match_settlement_bucket_geometry(family)

    broken = [
        _snap(
            token="bad",
            label="mystery",
            kind="range",
            unit="C",
            native_min=None,
            native_max=None,
            c_min=None,
            c_max=None,
        )
    ]
    with pytest.raises(TargetAlignmentError, match=r"geometry|unresolved|match|refus"):
        _assert_match_settlement_bucket_geometry(broken)


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_target_alignment_uses_parse_gamma_and_match_bucket_on_frozen_targets() -> None:
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase45.target_alignment import (
        MODEL_BRIDGE_KIND,
        bind_frozen_target_evidence,
    )

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = _REPO_ROOT / parent
    evidence = bind_frozen_target_evidence(
        parent_ecmwf_namespace=parent,
        correction_namespace=_REAL_CORRECTION,
    )
    assert evidence.alignment.bridge_kind == MODEL_BRIDGE_KIND
    assert evidence.alignment.equivalence_asserted is False
    assert evidence.alignment.input_id != evidence.alignment.outcome_id
    assert evidence.settlement_tokens_bound >= 1
    assert evidence.gamma_raw_identities_bound >= 1
    assert evidence.station_identities_bound
    assert any("C:" in g or "F:" in g for g in evidence.native_unit_bucket_geometries_observed)
    assert any(
        kind in g
        for g in evidence.native_unit_bucket_geometries_observed
        for kind in ("below", "above", "exact", "range")
    )
    assert "wunderground" in evidence.market_target_description.lower()
    assert "parse_gamma_market" in evidence.alignment.boundary_semantics
    assert "match_settlement_bucket" in evidence.alignment.boundary_semantics


def test_capability_audit_concludes_c_bucket_outcome_calibration_only(tmp_path: Path) -> None:
    from weather_alpha.phase45.capability_audit import (
        CAPABILITY_C,
        KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
        KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
        KNOWN_EXPECTED_CELL_COUNT,
        audit_evidence_capability,
    )

    parent = _fixture_parent(tmp_path)
    report = audit_evidence_capability(
        parent_ecmwf_namespace=parent,
        accepted_event_family_count=KNOWN_ACCEPTED_EVENT_FAMILY_COUNT,
        expected_cell_count=KNOWN_EXPECTED_CELL_COUNT,
        ecmwf_success_count=KNOWN_ECMWF_IFS_HOURLY_SUCCESS_COUNT,
        verify_counts_against_namespace=False,
    )
    assert report.capability_class == CAPABILITY_C
    assert report.capability_class == "C"
    assert report.capability_label == "BUCKET_OUTCOME_CALIBRATION_ONLY"
    assert report.accepted_event_family_count == 440
    assert report.expected_cell_count == 2640
    assert report.ecmwf_ifs_hourly_point_temperature_success_count == 1329
    assert report.ensemble_members_present is False
    assert report.daily_fields_present is False
    assert report.exact_continuous_wunderground_station_realization_present is False
    # Unbound fixture path must not hardcode Gamma/Wunderground settlement claims.
    assert report.settlement_label_source == "UNBOUND_SETTLEMENT_CLAIM_REFUSED"
    assert report.settlement_tokens_bound == 0
    assert report.market_target_description
    assert report.target_alignment.input_id == "PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX"
    assert (
        report.target_alignment.outcome_id == "WUNDERGROUND_STATION_LOCAL_DAY_HIGHEST_TEMP_BUCKET"
    )
    assert report.target_alignment.equivalence_asserted is False
    blob = json.dumps(report.as_dict()).lower()
    assert "pnl" not in blob
    assert "execution" not in blob
    assert report.as_dict()["unavailable_capabilities"]
    assert any("SIGMA" in item for item in report.unavailable_capabilities)


def test_capability_audit_fail_closed_when_namespace_contradicts_hourly_only(
    tmp_path: Path,
) -> None:
    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        audit_evidence_capability,
    )

    parent = _fixture_parent(tmp_path)
    plans = json.loads((parent / "plans" / "ecmwf.json").read_text(encoding="utf-8"))
    plans[0]["params"]["daily"] = "temperature_2m_max"
    _write_json(parent / "plans" / "ecmwf.json", plans)
    with pytest.raises(CapabilityAuditError, match=r"daily|fail|refus"):
        audit_evidence_capability(
            parent_ecmwf_namespace=parent,
            accepted_event_family_count=2,
            expected_cell_count=6,
            ecmwf_success_count=3,
            verify_counts_against_namespace=True,
        )


def test_capability_audit_fail_closed_on_ensemble_members(tmp_path: Path) -> None:
    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        audit_evidence_capability,
    )

    parent = _fixture_parent(tmp_path)
    raw_path = next((parent / "historical" / "raw").rglob("*.json"))
    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    payload["hourly"]["temperature_2m_member01"] = [1.0, 2.0, 3.0]
    _write_json(raw_path, payload)
    with pytest.raises(CapabilityAuditError, match=r"ensemble|member|fail|refus"):
        audit_evidence_capability(
            parent_ecmwf_namespace=parent,
            accepted_event_family_count=2,
            expected_cell_count=6,
            ecmwf_success_count=3,
            verify_counts_against_namespace=True,
        )


def test_method_contract_declares_c_train_only_model_derived_rules() -> None:
    from weather_alpha.phase4.method_contract import (
        load_prespecified_method_contract as load_phase4_contract,
    )
    from weather_alpha.phase45.method_contract import (
        FORECAST_PROBABILITY_LABEL,
        PHASE45_METHOD_CONTRACT_VERSION,
        PHASE45_MIN_SAMPLES_PER_POOL,
        PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
        PHASE45_POOLING_ORDER,
        PHASE45_VALIDATION_SELECTION_CRITERION,
        serialize_method_contract,
    )
    from weather_alpha.phase45.method_contract import (
        load_prespecified_method_contract as load_phase45_contract,
    )

    contract = load_phase45_contract()
    phase4_contract = load_phase4_contract()
    assert contract.version == PHASE45_METHOD_CONTRACT_VERSION
    assert contract.capability_class == "C"
    assert contract.capability_label == "BUCKET_OUTCOME_CALIBRATION_ONLY"
    assert contract.forecast_probability_label == FORECAST_PROBABILITY_LABEL
    assert FORECAST_PROBABILITY_LABEL == "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY"
    assert contract.forecast_probability_label != "NATIVE_ECMWF_FORECAST_PROBABILITY"
    assert contract.market_price_input_allowed is False
    assert contract.fit_stage == "TRAIN_ONLY"
    assert contract.posttest_tuning_allowed is False
    assert contract.invented_sigma_uncertainty_allowed is False
    assert contract.split_policy == phase4_contract.split_policy
    assert contract.epsilon == PHASE4_SAFE_EPSILON
    assert contract.min_samples_per_pool == PHASE45_MIN_SAMPLES_PER_POOL
    assert contract.min_samples_per_pool == 20
    assert contract.pooling_order == PHASE45_POOLING_ORDER
    assert contract.pooling_order == ("station_month", "station", "city", "global")
    assert contract.validation_candidate_set == PHASE45_POOLING_ORDER
    assert contract.validation_selection_criterion == PHASE45_VALIDATION_SELECTION_CRITERION
    assert contract.validation_selection_criterion == (
        "validation_logloss_then_brier_tiebreak_then_lexical_candidate_id"
    )
    assert contract.no_eligible_candidate_behavior == PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR
    assert "REFUSE" in contract.no_eligible_candidate_behavior
    assert contract.calibration_policy["train_fit_only"] is True
    assert contract.calibration_policy["validation_selection"] == (
        "deterministic_among_fixed_candidate_set_only"
    )
    assert "validation_may_select_among_prespecified_pooling_fallbacks" not in (
        contract.calibration_policy
    )
    assert contract.method_family
    assert contract.calibration_policy
    assert 1 <= len(contract.hypotheses) <= 8
    stages = {item.stage.value for item in contract.hypotheses}
    assert "exploratory" in stages or "validation" in stages
    assert "test" in stages
    encoded = serialize_method_contract(contract)
    assert encoded == serialize_method_contract(contract)
    parsed = json.loads(encoded)
    assert parsed["forecast_probability_label"] == FORECAST_PROBABILITY_LABEL
    assert parsed["invented_sigma_uncertainty_allowed"] is False
    assert parsed["validation_candidate_set"] == list(PHASE45_POOLING_ORDER)
    assert (
        parsed["validation_selection_criterion"]
        == "validation_logloss_then_brier_tiebreak_then_lexical_candidate_id"
    )
    assert "REFUSE" in parsed["no_eligible_candidate_behavior"]
    assert "pnl" not in encoded.lower()
    assert "execution" not in encoded.lower()
    assert parsed["target_alignment"]["input_id"] == "PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX"
    assert (
        parsed["target_alignment"]["outcome_id"]
        == "WUNDERGROUND_STATION_LOCAL_DAY_HIGHEST_TEMP_BUCKET"
    )


def test_method_contract_freezes_validation_candidates_with_no_degrees_of_freedom() -> None:
    from weather_alpha.phase45.method_contract import (
        PHASE45_MIN_SAMPLES_PER_POOL,
        PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR,
        PHASE45_POOLING_ORDER,
        PHASE45_VALIDATION_SELECTION_CRITERION,
        load_prespecified_method_contract,
        select_validation_pooling_candidate,
    )

    contract = load_prespecified_method_contract()
    assert contract.validation_candidate_set == (
        "station_month",
        "station",
        "city",
        "global",
    )
    assert contract.min_samples_per_pool == 20
    # Eligible set is fixed; selection is deterministic: logloss, Brier, lexical.
    selected = select_validation_pooling_candidate(
        candidate_scores={
            "station": {"n": 25, "logloss": 0.40, "brier": 0.22},
            "city": {"n": 40, "logloss": 0.40, "brier": 0.21},
            "global": {"n": 100, "logloss": 0.41, "brier": 0.20},
            "station_month": {"n": 10, "logloss": 0.10, "brier": 0.01},  # ineligible N
        },
        candidate_set=contract.validation_candidate_set,
        min_samples=PHASE45_MIN_SAMPLES_PER_POOL,
    )
    assert selected == "city"  # same logloss as station, better Brier
    selected2 = select_validation_pooling_candidate(
        candidate_scores={
            "station": {"n": 25, "logloss": 0.40, "brier": 0.21},
            "city": {"n": 40, "logloss": 0.40, "brier": 0.21},
            "global": {"n": 100, "logloss": 0.40, "brier": 0.21},
        },
        candidate_set=PHASE45_POOLING_ORDER,
        min_samples=20,
    )
    assert selected2 == "city"  # lexical among equal logloss+Brier
    with pytest.raises(ValueError, match=r"no eligible|REFUSE|candidate"):
        select_validation_pooling_candidate(
            candidate_scores={
                "station_month": {"n": 5, "logloss": 0.1, "brier": 0.1},
                "station": {"n": 8, "logloss": 0.1, "brier": 0.1},
            },
            candidate_set=PHASE45_POOLING_ORDER,
            min_samples=20,
        )
    assert PHASE45_VALIDATION_SELECTION_CRITERION
    assert PHASE45_NO_ELIGIBLE_CANDIDATE_BEHAVIOR.startswith("REFUSE_")


def test_method_contract_reuses_phase4_chronological_split_helper() -> None:
    from weather_alpha.phase4.method_contract import chronological_stage_split as phase4_split
    from weather_alpha.phase45.method_contract import chronological_stage_split as phase45_split

    dates = (
        "2026-03-01",
        "2026-03-10",
        "2026-04-01",
        "2026-04-15",
        "2026-05-01",
        "2026-05-10",
        "2026-05-20",
        "2026-05-29",
    )
    assert phase45_split is phase4_split
    split = phase45_split(dates)
    assert max(split.exploratory) < min(split.validation)
    assert max(split.validation) < min(split.test)


def test_stage0_reports_serialize_root_safe(tmp_path: Path) -> None:
    from weather_alpha.phase45.reports import write_phase45_stage0_reports

    parent = _fixture_parent(tmp_path)
    out = tmp_path / "reports" / "phase45"
    artifacts = write_phase45_stage0_reports(
        output_root=out,
        parent_ecmwf_namespace=parent,
        accepted_event_family_count=440,
        expected_cell_count=2640,
        ecmwf_success_count=1329,
        verify_counts_against_namespace=False,
    )
    assert artifacts.evidence_capability_json_path.is_file()
    assert artifacts.evidence_capability_md_path.is_file()
    contract_path = artifacts.method_contract_json_path
    assert contract_path is not None
    assert contract_path.is_file()
    for path in (
        artifacts.evidence_capability_json_path,
        artifacts.evidence_capability_md_path,
        contract_path,
    ):
        text = path.read_text(encoding="utf-8")
        assert_text_has_no_machine_roots(text)
        assert str(tmp_path) not in text
        assert "/Users/" not in text
    capability = json.loads(artifacts.evidence_capability_json_path.read_text(encoding="utf-8"))
    assert capability["capability_label"] == "BUCKET_OUTCOME_CALIBRATION_ONLY"
    assert capability["ecmwf_ifs_hourly_point_temperature_success_count"] == 1329
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    assert contract["forecast_probability_label"] == "MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY"
    md = artifacts.evidence_capability_md_path.read_text(encoding="utf-8")
    assert "BUCKET_OUTCOME_CALIBRATION_ONLY" in md
    assert "PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX" in md


def test_refuse_writing_reports_under_historical_root(tmp_path: Path) -> None:
    from weather_alpha.phase45.reports import write_phase45_stage0_reports

    parent = _fixture_parent(tmp_path)
    illegal = tmp_path / "data" / "phase35" / "historical" / "phase45_out"
    # Simulate historical path by using the real historical root when present.
    historical = _REPO_ROOT / "data" / "phase35" / "historical"
    if not historical.is_dir():
        pytest.skip("historical root absent")
    with pytest.raises(ValueError, match=r"historical|refus|frozen"):
        write_phase45_stage0_reports(
            output_root=historical / "phase45_illegal",
            parent_ecmwf_namespace=parent,
            accepted_event_family_count=440,
            expected_cell_count=2640,
            ecmwf_success_count=1329,
            verify_counts_against_namespace=False,
        )
    del illegal


def _write_ledger(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _fixture_parent_with_ledger(tmp_path: Path) -> Path:
    """ECMWF fixture plus append-only ledger rows matching parsed digests."""

    import hashlib

    parent = _fixture_parent(tmp_path)
    parsed = json.loads((parent / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))
    ledger_rows = []
    for row in parsed:
        stable = str(row["stable_raw_provenance_path"])
        raw_path = parent / stable
        digest = hashlib.sha256(raw_path.read_bytes()).hexdigest()
        row["content_sha256"] = digest
        ledger_rows.append(
            {
                "attempt_number": 1,
                "attempt_timestamp_utc": "2026-02-27T00:00:00+00:00",
                "canonical_request_identity": row["identity"],
                "collection_id": "fixture-ecmwf",
                "collection_status": "COMPLETE",
                "content_sha256": digest,
                "endpoint": "https://single-runs-api.open-meteo.com/v1/forecast",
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
                "stable_raw_provenance_path": stable,
            }
        )
    _write_json(parent / "parsed" / "ecmwf.json", parsed)
    _write_ledger(parent / "ledger.jsonl", ledger_rows)
    return parent


def test_ecmwf_digest_binding_fail_closed_on_ledger_hash_mismatch(tmp_path: Path) -> None:
    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        _bind_ecmwf_raw_digests,
    )

    parent = _fixture_parent_with_ledger(tmp_path)
    parsed = json.loads((parent / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))
    parsed[0]["content_sha256"] = "0" * 64
    _write_json(parent / "parsed" / "ecmwf.json", parsed)
    success = [row for row in parsed if row.get("classification") == "SUCCESS"]
    with pytest.raises(CapabilityAuditError, match=r"digest|ledger|mismatch|refus"):
        _bind_ecmwf_raw_digests(parent=parent, success_rows=success)


def test_ecmwf_pit_fail_closed_when_available_at_after_decision(tmp_path: Path) -> None:
    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        _verify_ecmwf_pit_for_expected_cells,
    )

    parent = _fixture_parent_with_ledger(tmp_path)
    correction = tmp_path / "correction"
    view = correction / "corrected_audit_view"
    _write_json(
        view / "events" / "accepted.json",
        [
            {
                "event_family_id": "fam-0",
                "has_settlement": True,
                "station": "EGLC",
                "timezone_name": "Europe/London",
                "date": "2026-03-01",
                "yes_token_ids": ["t0"],
            }
        ],
    )
    _write_json(
        view / "expected_cells.json",
        [
            {
                "event_family_id": "fam-0",
                "checkpoint": 24,
                "station": "EGLC",
                "date": "2026-03-01",
                "ecmwf_run_cycle": "2026-02-26T18:00",
            }
        ],
    )
    parsed = json.loads((parent / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))
    # Force future available_at relative to decision_ts for 2026-03-01 checkpoint 24.
    for row in parsed:
        row["available_at"] = "2026-03-01T12:00:00+00:00"
        row["identity"] = "ecmwf:EGLC:2026-02-26T18:00"
    by_id = {str(row["identity"]): row for row in parsed}
    with pytest.raises(CapabilityAuditError, match=r"available_at|decision_ts|PIT|refus"):
        _verify_ecmwf_pit_for_expected_cells(
            parent=parent,
            correction_namespace=correction,
            ecmwf_by_identity=by_id,
        )


def test_ecmwf_pit_fail_closed_when_source_unbound(tmp_path: Path) -> None:
    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        _verify_ecmwf_pit_for_expected_cells,
    )

    parent = _fixture_parent_with_ledger(tmp_path)
    correction = tmp_path / "correction"
    view = correction / "corrected_audit_view"
    _write_json(
        view / "events" / "accepted.json",
        [
            {
                "event_family_id": "fam-0",
                "has_settlement": True,
                "station": "EGLC",
                "timezone_name": "Europe/London",
                "date": "2026-03-01",
                "yes_token_ids": ["t0"],
            }
        ],
    )
    _write_json(
        view / "expected_cells.json",
        [
            {
                "event_family_id": "fam-0",
                "checkpoint": 24,
                "station": "EGLC",
                "date": "2026-03-01",
                "ecmwf_run_cycle": "2026-02-26T18:00",
            }
        ],
    )
    with pytest.raises(CapabilityAuditError, match=r"unbound|source|PIT|refus"):
        _verify_ecmwf_pit_for_expected_cells(
            parent=parent,
            correction_namespace=correction,
            ecmwf_by_identity={},
        )


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_capability_audit_binds_ecmwf_pit_to_raw_digest_and_decision_ts() -> None:
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase45.capability_audit import audit_evidence_capability

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = _REPO_ROOT / parent
    report = audit_evidence_capability(
        parent_ecmwf_namespace=parent,
        correction_namespace=_REAL_CORRECTION,
        verify_counts_against_namespace=True,
        verify_frozen_target_binding=True,
        full_corpus_frozen_target_binding=True,
    )
    assert report.ecmwf_pit_source_bound is True
    assert report.ecmwf_raw_identities_bound == 1329
    assert report.ecmwf_pit_cells_verified >= 1
    assert report.ecmwf_pit_cells_verified <= 2640


def test_capability_audit_fail_closed_without_gamma_when_frozen_binding_required(
    tmp_path: Path,
) -> None:
    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        audit_evidence_capability,
    )

    parent = _fixture_parent(tmp_path)
    with pytest.raises(
        CapabilityAuditError,
        match=r"gamma|settlement|provenance|refus|scoped|correction_namespace",
    ):
        audit_evidence_capability(
            parent_ecmwf_namespace=parent,
            accepted_event_family_count=2,
            expected_cell_count=6,
            ecmwf_success_count=3,
            verify_counts_against_namespace=False,
            verify_frozen_target_binding=True,
            correction_namespace=tmp_path / "missing_correction",
            allowed_event_dates=frozenset({"2026-03-01"}),
        )


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_capability_audit_binds_gamma_settlement_from_frozen_raw_not_hardcoded() -> None:
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase45.capability_audit import audit_evidence_capability

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = _REPO_ROOT / parent
    report = audit_evidence_capability(
        parent_ecmwf_namespace=parent,
        correction_namespace=_REAL_CORRECTION,
        verify_counts_against_namespace=True,
        verify_frozen_target_binding=True,
        full_corpus_frozen_target_binding=True,
    )
    assert report.settlement_label_source == "GAMMA_SETTLEMENT_RAW_HASH_BOUND"
    assert report.settlement_tokens_bound >= 1
    assert report.gamma_raw_identities_bound >= 1
    assert report.exact_continuous_wunderground_station_realization_present is False
    assert "wunderground" in report.market_target_description.lower()
    assert report.station_identities_bound
    assert report.native_unit_bucket_geometries_observed
    blob = json.dumps(report.as_dict())
    assert "GAMMA_SETTLEMENT_RAW_HASH_BOUND" in blob


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_real_frozen_evidence_capability_smoke(tmp_path: Path) -> None:
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase45.reports import write_phase45_stage0_reports_from_frozen_baseline

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    artifacts = write_phase45_stage0_reports_from_frozen_baseline(
        output_root=tmp_path / "phase45_real",
        correction_namespace=_REAL_CORRECTION,
    )
    capability_text = artifacts.evidence_capability_json_path.read_text(encoding="utf-8")
    capability = json.loads(capability_text)
    md = artifacts.evidence_capability_md_path.read_text(encoding="utf-8")
    assert capability["capability_label"] == "BUCKET_OUTCOME_CALIBRATION_ONLY"
    assert "accepted_event_family_count" not in capability
    assert "expected_cell_count" not in capability
    assert "ecmwf_ifs_hourly_point_temperature_success_count" not in capability
    assert capability["allowed_expected_cell_count"] == 2070
    assert capability["allowed_event_date_count"] == 72
    assert capability["ensemble_members_present"] is False
    assert capability["daily_fields_present"] is False
    assert capability["settlement_label_source"] == "GAMMA_SETTLEMENT_RAW_HASH_BOUND"
    assert capability["settlement_tokens_bound"] == 3683
    assert capability["gamma_raw_identities_bound"] == 430
    # Pre-heldout Stage0 must not claim full-corpus settlement / inventory counts.
    for forbidden in ("440", "1329", "2640", "4727", "538"):
        assert forbidden not in capability_text
        assert forbidden not in md
    assert capability["held_out_settlement_labels_not_accessed"] is True
    assert capability["settlement_binding_stages"] == ["train", "validation"]
    limits = "\n".join(capability["evidence_limits"])
    assert "HELD_OUT_SETTLEMENT_LABELS_NOT_ACCESSED=true" in limits
    assert not any(
        str(item).startswith("EXPECTED_CELL_COUNT=") for item in capability["evidence_limits"]
    )
    assert not any(
        str(item).startswith("ACCEPTED_EVENT_FAMILY_COUNT=")
        for item in capability["evidence_limits"]
    )
    assert not any(
        str(item).startswith("ECMWF_IFS_HOURLY_POINT_TEMPERATURE_SUCCESS_COUNT=")
        for item in capability["evidence_limits"]
    )
    assert "ALLOWED_EXPECTED_CELL_COUNT=2070" in limits
    assert binding.parent_ecmwf_namespace.endswith(
        "phase35-hist-2026-03-01-2026-05-29-56d17239452a"
    )


def test_write_stage0_verify_without_allow_list_refuses_before_gamma(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Public Stage0 writer: verify=True without nonempty allow-list fails before Gamma."""

    from weather_alpha.phase45 import capability_audit as phase45_audit
    from weather_alpha.phase45 import target_alignment as phase45_target
    from weather_alpha.phase45.reports import write_phase45_stage0_reports

    parent = _fixture_parent(tmp_path)
    correction = tmp_path / "correction"
    correction.mkdir()
    gamma_bind_calls: list[dict[str, Any]] = []

    def _forbid_bind(**kwargs: Any) -> Any:
        gamma_bind_calls.append(kwargs)
        raise AssertionError("Gamma settlement bind must not run without allow-list")

    monkeypatch.setattr(phase45_target, "bind_frozen_target_evidence", _forbid_bind)
    monkeypatch.setattr(phase45_audit, "bind_frozen_target_evidence", _forbid_bind)

    with pytest.raises(ValueError, match=r"allowed_event_dates|allow-list|refus|scope"):
        write_phase45_stage0_reports(
            output_root=tmp_path / "phase45_unsafe",
            parent_ecmwf_namespace=parent,
            accepted_event_family_count=2,
            expected_cell_count=6,
            ecmwf_success_count=3,
            verify_counts_against_namespace=False,
            verify_frozen_target_binding=True,
            correction_namespace=correction,
            allowed_event_dates=None,
        )
    assert gamma_bind_calls == [], "Gamma bind must not run before allow-list refusal"

    with pytest.raises(ValueError, match=r"allowed_event_dates|allow-list|refus|scope"):
        write_phase45_stage0_reports(
            output_root=tmp_path / "phase45_empty_scope",
            parent_ecmwf_namespace=parent,
            accepted_event_family_count=2,
            expected_cell_count=6,
            ecmwf_success_count=3,
            verify_counts_against_namespace=False,
            verify_frozen_target_binding=True,
            correction_namespace=correction,
            allowed_event_dates=frozenset(),
        )
    assert gamma_bind_calls == [], "empty allow-list must refuse before Gamma bind"


def test_ecmwf_pit_verify_filters_to_allowed_event_dates_only(tmp_path: Path) -> None:
    """PIT verifier must filter to allow-listed dates before cell/family verification.

    Scoped metadata is derived from the fixed chronological split on expected-cell
    dates without settlement labels. TEST cell/family identities must not be
    validated, counted, or looked up in the ECMWF identity map.
    """

    import inspect

    from weather_alpha.phase45.capability_audit import (
        CapabilityAuditError,
        _verify_ecmwf_pit_for_expected_cells,
    )

    sig = inspect.signature(_verify_ecmwf_pit_for_expected_cells)
    assert "allowed_event_dates" in sig.parameters

    parent = _fixture_parent_with_ledger(tmp_path)
    correction = tmp_path / "correction"
    view = correction / "corrected_audit_view"
    _write_json(
        view / "events" / "accepted.json",
        [
            {
                "event_family_id": "fam-train",
                "has_settlement": True,
                "station": "EGLC",
                "timezone_name": "Europe/London",
                "date": "2026-03-01",
                "yes_token_ids": ["t-train"],
            },
            {
                "event_family_id": "fam-test",
                "has_settlement": True,
                "station": "EGLC",
                "timezone_name": "Europe/London",
                "date": "2026-05-29",
                "yes_token_ids": ["t-test"],
            },
        ],
    )
    _write_json(
        view / "expected_cells.json",
        [
            {
                "event_family_id": "fam-train",
                "checkpoint": 24,
                "station": "EGLC",
                "date": "2026-03-01",
                "ecmwf_run_cycle": "2026-02-26T18:00",
            },
            {
                "event_family_id": "fam-test",
                "checkpoint": 24,
                "station": "EGLC",
                "date": "2026-05-29",
                "ecmwf_run_cycle": "2026-05-24T18:00",
            },
        ],
    )
    parsed = json.loads((parent / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))
    for row in parsed:
        row["available_at"] = "2026-02-27T00:00:00+00:00"
        row["identity"] = "ecmwf:EGLC:2026-02-26T18:00"
    by_id = {str(row["identity"]): row for row in parsed}
    looked_up: list[str] = []

    class _IdMap(dict[str, Any]):
        def get(self, key: str, default: Any = None) -> Any:
            looked_up.append(str(key))
            return super().get(key, default)

    allowed = frozenset({"2026-03-01"})
    # Without date filtering, TEST identity absence would raise unbound.
    # With filtering, only TRAIN identity is consulted.
    verified = _verify_ecmwf_pit_for_expected_cells(
        parent=parent,
        correction_namespace=correction,
        ecmwf_by_identity=_IdMap(by_id),
        allowed_event_dates=allowed,
    )
    assert verified == 1
    assert looked_up == ["ecmwf:EGLC:2026-02-26T18:00"]
    assert "ecmwf:EGLC:2026-05-24T18:00" not in looked_up

    # Empty allow-list must refuse rather than silently verify zero / full inventory.
    with pytest.raises(CapabilityAuditError, match=r"allowed_event_dates|allow-list|refus|scope"):
        _verify_ecmwf_pit_for_expected_cells(
            parent=parent,
            correction_namespace=correction,
            ecmwf_by_identity=_IdMap(by_id),
            allowed_event_dates=frozenset(),
        )


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_stage0_preheldout_public_capability_omits_full_inventory_counts(
    tmp_path: Path,
) -> None:
    """Public pre-heldout Stage0 capability reports omit full TEST inventory counts/ids."""

    from weather_alpha.phase45.reports import write_phase45_stage0_reports_from_frozen_baseline

    artifacts = write_phase45_stage0_reports_from_frozen_baseline(
        output_root=tmp_path / "phase45_scoped_public",
        correction_namespace=_REAL_CORRECTION,
    )
    capability_text = artifacts.evidence_capability_json_path.read_text(encoding="utf-8")
    capability = json.loads(capability_text)
    md = artifacts.evidence_capability_md_path.read_text(encoding="utf-8")

    assert "expected_cell_count" not in capability
    assert "accepted_event_family_count" not in capability
    assert "ecmwf_ifs_hourly_point_temperature_success_count" not in capability
    assert not any(
        str(item).startswith("EXPECTED_CELL_COUNT=") for item in capability["evidence_limits"]
    )
    assert not any(
        str(item).startswith("ACCEPTED_EVENT_FAMILY_COUNT=")
        for item in capability["evidence_limits"]
    )
    assert not any(
        str(item).startswith("ECMWF_IFS_HOURLY_POINT_TEMPERATURE_SUCCESS_COUNT=")
        for item in capability["evidence_limits"]
    )
    # Forbidden full-inventory numeric claims must not appear in public scoped text.
    for forbidden in ("440", "1329", "2640", "4727", "538"):
        assert forbidden not in capability_text, f"forbidden full count {forbidden} in json"
        assert forbidden not in md, f"forbidden full count {forbidden} in md"
    assert "accepted_event_family_count" not in md
    assert "ecmwf_ifs_hourly_point_temperature_success_count" not in md
    assert "- accepted_event_family_count=" not in md
    assert "- ecmwf_ifs_hourly_point_temperature_success_count=" not in md
    assert "- expected_cell_count=" not in md
    assert "ACCEPTED_EVENT_FAMILY_COUNT=" not in md
    assert "ECMWF_IFS_HOURLY_POINT_TEMPERATURE_SUCCESS_COUNT=" not in md
    assert "expected_cell_count=2640" not in md
    assert "EXPECTED_CELL_COUNT=2640" not in md

    assert capability["allowed_expected_cell_count"] == 2070
    assert capability["allowed_event_date_count"] == 72
    assert capability["settlement_tokens_bound"] == 3683
    assert capability["gamma_raw_identities_bound"] == 430
    assert capability["ecmwf_pit_cells_verified"] == 2070
    assert capability["ecmwf_raw_identities_bound"] == 1059
    assert "ALLOWED_EXPECTED_CELL_COUNT=2070" in capability["evidence_limits"]
    assert "ALLOWED_EVENT_DATE_COUNT=72" in capability["evidence_limits"]
    assert "allowed_expected_cell_count=2070" in md
    assert "allowed_event_date_count=72" in md

    # Pre-heldout Stage0 must not emit the immutable contract (contains full 2640).
    assert artifacts.method_contract_json_path is None
    assert not (artifacts.output_root / "phase45_method_contract.json").exists()


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_stage0_preheldout_removes_stale_method_contract_from_output_root(
    tmp_path: Path,
) -> None:
    """Preheldout Stage0 writer removes any stale phase45_method_contract.json."""

    from weather_alpha.phase45.reports import write_phase45_stage0_reports_from_frozen_baseline

    out = tmp_path / "phase45_stale_contract"
    out.mkdir(parents=True)
    stale = out / "phase45_method_contract.json"
    stale.write_text('{"expected_cell_count": 2640, "stale": true}\n', encoding="utf-8")
    assert stale.is_file()

    artifacts = write_phase45_stage0_reports_from_frozen_baseline(
        output_root=out,
        correction_namespace=_REAL_CORRECTION,
    )
    assert artifacts.evidence_capability_json_path.is_file()
    assert artifacts.evidence_capability_md_path.is_file()
    assert artifacts.method_contract_json_path is None
    assert not stale.exists()
    assert not (out / "phase45_method_contract.json").exists()
    capability_text = artifacts.evidence_capability_json_path.read_text(encoding="utf-8")
    md = artifacts.evidence_capability_md_path.read_text(encoding="utf-8")
    for forbidden in ("440", "1329", "2640", "4727", "538"):
        assert forbidden not in capability_text
        assert forbidden not in md


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_stage0_preheldout_pit_only_passes_allowed_cells_to_verifier(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Stage0 preheldout: PIT path receives only TRAIN+VALIDATION dates from fixed split."""

    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase4.method_contract import chronological_stage_split
    from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
    from weather_alpha.phase45 import capability_audit as phase45_audit
    from weather_alpha.phase45.reports import write_phase45_stage0_reports_from_frozen_baseline
    from weather_alpha.phase45.rows import _train_validation_allowed_event_dates

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    all_dates = tuple(sorted({str(cell["date"]) for cell in expected if cell.get("date")}))
    split = chronological_stage_split(all_dates)
    test_dates = frozenset(split.test)
    allowed, _ = _train_validation_allowed_event_dates(binding.correction_namespace)
    assert test_dates, "fixture must include held-out TEST dates"
    assert test_dates.isdisjoint(allowed)

    pit_kwargs: list[dict[str, Any]] = []
    real_pit = phase45_audit._verify_ecmwf_pit_for_expected_cells

    def _spy_pit(**kwargs: Any) -> int:
        pit_kwargs.append(kwargs)
        assert kwargs.get("allowed_event_dates") == allowed
        return real_pit(**kwargs)

    monkeypatch.setattr(phase45_audit, "_verify_ecmwf_pit_for_expected_cells", _spy_pit)

    artifacts = write_phase45_stage0_reports_from_frozen_baseline(
        output_root=tmp_path / "phase45_pit_scope",
        correction_namespace=_REAL_CORRECTION,
    )
    assert pit_kwargs, "ECMWF PIT verification must run for Stage0 binding"
    capability = json.loads(artifacts.evidence_capability_json_path.read_text(encoding="utf-8"))
    assert capability["held_out_settlement_labels_not_accessed"] is True
    # Preheldout must not claim full expected-cell PIT inventory (includes TEST).
    assert capability["ecmwf_pit_cells_verified"] != 2640
    assert capability["ecmwf_pit_cells_verified"] <= 2070
    assert capability["ecmwf_pit_cells_verified"] >= 1


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_stage0_from_frozen_never_loads_test_settlement_gamma_raw(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Public pre-heldout Stage0 writer must not deserialize TEST Gamma settlements."""

    from weather_alpha.phase4 import corpus as phase4_corpus
    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase4.method_contract import chronological_stage_split
    from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME
    from weather_alpha.phase35.full_collection.provenance import probe_raw
    from weather_alpha.phase45 import target_alignment as phase45_target
    from weather_alpha.phase45.reports import write_phase45_stage0_reports_from_frozen_baseline

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    all_dates = tuple(sorted({str(cell["date"]) for cell in expected if cell.get("date")}))
    split = chronological_stage_split(all_dates)
    test_dates = frozenset(split.test)
    assert test_dates, "fixture must include held-out TEST dates"

    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = _REPO_ROOT / parent
    gamma_rows = json.loads(
        (parent / "discovery" / "gamma_summaries.json").read_text(encoding="utf-8")
    )
    by_stable = {
        str(row.get("stable_raw_provenance_path") or ""): str(row.get("date") or "")
        for row in gamma_rows
        if isinstance(row, dict)
    }

    bind_calls: list[dict[str, Any]] = []
    gamma_dates_loaded: set[str] = set()
    real_bind = phase4_corpus._bind_token_settlement_labels
    real_probe = probe_raw

    def _spy_bind(**kwargs: Any) -> dict[str, str]:
        bind_calls.append(kwargs)
        allowed = kwargs.get("allowed_event_dates")
        families = [f for f in (kwargs.get("families") or []) if isinstance(f, dict)]
        family_dates = {str(f.get("date") or "") for f in families}
        assert allowed is not None, "Stage0 must pass allowed_event_dates into settlement bind"
        assert test_dates.isdisjoint(frozenset(allowed)), "TEST dates must not be allowed"
        assert test_dates.isdisjoint(family_dates), "TEST families must not reach settlement bind"

        orig_load = phase4_corpus.__dict__["_load_stable_raw"]

        def _load_traced(ns: Path, stable: str) -> Any:
            day = by_stable.get(str(stable), "")
            if day:
                gamma_dates_loaded.add(day)
            return orig_load(ns, stable)

        monkeypatch.setattr(phase4_corpus, "_load_stable_raw", _load_traced)
        try:
            return real_bind(**kwargs)
        finally:
            monkeypatch.setattr(phase4_corpus, "_load_stable_raw", orig_load)

    def _spy_probe(runtime: Path, digest: str) -> Any:
        # Geometry/description loop in bind_frozen_target_evidence loads via probe+read.
        try:
            rel = runtime.resolve().relative_to(parent.resolve()).as_posix()
        except ValueError:
            rel = ""
        day = by_stable.get(rel, "")
        if day:
            gamma_dates_loaded.add(day)
        return real_probe(runtime, digest)

    monkeypatch.setattr(phase4_corpus, "_bind_token_settlement_labels", _spy_bind)
    monkeypatch.setattr(phase45_target, "_bind_token_settlement_labels", _spy_bind)
    monkeypatch.setattr(phase45_target, "probe_raw", _spy_probe)

    artifacts = write_phase45_stage0_reports_from_frozen_baseline(
        output_root=tmp_path / "phase45_preheldout",
        correction_namespace=_REAL_CORRECTION,
    )
    assert bind_calls, "settlement binding must run"
    assert test_dates.isdisjoint(gamma_dates_loaded), (
        "TEST settlement gamma raw must not be deserialized; "
        f"leaked={sorted(test_dates & gamma_dates_loaded)}"
    )
    capability = json.loads(artifacts.evidence_capability_json_path.read_text(encoding="utf-8"))
    assert capability["held_out_settlement_labels_not_accessed"] is True
    assert capability["settlement_tokens_bound"] != 4727
    assert capability["gamma_raw_identities_bound"] != 538
    assert "HELD_OUT_SETTLEMENT_LABELS_NOT_ACCESSED=true" in "\n".join(
        capability["evidence_limits"]
    )


def test_bind_frozen_target_evidence_default_none_propagates_full_selector(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Explicit no-selector API remains backward compatible (allowed_event_dates=None).

    Synthetic only — does not invoke full frozen corpus binding.
    """

    import inspect

    from weather_alpha.phase45.target_alignment import (
        TargetAlignmentError,
        bind_frozen_target_evidence,
    )

    sig = inspect.signature(bind_frozen_target_evidence)
    assert "allowed_event_dates" in sig.parameters
    assert sig.parameters["allowed_event_dates"].default is None

    captured: dict[str, Any] = {}

    def _capture_bind(**kwargs: Any) -> dict[str, str]:
        captured.update(kwargs)
        raise TargetAlignmentError("synthetic-stop-after-bind-args")

    monkeypatch.setattr(
        "weather_alpha.phase45.target_alignment._bind_token_settlement_labels",
        _capture_bind,
    )

    parent = tmp_path / "parent_ecmwf"
    correction = tmp_path / "correction"
    view = correction / "corrected_audit_view"
    (view / "events").mkdir(parents=True)
    (view / "parsed").mkdir(parents=True)
    (parent / "discovery").mkdir(parents=True)
    _write_json(
        view / "events" / "accepted.json",
        [
            {
                "event_family_id": "fam-train",
                "date": "2026-03-01",
                "has_settlement": True,
                "yes_token_ids": ["tok-train"],
            },
            {
                "event_family_id": "fam-test",
                "date": "2026-05-29",
                "has_settlement": True,
                "yes_token_ids": ["tok-test"],
            },
        ],
    )
    _write_json(
        view / "parsed" / "clob.json",
        [
            {"params": {"market": "tok-train"}},
            {"params": {"market": "tok-test"}},
        ],
    )
    _write_json(parent / "discovery" / "gamma_summaries.json", [])

    with pytest.raises(TargetAlignmentError, match="synthetic-stop-after-bind-args"):
        bind_frozen_target_evidence(
            parent_ecmwf_namespace=parent,
            correction_namespace=correction,
        )
    assert captured.get("allowed_event_dates") is None

    captured.clear()
    allowed = frozenset({"2026-03-01"})
    with pytest.raises(TargetAlignmentError, match="synthetic-stop-after-bind-args"):
        bind_frozen_target_evidence(
            parent_ecmwf_namespace=parent,
            correction_namespace=correction,
            allowed_event_dates=allowed,
        )
    assert captured.get("allowed_event_dates") == allowed
    families = captured.get("families") or []
    assert {str(f.get("date") or "") for f in families if isinstance(f, dict)} == {"2026-03-01"}
    assert "tok-test" not in (captured.get("required_token_ids") or set())


def _train_validation_and_test_ecmwf_identities() -> tuple[frozenset[str], frozenset[str]]:
    """Derive TRAIN+VALIDATION vs TEST ECMWF run identities from frozen expected cells."""

    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase4.method_contract import chronological_stage_split
    from weather_alpha.phase35.full_collection.freeze import CORRECTED_AUDIT_VIEW_NAME

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    view = binding.correction_namespace / CORRECTED_AUDIT_VIEW_NAME
    expected = json.loads((view / "expected_cells.json").read_text(encoding="utf-8"))
    families = {
        str(row["event_family_id"]): row
        for row in json.loads((view / "events" / "accepted.json").read_text(encoding="utf-8"))
        if isinstance(row, dict) and row.get("event_family_id")
    }
    all_dates = tuple(sorted({str(cell["date"]) for cell in expected if cell.get("date")}))
    split = chronological_stage_split(all_dates)
    allowed = frozenset(split.exploratory) | frozenset(split.validation)
    test_dates = frozenset(split.test)

    def _idents(dates: frozenset[str]) -> frozenset[str]:
        out: set[str] = set()
        for cell in expected:
            if not isinstance(cell, dict):
                continue
            if str(cell.get("date") or "") not in dates:
                continue
            run_cycle = cell.get("ecmwf_run_cycle")
            if not run_cycle:
                continue
            family = families.get(str(cell.get("event_family_id") or ""))
            station = str(cell.get("station") or (family or {}).get("station") or "")
            out.add(f"ecmwf:{station}:{run_cycle}")
        return frozenset(out)

    return _idents(allowed), _idents(test_dates)


@pytest.mark.skipif(not _REAL_CORRECTION.is_dir(), reason="frozen correction namespace absent")
def test_stage0_preheldout_shape_check_never_sees_test_ecmwf_raw(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Public Stage0 writer: shape checker must not receive TEST ECMWF raw paths."""

    from weather_alpha.phase4.baseline import bind_frozen_baseline
    from weather_alpha.phase45 import capability_audit as phase45_audit
    from weather_alpha.phase45.reports import write_phase45_stage0_reports_from_frozen_baseline

    allowed_ids, test_ids = _train_validation_and_test_ecmwf_identities()
    test_only_ids = test_ids - allowed_ids
    assert test_only_ids, "fixture must include TEST-only ECMWF identities"

    binding = bind_frozen_baseline(_REAL_CORRECTION)
    parent = Path(binding.parent_ecmwf_namespace)
    if not parent.is_absolute():
        parent = _REPO_ROOT / parent
    parsed = json.loads((parent / "parsed" / "ecmwf.json").read_text(encoding="utf-8"))
    stable_by_id = {
        str(row.get("identity") or ""): str(row.get("stable_raw_provenance_path") or "")
        for row in parsed
        if isinstance(row, dict) and row.get("identity")
    }
    test_stables = {stable_by_id[i] for i in test_only_ids if stable_by_id.get(i)}
    assert test_stables, "TEST-only identities must have stable raw paths"

    shape_calls: list[dict[str, Any]] = []
    digest_calls: list[dict[str, Any]] = []
    real_shape = phase45_audit._assert_hourly_point_temperature_only
    real_bind = phase45_audit._bind_ecmwf_raw_digests

    def _spy_shape(plans: Any, raw_paths: list[Path]) -> None:
        shape_calls.append({"plans": plans, "raw_paths": list(raw_paths)})
        leaked = []
        for path in raw_paths:
            rel = path.as_posix()
            for stable in test_stables:
                if rel.endswith(stable) or stable in rel:
                    leaked.append(stable)
        assert not leaked, f"TEST-only ECMWF raw reached shape checker: {leaked[:3]}"
        return real_shape(plans, raw_paths)

    def _spy_bind(*, parent: Path, success_rows: list[dict[str, Any]]) -> int:
        ids = {str(row.get("identity") or "") for row in success_rows if row.get("identity")}
        digest_calls.append({"identities": ids})
        assert test_only_ids.isdisjoint(ids), (
            f"TEST-only ECMWF identities reached digest bind: {sorted(test_only_ids & ids)[:3]}"
        )
        assert ids <= allowed_ids
        return real_bind(parent=parent, success_rows=success_rows)

    monkeypatch.setattr(phase45_audit, "_assert_hourly_point_temperature_only", _spy_shape)
    monkeypatch.setattr(phase45_audit, "_bind_ecmwf_raw_digests", _spy_bind)

    artifacts = write_phase45_stage0_reports_from_frozen_baseline(
        output_root=tmp_path / "phase45_raw_scope",
        correction_namespace=_REAL_CORRECTION,
    )
    assert shape_calls, "ECMWF shape check must run"
    assert digest_calls, "ECMWF digest bind must run"
    capability = json.loads(artifacts.evidence_capability_json_path.read_text(encoding="utf-8"))
    assert capability["ecmwf_raw_identities_bound"] == 1059
    assert capability["ecmwf_pit_cells_verified"] == 2070
    assert len(digest_calls[0]["identities"]) == 1059
