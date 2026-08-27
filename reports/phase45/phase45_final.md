# Phase45 Final Held-Out Analysis

- held_out_test_evaluated=True
- held_out_expected_cell_count=570
- held_out_event_date_count=18
- held_out_row_count=570
- comparable_labelled_priced_count=436
- selected_candidate=city
- selected_candidate_source=FROZEN_FROM_TRAIN_VALIDATION
- model_refit_on_heldout=False

## Forecast vs market (held-out comparable)

- forecast_brier=0.15370471399125663
- forecast_log_loss=1.0320364036629468
- forecast_ece=0.09553555586062076
- market_brier=0.1094225097477064
- market_log_loss=0.360245801455457
- market_ece=0.07056766055045874
- delta_brier_market_minus_market_forecast=-0.0013086379767160428
- delta_log_loss_market_minus_market_forecast=-0.003581489624383094

## Final conclusion

- decision=D_NO_RELIABLE_INCREMENTAL_SIGNAL
- basis=Valid model-derived forecast probabilities exist, but no reliable incremental forecast-market signal survives held-out evaluation.
- capability_c_caveat=Capability C: probabilities are MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY from a grid-to-station bridge (PIT ECMWF grid local-day hourly max → Wunderground station bucket settlement). Research-only; no execution.
- research_only=True
- no_execution=True

## Limits

- MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY / grid-to-station bridge
- HISTORICAL_CLOB_DESCRIPTIVE_ONLY
- no fills, PnL, or execution semantics
