# Phase45 Stage0 Evidence Capability

- capability_class=C
- capability_label=BUCKET_OUTCOME_CALIBRATION_ONLY
- accepted_event_family_count=440
- expected_cell_count=2640
- ecmwf_ifs_hourly_point_temperature_success_count=1329
- ensemble_members_present=False
- daily_fields_present=False
- exact_continuous_wunderground_station_realization_present=False
- settlement_label_source=GAMMA_SETTLEMENT_RAW_HASH_BOUND
- settlement_tokens_bound=4727
- gamma_raw_identities_bound=538
- held_out_settlement_labels_not_accessed=False
- settlement_binding_stages=train,validation,test
- settlement_binding_allowed_event_date_count=90
- ecmwf_raw_identities_bound=1329
- ecmwf_pit_source_bound=True
- ecmwf_pit_cells_verified=2640
- parent_ecmwf_namespace=data/phase35/historical/collections/phase35-hist-2026-03-01-2026-05-29-56d17239452a

## Market target

Source-bound Gamma settlement target: This market will resolve to the temperature range that contains the highest temperature recorded at the Amsterdam Airport Schiphol Station in degrees Celsius on 1 Jul '26.  The resolution source for this market will be information from Wunderground, specifically the highest temperature recorded for all times on this day for the Amsterdam Airport Schiphol ... (stations=EDDM,EGLC,EHAM,KLGA,LFPG,LIMC; units/geometries observed=197)

## Bound stations / geometries

- stations=EDDM,EGLC,EHAM,KLGA,LFPG,LIMC
- native_unit_bucket_geometries_observed=197

## Target alignment

- input_id=PIT_ECMWF_GRID_LOCAL_DAY_HOURLY_MAX
- outcome_id=WUNDERGROUND_STATION_LOCAL_DAY_HIGHEST_TEMP_BUCKET
- bridge_kind=EXPLICIT_MODEL_BRIDGE
- equivalence_asserted=False

PIT ECMWF IFS gridpoint local-day hourly temperature maximum is not equivalent to Wunderground named-airport-station local-day highest temperature; any mapping requires an explicit trained model bridge.

## Evidence limits

- ACCEPTED_EVENT_FAMILY_COUNT=440
- EXPECTED_CELL_COUNT=2640
- ECMWF_IFS_HOURLY_POINT_TEMPERATURE_SUCCESS_COUNT=1329
- NO_ENSEMBLE_MEMBERS
- NO_DAILY_FIELDS_IN_ECMWF_PAYLOADS
- NO_EXACT_CONTINUOUS_WUNDERGROUND_STATION_REALIZATION
- SETTLEMENT_LABELS_FROM_GAMMA_SETTLEMENT_RAW_HASH_BOUND
- FORECAST_GRID_DAILY_MAX_NOT_EQUIVALENT_TO_STATION_DAILY_MAX
- NATIVE_ECMWF_BUCKET_PROBABILITY_UNAVAILABLE
- ECMWF_PIT_SOURCE_BOUND=True
- ECMWF_RAW_IDENTITIES_BOUND=1329
- ECMWF_PIT_CELLS_VERIFIED=2640
- HELD_OUT_SETTLEMENT_LABELS_NOT_ACCESSED=true
- SETTLEMENT_BINDING_STAGES=train,validation
- SETTLEMENT_BINDING_ALLOWED_EVENT_DATE_COUNT=90
- SETTLEMENT_TOKENS_BOUND_TRAIN_VALIDATION=4727
- GAMMA_RAW_IDENTITIES_BOUND_TRAIN_VALIDATION=538

## Unavailable capabilities

- NATIVE_ECMWF_ENSEMBLE_BUCKET_PROBABILITY
- NATIVE_ECMWF_DAILY_FIELD_PROBABILITY
- EXACT_CONTINUOUS_WUNDERGROUND_STATION_REALIZATION_CALIBRATION
- INVENTED_SIGMA_GAUSSIAN_AROUND_GRID_MAX
