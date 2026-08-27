"""Phase 4.1 frozen research corpus loader: PIT, identity, missingness."""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from weather_alpha.phase4.baseline import (
    PHASE4_CANONICAL_CORRECTION_NAMESPACE,
    PHASE4_FREEZE_FILE_SHA256,
    bind_frozen_baseline,
)
from weather_alpha.phase4.corpus import (
    FORECAST_PROBABILITY_UNAVAILABLE_REASON,
    SETTLEMENT_LABEL_UNAVAILABLE_REASON,
    CorpusIntegrityError,
    Phase4ResearchCorpus,
    Phase4ResearchRow,
    assert_token_owned_by_family,
    load_frozen_research_corpus,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_CORRECTION = _REPO_ROOT / PHASE4_CANONICAL_CORRECTION_NAMESPACE


def _fingerprint(root: Path) -> dict[str, str]:
    rows: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rows[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return rows


@pytest.fixture(scope="module")
def real_binding() -> Any:
    if not (_REAL_CORRECTION / "reports" / "phase35_v2_dataset_freeze.json").is_file():
        pytest.skip("canonical frozen correction namespace absent")
    return bind_frozen_baseline(_REAL_CORRECTION)


def test_load_real_frozen_corpus_binds_baseline_and_preserves_evidence(
    real_binding: Any,
) -> None:
    before = _fingerprint(_REAL_CORRECTION)
    corpus = load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    assert isinstance(corpus, Phase4ResearchCorpus)
    assert corpus.binding.freeze_file_sha256 == PHASE4_FREEZE_FILE_SHA256
    assert len(corpus.rows) == 2640
    assert all(isinstance(row, Phase4ResearchRow) for row in corpus.rows)
    # Controlled limitation: ECMWF provides temperatures, not bucket probabilities.
    assert all(
        row.forecast_probability is None
        and row.forecast_probability_missing_reason == FORECAST_PROBABILITY_UNAVAILABLE_REASON
        for row in corpus.rows
    )
    # Descriptive market semantics only.
    assert all(row.price_semantics == "DESCRIPTIVE_ONLY" for row in corpus.rows)
    # PIT: when present, clocks must respect decision_ts.
    for row in corpus.rows:
        if row.forecast_available_at is not None:
            assert row.forecast_available_at <= row.decision_ts
        if row.market_price is not None:
            assert row.market_price_observed_at is not None
            assert row.market_price_observed_at <= row.decision_ts
            assert row.market_probability == row.market_price
        else:
            assert row.market_probability is None
            assert row.market_probability_missing_reason is not None
    assert _fingerprint(_REAL_CORRECTION) == before


def test_row_carries_required_identity_and_evidence_fields(real_binding: Any) -> None:
    corpus = load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    row = next(r for r in corpus.rows if r.market_price is not None)
    assert row.token_id
    assert row.event_family_id.startswith("event_id:")
    assert row.city and row.station and row.event_date
    assert row.checkpoint_lead_hours in (48, 24, 12, 6, 3, 1)
    assert row.settlement_present is True or row.settlement_present is False
    assert row.decision_ts.tzinfo is not None
    assert row.clob_identity.startswith("clob:range:")
    assert row.ecmwf_identity is None or row.ecmwf_identity.startswith("ecmwf:")
    assert row.track_a_forecast_calibration is not None
    assert row.t0_left_censored is not None
    assert "pnl" not in row.as_dict()
    assert "fill" not in row.as_dict()


def test_valid_empty_price_remains_missing_not_zero(real_binding: Any) -> None:
    corpus = load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    emptyish = [
        row
        for row in corpus.rows
        if row.market_probability_missing_reason
        in {"PRICE_HISTORY_EMPTY", "NO_PRE_DECISION_PRICE", "VALID_EMPTY"}
    ]
    assert emptyish
    assert all(row.market_probability is None for row in emptyish)
    assert all(row.market_price is not None or row.market_price is None for row in emptyish)
    assert 0.0 not in {row.market_probability for row in emptyish}


def test_refuse_future_price_observation() -> None:
    decision = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    with pytest.raises(CorpusIntegrityError, match="observed_at"):
        Phase4ResearchRow(
            token_id="t",
            event_family_id="event_id:1",
            city="london",
            station="EGLC",
            event_date="2026-04-01",
            checkpoint_lead_hours=24,
            decision_ts=decision,
            settlement_present=True,
            settlement_label=None,
            forecast_available_at=decision - timedelta(hours=1),
            forecast_probability=None,
            forecast_probability_missing_reason=FORECAST_PROBABILITY_UNAVAILABLE_REASON,
            market_price=0.4,
            market_price_observed_at=decision + timedelta(seconds=1),
            market_probability=0.4,
            market_probability_missing_reason=None,
            price_semantics="DESCRIPTIVE_ONLY",
            track_a_forecast_calibration=True,
            track_b_fixed_time_market_alpha=True,
            track_c_early_market_alpha_primary=False,
            track_c_left_censored_cohort=False,
            t0_left_censored=False,
            t0_uncensored=True,
            clob_identity="clob:range:abc",
            ecmwf_identity="ecmwf:EGLC:2026-03-31T12:00",
            clob_content_sha256="a" * 64,
            ecmwf_content_sha256="b" * 64,
            pit_classification="PIT_VALID",
        )


def test_refuse_future_forecast_available_at() -> None:
    decision = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    with pytest.raises(CorpusIntegrityError, match="available_at"):
        Phase4ResearchRow(
            token_id="t",
            event_family_id="event_id:1",
            city="london",
            station="EGLC",
            event_date="2026-04-01",
            checkpoint_lead_hours=24,
            decision_ts=decision,
            settlement_present=True,
            settlement_label=None,
            forecast_available_at=decision + timedelta(seconds=1),
            forecast_probability=None,
            forecast_probability_missing_reason=FORECAST_PROBABILITY_UNAVAILABLE_REASON,
            market_price=None,
            market_price_observed_at=None,
            market_probability=None,
            market_probability_missing_reason="PRICE_HISTORY_EMPTY",
            price_semantics="DESCRIPTIVE_ONLY",
            track_a_forecast_calibration=False,
            track_b_fixed_time_market_alpha=False,
            track_c_early_market_alpha_primary=False,
            track_c_left_censored_cohort=False,
            t0_left_censored=False,
            t0_uncensored=False,
            clob_identity="clob:range:abc",
            ecmwf_identity="ecmwf:EGLC:2026-03-31T12:00",
            clob_content_sha256="a" * 64,
            ecmwf_content_sha256="b" * 64,
            pit_classification="PRICE_HISTORY_EMPTY",
        )


def test_refuse_wrong_token_not_owned_by_event() -> None:
    """Token not in family yes_token_ids must be rejected."""
    family = {
        "event_family_id": "event_id:1",
        "yes_token_ids": ["111", "222"],
    }
    assert_token_owned_by_family(family, "111")
    with pytest.raises(CorpusIntegrityError, match="token"):
        assert_token_owned_by_family(family, "999")


def test_no_synthetic_zero_price_substitution() -> None:
    decision = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    row = Phase4ResearchRow(
        token_id="t",
        event_family_id="event_id:1",
        city="london",
        station="EGLC",
        event_date="2026-04-01",
        checkpoint_lead_hours=12,
        decision_ts=decision,
        settlement_present=True,
        settlement_label=None,
        forecast_available_at=decision - timedelta(hours=2),
        forecast_probability=None,
        forecast_probability_missing_reason=FORECAST_PROBABILITY_UNAVAILABLE_REASON,
        market_price=None,
        market_price_observed_at=None,
        market_probability=None,
        market_probability_missing_reason="PRICE_HISTORY_EMPTY",
        price_semantics="DESCRIPTIVE_ONLY",
        track_a_forecast_calibration=True,
        track_b_fixed_time_market_alpha=False,
        track_c_early_market_alpha_primary=False,
        track_c_left_censored_cohort=False,
        t0_left_censored=False,
        t0_uncensored=False,
        clob_identity="clob:range:abc",
        ecmwf_identity="ecmwf:EGLC:2026-03-31T12:00",
        clob_content_sha256="a" * 64,
        ecmwf_content_sha256="b" * 64,
        pit_classification="PRICE_HISTORY_EMPTY",
    )
    assert row.market_probability is None
    assert row.as_dict()["market_probability"] is None


def test_loader_refuses_copied_root(tmp_path: Path) -> None:
    if not (_REAL_CORRECTION / "reports" / "phase35_v2_dataset_freeze.json").is_file():
        pytest.skip("canonical frozen correction namespace absent")
    before = _fingerprint(_REAL_CORRECTION)
    copied = tmp_path / "alt"
    shutil.copytree(_REAL_CORRECTION, copied)
    with pytest.raises(Exception, match=r"canonical|namespace|root"):
        load_frozen_research_corpus(correction_namespace=copied)
    assert _fingerprint(_REAL_CORRECTION) == before


def test_real_corpus_binds_immutable_settlement_labels(real_binding: Any) -> None:
    """Row-level Yes/No labels come from frozen Gamma raw evidence, not family booleans."""
    before = _fingerprint(_REAL_CORRECTION)
    corpus = load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    assert len(corpus.rows) == 2640
    assert all(row.settlement_label is not None for row in corpus.rows)
    assert all(row.settlement_present is True for row in corpus.rows)
    assert all(row.settlement_label_missing_reason is None for row in corpus.rows)
    labels = {row.settlement_label for row in corpus.rows}
    assert labels == {"Yes", "No"}
    yes_n = sum(1 for row in corpus.rows if row.settlement_label == "Yes")
    no_n = sum(1 for row in corpus.rows if row.settlement_label == "No")
    # 440 tokens x 6 checkpoints; probe: 48 Yes / 392 No at token grain.
    assert yes_n == 48 * 6
    assert no_n == 392 * 6
    assert FORECAST_PROBABILITY_UNAVAILABLE_REASON in corpus.data_limitations
    assert SETTLEMENT_LABEL_UNAVAILABLE_REASON not in corpus.data_limitations
    assert all(
        row.forecast_probability is None
        and row.forecast_probability_missing_reason == FORECAST_PROBABILITY_UNAVAILABLE_REASON
        for row in corpus.rows
    )
    assert _fingerprint(_REAL_CORRECTION) == before


def test_refuse_missing_settlement_label_for_corpus_token() -> None:
    from weather_alpha.phase4.corpus import _require_settlement_label

    with pytest.raises(CorpusIntegrityError, match=r"settlement|missing|label"):
        _require_settlement_label(
            token_id="tok-b",
            event_family_id="event_id:1",
            labels={"tok-a": "Yes"},
            family_has_settlement=True,
        )


def test_refuse_conflicting_settlement_labels() -> None:
    from weather_alpha.phase4.corpus import _merge_token_settlement_label

    labels: dict[str, str] = {}
    _merge_token_settlement_label(labels, token_id="t1", label="Yes")
    with pytest.raises(CorpusIntegrityError, match=r"conflict"):
        _merge_token_settlement_label(labels, token_id="t1", label="No")


def test_refuse_wrong_token_settlement_not_owned_by_family() -> None:
    from weather_alpha.phase4.corpus import _assert_settlement_identity_aligned

    family = {
        "event_family_id": "event_id:1",
        "yes_token_ids": ["111"],
        "member_condition_ids": ["0xabc"],
        "has_settlement": True,
    }
    with pytest.raises(CorpusIntegrityError, match=r"token|identity|owned"):
        _assert_settlement_identity_aligned(
            family=family,
            token_id="999",
            condition_id="0xabc",
        )


def test_refuse_tampered_corrected_overlay_view_index(
    real_binding: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Freeze-recorded CORRECTED_OVERLAY_VIEW_INDEX_SHA256 must match recomputed view."""
    before = _fingerprint(_REAL_CORRECTION)
    from weather_alpha.phase4 import corpus as corpus_mod

    monkeypatch.setattr(
        corpus_mod,
        "_recompute_corrected_overlay_view_index",
        lambda _view: "0" * 64,
    )
    with pytest.raises(CorpusIntegrityError, match=r"CORRECTED_OVERLAY_VIEW_INDEX|view index"):
        load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    assert _fingerprint(_REAL_CORRECTION) == before


def test_refuse_tampered_materialized_view_index(
    real_binding: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _fingerprint(_REAL_CORRECTION)
    from weather_alpha.phase4 import corpus as corpus_mod

    monkeypatch.setattr(
        corpus_mod,
        "_recompute_materialized_view_index",
        lambda **_kwargs: "1" * 64,
    )
    with pytest.raises(CorpusIntegrityError, match=r"MATERIALIZED_VIEW_INDEX|view index"):
        load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    assert _fingerprint(_REAL_CORRECTION) == before


def test_refuse_gamma_raw_hash_mismatch(monkeypatch: pytest.MonkeyPatch, real_binding: Any) -> None:
    before = _fingerprint(_REAL_CORRECTION)
    from weather_alpha.phase4 import corpus as corpus_mod
    from weather_alpha.phase35.full_collection.provenance import RawProbeResult

    def _bad_probe(runtime_path: Any, expected_sha256: str) -> RawProbeResult:
        return RawProbeResult(
            exists=True,
            hash_matches=False,
            observed_sha256="deadbeef",
            fail_closed=True,
        )

    monkeypatch.setattr(corpus_mod, "probe_raw", _bad_probe)
    with pytest.raises(CorpusIntegrityError, match=r"raw|hash|digest|gamma"):
        load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    assert _fingerprint(_REAL_CORRECTION) == before


def test_refuse_parent_namespace_mismatch(
    monkeypatch: pytest.MonkeyPatch, real_binding: Any
) -> None:
    before = _fingerprint(_REAL_CORRECTION)
    from weather_alpha.phase4 import corpus as corpus_mod

    monkeypatch.setattr(
        corpus_mod,
        "_bind_parent_ecmwf_namespace",
        lambda **_kwargs: Path("/tmp/wrong-parent-namespace"),
    )
    with pytest.raises(CorpusIntegrityError, match=r"parent|PARENT_ECMWF|mismatch"):
        load_frozen_research_corpus(correction_namespace=_REAL_CORRECTION)
    assert _fingerprint(_REAL_CORRECTION) == before


def test_refuse_non_one_to_one_cell_map() -> None:
    from weather_alpha.phase4.corpus import _build_one_to_one_cell_identity_map

    clob_map = {
        "clob:range:a": [
            {"event_family_id": "event_id:1", "checkpoint": 24},
        ],
        "clob:range:b": [
            {"event_family_id": "event_id:1", "checkpoint": 24},
        ],
    }
    with pytest.raises(CorpusIntegrityError, match=r"one-to-one|cell map|identity"):
        _build_one_to_one_cell_identity_map(clob_map)
