"""Postmortem-only Phase4 corpus adapter: scoped load without settlement-label binding."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from weather_alpha.phase4.corpus import (
    SETTLEMENT_LABEL_UNAVAILABLE_REASON,
    Phase4ResearchCorpus,
    load_frozen_research_corpus,
)


def load_frozen_research_corpus_without_settlement_binding(
    *,
    correction_namespace: Path | None = None,
    allowed_event_dates: frozenset[str],
) -> Phase4ResearchCorpus:
    """Load scoped Phase4 rows for postmortem TEST feature materialization only.

    Reads through the public frozen corpus loader, then clears settlement fields so
    outcome-free projection can precede held-out Phase45 label binding.
    """

    bound = load_frozen_research_corpus(
        correction_namespace=correction_namespace,
        allowed_event_dates=allowed_event_dates,
    )
    cleared_rows = tuple(
        replace(
            row,
            settlement_label=None,
            settlement_present=False,
            settlement_label_missing_reason=SETTLEMENT_LABEL_UNAVAILABLE_REASON,
        )
        for row in bound.rows
    )
    return Phase4ResearchCorpus(
        binding=bound.binding,
        rows=cleared_rows,
        data_limitations=bound.data_limitations,
    )


__all__ = ["load_frozen_research_corpus_without_settlement_binding"]
