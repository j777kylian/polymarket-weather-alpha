"""Postmortem H1 forecast target quality."""

from __future__ import annotations

from weather_alpha.postmortem.h1_forecast_target import evaluate_h1_forecast_target_quality


def test_h1_not_established_without_continuous_realization() -> None:
    payload = evaluate_h1_forecast_target_quality(
        capability_payload={"exact_continuous_wunderground_station_realization_present": False},
    )
    assert payload["status"] == "NOT_ESTABLISHED"
    assert payload["continuous_station_realization_unavailable_locally"] is True
    assert payload["metrics_invented"] is False
    assert payload["h1_decision_input"] is False
