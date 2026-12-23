# Empirical Track Walkthrough 1: SMARTED (Zenodo `6900984`) — Catching Shortcuts and Hallucinations

This directory records a sanitized summary of an end-to-end **PulseForge v1.2** empirical run on the public **SMARTED (SMARTwatch Emotion Dataset)** release (Zenodo `6900984`, DOI `10.5281/zenodo.6900984`, CC-BY-4.0), collected with Microsoft Band 2 across three cohorts (`AG`, `YG`, `PwPD`).

## Why this benchmark matters

Every participant completed the fixed sequence `Rest_1 -> Video_Positivi -> Rest_2 -> Video_Negativi`. Naive cross-subject pipelines on this task easily produce misleadingly high scores driven by protocol length, sensor quantization, drift, or motion rather than emotion.

## Dataset and split protocol

- **Participants**: 27 raw (`AG=8`, `YG=8`, `PwPD=11`); **24 eligible** (`AG=8`, `PwPD=9`, `YG=7`; excluded `PwPD_p10`, `PwPD_p7`, `YG_yg6` for missing/too-short recordings).
- **Windows**: `501` non-overlapping 60 s windows (`281` positive-trial, `220` negative-trial).
- **Validation**: 5-fold cohort-stratified `GroupKFold` by `subject_id` (seed `42`), locked read-only with `seal_split.py --fold-col fold --group-col subject_id`.

## Artifacts included

- `CRYSTAL_stage0.md`: purified problem note and Beat-1 baselines before clean-room exploration
- `smarted_windows.csv` & `cv_folds.csv`: anonymized derived 60 s feature table (`501` rows) and 5-fold cohort-stratified `GroupKFold` split
- `oof_preds_primary.csv`: archived out-of-fold predictions for the primary clean model (`gsr_log_plus_hrv_delta`)
- `reproduce.py`: zero-dependency (Python 3.10+ stdlib only) script that refits the 5-fold L2 logistic regression models from scratch, verifies max OOF error `< 1e-4` against `oof_preds_primary.csv`, runs trial-block label-swap refits, and invokes `seal_split.py`, `eval_controls.py`, and `audit_verdict.py`
- `build_dataset.py`: zero-dependency builder to reconstruct `smarted_windows.csv` and `cv_folds.csv` from the raw Zenodo `6900984` release (`SMARTED/Dataset/Smartwatch`)
- `audit_verdict_r1.json`: Round-1 independent audit verdict (`YELLOW / L2`, 0 `P0`, 3 `P1`, 8 total issues)
- `audit_verdict_r2.json`: Round-2 re-audit verdict (`GREEN / L2`, all 8 issues `RESOLVED`, 23 fault-injection checks rejected)

## Reproduce locally

```bash
# Offline zero-dependency reproduction (seconds)
python -B -X utf8 examples/empirical-smarted/reproduce.py --n-refits 200

# Full 1,999 trial-block label-swap refits (stdlib random.Random(42) -> p = 0.730000, 1460/2000;
# archived v1.2 NumPy RNG run reported p = 0.7130; same decision at alpha = 0.05)
python -B -X utf8 examples/empirical-smarted/reproduce.py --n-refits 1999 --seed 42

# Optional: also check contiguous valid RR sensitivity (169 affected windows, 386 cross-gap diffs, AUROC 0.525170)
python -B -X utf8 examples/empirical-smarted/reproduce.py --n-refits 200 --raw-dir /path/to/SMARTED/Dataset/Smartwatch

# Optional: rebuild derived CSVs from raw Zenodo 6900984 files (CC-BY-4.0)
python -B -X utf8 examples/empirical-smarted/build_dataset.py --raw-dir /path/to/SMARTED/Dataset/Smartwatch --out-dir /tmp/smarted_rebuilt
```

*Data attribution*: Derived tables come from SMARTED (Zenodo `6900984`, DOI `10.5281/zenodo.6900984`, CC-BY-4.0). Raw sensor files are not bundled in this repository.

## Shortcuts exposed vs cleaned results

| Setting / Check | OOF AUROC | Key observation |
| --- | ---: | --- |
| `q_delta` ST denominator lookup (spark finding) | `0.9473` | Quantization denominator of `rest_st_n` leaked via `0.01 °C` mean rounding (`Rest_1` median `10.5` pts vs `Rest_2` `6.5` pts; raw `q` `0.7667`) |
| `HR` length proxy (R1 auditor finding) | `0.7772` | Post-hoc denominator proxy recoverable from `hr_mean_delta` + `hr_std` |
| Resting-phase motion only (`Rest_1` vs `Rest_2`) | `0.6823` | Even non-video rest segments separate by movement (`p = 0.0350` refit) |
| `st_delta` single-feature baseline | `0.6567` | Window-level permutation looked significant (`p = 0.0002`), but trial-block refit gave `p = 0.1020` |
| `st_delta` anchored to common `Rest_1` | `0.4961` | Collapses to chance once `Rest_2 - Rest_1` drift is removed (`p = 0.9366`) |
| `st_delta_equal_rest_last3` (LR OOF) | `0.3137` | Model-free raw delta was `0.5463` (exact `2^24` swap `p = 0.5478`); `0.3137` came from cross-fold sign mismatch |
| Motion-only delta (`acc` + `gyro`) | `0.6466` | Trial-block refit `p = 0.0540` |
| **Primary clean model (`gsr_log_plus_hrv_delta`)** | **`0.5258`** | `Macro-F1 = 0.5357`; 1,999 trial-block refit swaps **`p = 0.7130`**; gap-safe RR fix `0.5252` |
| Strict playback-aligned SAM valence (`217` windows) | `0.5502` | `202` clips equal-weighted `0.5280`; `Ratings/.../video.txt` covered only `52.35%` (`15,737.392 / 30,060 s`) of raw trial windows |

## Dialectic closure (`R1 -> oracle_v2 -> R2`)

- **R1 (`YELLOW / L2`)**: caught non-video playback intervals (`47/501` windows had zero overlap), recoverable HR length proxy, non-propagated negative-control failure in `eval_oracle.py`, and cross-fold sign mismatch behind `0.3137`.
- **Oracle evolution**: preserved `oracle_v1` read-only and used `evolve_oracle.py` to build `oracle_v2` enforcing non-zero exits on all-`1` shuffle and constant-collapse counterexamples.
- **R2 (`GREEN / L2`)**: verified all 3 manifests, all 8 resolved findings, and 23 fault-injection checks; honestly capped evidence at **L2** because the fixed trial order cannot separate valence from elapsed session time.
- **Archive note**: `audit_verdict_r1.json` and `audit_verdict_r2.json` pass schema validation (`audit_verdict.py validate`), whereas this compact public archive omits the full raw-run evidence bundle and sealed live oracle directory required by `audit_verdict.py close --strict`.
