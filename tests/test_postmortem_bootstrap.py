"""Event-family clustered bootstrap for postmortem diagnostics."""

from __future__ import annotations

from weather_alpha.postmortem.bootstrap import (
    POSTMORTEM_BOOTSTRAP_REPLICATIONS,
    POSTMORTEM_BOOTSTRAP_SEED,
    cluster_bootstrap_percentile_ci,
    cluster_bootstrap_probability,
)


def test_cluster_bootstrap_percentile_ci_deterministic() -> None:
    groups = {
        "f1": [0.1, 0.2],
        "f2": [0.3],
        "f3": [-0.1, 0.0],
    }
    first = cluster_bootstrap_percentile_ci(
        groups,
        metric_fn=lambda rows: sum(rows) / len(rows),
        replications=POSTMORTEM_BOOTSTRAP_REPLICATIONS,
        seed=POSTMORTEM_BOOTSTRAP_SEED,
        ci_percentile=95,
    )
    second = cluster_bootstrap_percentile_ci(
        groups,
        metric_fn=lambda rows: sum(rows) / len(rows),
        replications=POSTMORTEM_BOOTSTRAP_REPLICATIONS,
        seed=POSTMORTEM_BOOTSTRAP_SEED,
        ci_percentile=95,
    )
    assert first == second
    assert first["status"] == "OK"
    assert first["mean"] is not None
    assert first["ci_low"] <= first["mean"] <= first["ci_high"]


def test_cluster_bootstrap_probability_gt_threshold() -> None:
    groups = {"a": [0.01], "b": [0.02], "c": [0.03]}
    out = cluster_bootstrap_probability(
        groups,
        metric_fn=lambda rows: sum(rows) / len(rows),
        threshold=0.015,
        replications=200,
        seed=POSTMORTEM_BOOTSTRAP_SEED,
    )
    assert out["status"] == "OK"
    assert 0.0 <= out["probability"] <= 1.0
