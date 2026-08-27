# phase4_final_research_report

## MEASURED DATA
- FREEZE_FILE_SHA256=e04e11acc23e52d90c6ea506ec435d7bdc56ccb13fa9782160a9ac016d16266d
- V2_CANONICAL_SHA256=839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca
- AUTHORITATIVE_PUBLICATION_FILE_SHA256=98a2eec7e496c3aa4b2f144a20ffbcbd775cdc8af198144ed0a757695c040950
- CANONICAL_CORRECTION_NAMESPACE=data/phase35/historical/corrections/phase35-clob-correction-738f3d48dd0f
- CORRECTION_MANIFEST_FILE_SHA256=eee34234de07da0a7a88f0d027a9e6fcf13489ebb520bee06677b1c87f63e553
- CORRECTION_RECEIPT_FILE_SHA256=fc94c36caccfad12ecd48e6e4f751cd5448bf2c25e93fbc5a2842d1f85649e3b
- CORRECTION_LINEAGE_FILE_SHA256=4b7bb8222618411661a3d427ccc595a4d67d99848e3e5883ca0a8540f9b0ee46
- CORRECTION_PROGRESS_FILE_SHA256=0e6c18170c389edd77e518588a5f93f3f833ccd542645f11b88ad9ccab734c49
- PARENT_ECMWF_NAMESPACE=data/phase35/historical/collections/phase35-hist-2026-03-01-2026-05-29-56d17239452a
- qc_row_count=2640
- held_out_test_evaluated=True
- held_out_test_row_count=570
- held_out_scored_labelled_priced_count=436
- held_out_overall_sample_count=436
- stages_evaluated=['exploratory', 'validation', 'test']

## MODEL OUTPUT
- market-only exploratory, validation, and held-out TEST metrics computed
- held-out robustness: city/month, track B vs C, left-censored exclusion, probability bins with predeclared min samples=5
- market-only scores are descriptive only and are NOT forecast-market signal evidence

## ASSUMPTIONS
- historical CLOB prices remain DESCRIPTIVE_ONLY
- chronological split by unique event_date (60/20/20) declared before results
- no threshold selection or p-hacking on held-out
- research-only; no execution, fills, or PnL

## MISSING DATA
- forecast_only={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}
- forecast_market_disagreement={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}
- signed_disagreement={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}
- abs_disagreement={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}
- directionality={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}
- forecast_residuals={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}
- incremental_information={'reason': 'FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY', 'status': 'UNAVAILABLE', 'value': None}

## INFERENCES
- final_conclusion=NO_RELIABLE_SIGNAL
- basis=No frozen probabilistic forecast evidence exists to evaluate the primary incremental forecast-vs-market/disagreement hypothesis (FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY).
- evidence_limitation=true
- not a claim that temperature forecasts have no value
- market_only_not_forecast_market_signal_evidence=true

## HYPOTHESIS INVENTORY
- immutable_in_report_count=4

## LIMITATIONS
- FORECAST_BUCKET_PROBABILITY_UNAVAILABLE_ECMWF_TEMPERATURE_ONLY
- HISTORICAL_CLOB_DESCRIPTIVE_ONLY
- primary incremental forecast-vs-market hypothesis unevaluable on frozen evidence
- no execution, fills, or PnL

## RESEARCH BOUNDARY
- research_only=true
- no_execution=true
