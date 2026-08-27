# Phase35B Frozen Baseline Checkpoint

## Purpose

This record archives the immutable Phase35B V2 dataset baseline for later Phase 4 provenance validation. It records the established freeze and its evidence bindings; it does not introduce Phase 4 analysis, alpha, PnL, or scientific results.

## Code lineage

- **Last functional code head before archival metadata:** `57aa8be42014f8b781b45bad360dc2f961678f14`
- **Historical correction execution commit:** `22ea27fd3ff116ae32285c346912aba5c81f6a6f`
- **Freeze / audit-publication executor commit:** `2da5a790b405d9a8eff500e336000f6191cebb17`

## Frozen baseline tuple

| Binding | Value |
| --- | --- |
| Real freeze result | `SUCCESS` |
| Freeze artifact | `data/phase35/historical/corrections/phase35-clob-correction-738f3d48dd0f/reports/phase35_v2_dataset_freeze.json` |
| Freeze file SHA-256 | `e04e11acc23e52d90c6ea506ec435d7bdc56ccb13fa9782160a9ac016d16266d` |
| Frozen V2 dataset identity | `839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca` |
| Correction namespace | `data/phase35/historical/corrections/phase35-clob-correction-738f3d48dd0f` |
| Generic readiness at freeze | `PHASE35_DATASET_READY=True` |
| V2 readiness at freeze | `PHASE35B_V2_DATASET_READY=YES` |
| Frozen before execution | `NO` |
| Provider requests during freeze | `0` |

## Authoritative audit publication

- **Publication directory:** `data/phase35/historical/corrections/phase35-clob-correction-738f3d48dd0f/reports/v2_audits/839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca`
- **Publication file SHA-256:** `98a2eec7e496c3aa4b2f144a20ffbcbd775cdc8af198144ed0a757695c040950`

## Correction provenance

| Artifact | SHA-256 |
| --- | --- |
| Manifest | `eee34234de07da0a7a88f0d027a9e6fcf13489ebb520bee06677b1c87f63e553` |
| Receipt | `fc94c36caccfad12ecd48e6e4f751cd5448bf2c25e93fbc5a2842d1f85649e3b` |
| Lineage | `4b7bb8222618411661a3d427ccc595a4d67d99848e3e5883ca0a8540f9b0ee46` |
| Progress | `0e6c18170c389edd77e518588a5f93f3f833ccd542645f11b88ad9ccab734c49` |

The historical report, correction evidence, authoritative audit publication, and freeze artifact remained unchanged during freeze execution.

## Create-only safety

A second production freeze was refused with `freeze_target_exists`; the original freeze artifact remained unchanged.

## Known reader-version coupling defect

`PHASE35B_V2_FROZEN` has a known reader-version coupling defect. The immutable real freeze artifact is valid and was created successfully, but an offline V2 reader may report `PHASE35B_V2_FROZEN=NO` after later reader/code commits because recognition couples the historical freeze-executor commit to the current reader HEAD.

This defect does **not** invalidate the immutable freeze artifact, its SHA-256, the frozen V2 dataset identity, the authoritative audit publication, correction provenance, create-only behavior, second-freeze refusal, or protected-artifact immutability.

## Phase 4 consumer rule

Phase 4 must not use `PHASE35B_V2_FROZEN` alone as frozen-dataset authority. It must directly validate this immutable tuple:

```text
FREEZE_FILE_SHA256=e04e11acc23e52d90c6ea506ec435d7bdc56ccb13fa9782160a9ac016d16266d
V2_CANONICAL_SHA256=839ab6dc94d797a8e865429757c30479dcf74bf2971dcbd8183266e9874533ca
AUTHORITATIVE_PUBLICATION_FILE_SHA256=98a2eec7e496c3aa4b2f144a20ffbcbd775cdc8af198144ed0a757695c040950
```

No Phase 4 scientific result existed at this checkpoint.
