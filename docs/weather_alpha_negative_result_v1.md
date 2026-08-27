# Weather Alpha negative-result research checkpoint v1

## Status and scope

**Research status:** archived negative result

**Final conclusion:** `D_NO_RELIABLE_INCREMENTAL_SIGNAL`

This checkpoint records a completed historical research result. It is not a trading result, an execution study, or a statement about profitability.

## Frozen baseline and lineage

| Item | Value |
| --- | --- |
| Phase35B frozen tag | `weather-phase35b-frozen-v1` |
| Freeze artifact SHA-256 | `e04e11acc23e52d90c6ea506ec435d7bdc56ccb13fa9782160a9ac016d16266d` |
| V2 canonical SHA-256 | `839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca` |
| Authoritative publication SHA-256 | `98a2eec7e496c3aa4b2f144a20ffbcbd775cdc8af198144ed0a757695c040950` |
| Phase 4 completed HEAD | `0870117cdb63443279a0ac81f515ebef31dd9b4a` |
| Phase45 completed HEAD before this archival metadata | `e1819af5f3560ae397311f7a1907fe3dee8980f6` |

Relevant Phase45 commits were:

```text
128d093 feat: add probabilized weather analysis
e1819af docs: finalize probabilized weather findings
```

The protected Phase35B evidence is immutable and was verified unchanged for this checkpoint.

## Scientific question and tested evidence path

The tested question was:

> Does point-in-time-valid ECMWF weather information provide incremental predictive information beyond contemporaneous Polymarket weather prices?

The tested path was:

```text
PIT-valid ECMWF grid hourly forecasts
→ local-day forecast maximum
→ trained grid-to-station / settlement bridge
→ bucket outcome probabilities
→ forecast-only evaluation
→ market-only comparison
→ forecast-market disagreement
→ incremental-information tests
→ timing analysis
→ robustness
→ held-out evaluation
```

The frozen evidence capability was:

```text
CAPABILITY=C_BUCKET_OUTCOME_CALIBRATION_ONLY
PROBABILITY_TYPE=MODEL_DERIVED_FORECAST_BUCKET_PROBABILITY
SELECTED_POLICY=city
FIT=TRAIN_ONLY
SELECTION=VALIDATION_ONLY
HELD_OUT_TEST=NO_REFIT_NO_RESELECTION
```

The forecast probability was **not** a native ECMWF ensemble probability. Market price was **not** an input to probability construction. No arbitrary sigma or uncertainty was invented. The ECMWF grid forecast was **not** silently equated with the settlement-station temperature: the probability layer used an explicit trained grid-to-station/settlement bridge. Historical CLOB prices remain `DESCRIPTIVE_ONLY`.

## Held-out results

| Metric | Value |
| --- | ---: |
| TEST_ROWS | 570 |
| FORECAST_PROBABILITY_SCORED | 570 |
| COMPARABLE_LABELLED_PRICED | 436 |
| FORECAST_BRIER | 0.153704714 |
| FORECAST_LOGLOSS | 1.032036404 |
| FORECAST_ECE | 0.0955 |
| MARKET_BRIER | 0.109422510 |
| MARKET_LOGLOSS | 0.3602 |
| MARKET_ECE | 0.0706 |
| INCREMENTAL_DELTA_BRIER | -0.001308638 |
| INCREMENTAL_DELTA_LOGLOSS | -0.003581490 |

```text
FINAL_CONCLUSION=D_NO_RELIABLE_INCREMENTAL_SIGNAL
FINAL_INDEPENDENT_REVIEW=PASS
```

## Interpretation

### Supported

Under the current frozen market universe and the accepted deterministic-ECMWF probabilization method, no reliable held-out incremental predictive information beyond market probability was established.

On comparable held-out observations, descriptive market probabilities outperformed the model-derived forecast probabilities on Brier score, log loss, and calibration error. Adding forecast/disagreement information did not improve held-out proper scoring metrics.

### Not supported

This result does **not** establish any of the following:

- “ECMWF has no weather alpha.”
- “Polymarket weather markets are fully efficient.”
- “No weather forecast can beat Polymarket.”
- “Weather trading cannot be profitable.”

It does not generalize to ECMWF ENS/native ensemble probabilities, other providers, better station-level probabilistic forecasts, other periods, other cities, other weather-market structures, or execution-aware strategies. Those were not tested here.

## Main limitations

1. The frozen evidence had no historical native ECMWF ensemble probability.
2. Forecast probabilities were model-derived from deterministic ECMWF grid forecasts.
3. Grid-to-settlement-station calibration introduces forecast error.
4. Settlement-station observations may differ from the model-grid local-day maximum.
5. The derived probability layer may lose information relative to a true ensemble forecast distribution.
6. Only the existing frozen event universe was tested.
7. Market prices were descriptive observations, not executable fills.
8. No fees, slippage, fill, or PnL analysis was performed because incremental alpha was not established.

## Scientifically open future research directions

These are future-research directions, not accepted conclusions or ranked opportunities:

- Historical PIT native ECMWF ENS members to compute direct ensemble-derived bucket probabilities.
- Better station-level probabilistic calibration using richer station observations and forecast-residual distributions.
- Separately defined extensions using alternative weather providers or models.
- Forecast-error structure by city, lead time, season, forecast run, and weather regime.
- Direct information-incorporation analysis using stronger probabilistic forecast inputs.
- Larger or later frozen market universes under a separately accepted data protocol.

## Canonical detailed outputs

This archival record intentionally does not duplicate the machine-readable evidence. The deterministic Phase45 package is under `reports/phase45/`:

- `evidence_capability.json` and `evidence_capability.md`
- `phase45_method_contract.json`
- `probabilization_qc.json`
- `probabilization_validation.json`
- `forecast_market_analysis.json`
- `timing_analysis.json`
- `robustness.json`
- `hypothesis_inventory.json`
- `phase45_final.json` and `phase45_final.md`
- `tables/`
