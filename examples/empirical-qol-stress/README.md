# Empirical Track Walkthrough 2: QoL_Stress v1.1 (Zenodo `24345701`) — Deduplication and L3 Signal Recovery

This directory records a sanitized summary of an end-to-end **PulseForge v1.2** empirical run on the public **QoL_Stress v1.1** dataset (Zenodo `24345701`, DOI `10.5281/zenodo.24345701`, CC-BY-4.0), containing single-lead ECG waveforms, wearable EDA scans, and `STAI-S` / `PSS-14` questionnaires from 66 adult participants across `relax` and `stress` phases.

## Upstream data issues caught before final modeling

During Beat-2 parallel clean-room exploration (`dialectic_spark.py`), `proposer` and `confounder-hunter` exposed three real defects before locking the final benchmark:

1. **Duplicate EDA scans in the public v1.1 archive**: out of `120` paired records (`60` complete-pair subjects), **`14` identical EDA content-hash groups** (`12` pairs and `2` triples = **`18` equal-record pairs**) span **`15` subjects / `7` connected components** (zero-ML duplicate lookup scores **`AUROC = 0.6932`**). Keeping 1 canonical participant per component drops **`8`** subjects (`52` remain, `104` unique hashes); dropping all `15` involved leaves `45`.
2. **Timestamp spacing and backward jumps**: `time_sec` repeats at `0 s` and steps by `5–6 s` (causing a naive `0.5–2.5 s` filter to yield zero diff pairs), and `5` scans contain ~`3,595 s` backward jumps.
3. **ECG polarity/HR mismatch**: roughly half of raw single-lead scans showed R-peak HR differing from device HR by `> 10 bpm`.

We preserved `v1` untouched and built a clean deduplicated **`v2` oracle** keeping strictly **one canonical participant per connected duplicate component**: **`52` unique subjects (`104` unique SHA-256 EDA hashes)**, 5-fold `GroupKFold` sealed with `seal_split.py --fold-col fold --group-col subject_id --id-col record_id --label-col label`.

## Artifacts included

- `CRYSTAL_stage0.md`: purified problem note and Beat-1 baselines before deduplication
- `qol_dedup_features.csv` & `cv_folds.csv`: anonymized deduplicated feature table (`104` unique EDA hashes across `52` subjects) and 5-fold `GroupKFold` split
- `oof_preds_primary.csv`: archived out-of-fold predictions for the primary single-record model (`eda_disp3_log1p`)
- `reproduce.py`: zero-dependency (Python 3.10+ stdlib only) script that verifies hash uniqueness, refits all 5-fold L2 logistic regression models from scratch (including the 45-subject sensitivity check, multimodal `ECG + EDA`, `QC + EDA`, and offline paired centering), matches `oof_preds_primary.csv` within `< 1e-4`, runs subject-level label-swap refits, and invokes `seal_split.py`, `eval_controls.py`, and `audit_verdict.py`
- `build_qol_v2_dataset.py`: builder to reconstruct `qol_dedup_features.csv` and `cv_folds.csv` from the raw Zenodo `24345701` release (`QoL_Stress/data`; requires `numpy`, `pandas`, and `scipy` for 250 Hz ECG filtering and R-peak detection)
- `audit_verdict_r1.json`: independent Round-1 audit verdict (`YELLOW / L3`, `0 P0`, `2 P1` protocol/provenance caveats)

## Reproduce locally

```bash
# Offline zero-dependency reproduction (seconds)
python -B -X utf8 examples/empirical-qol-stress/reproduce.py --n-refits 200

# Full 2,000 subject-level label-swap refits (stdlib random.Random(42) -> p = 0.015992, 32/2001;
# archived v1.2 NumPy RNG run reported p = 0.02499; same decision at alpha = 0.05)
python -B -X utf8 examples/empirical-qol-stress/reproduce.py --n-refits 2000 --seed 42

# Optional: also run 4-candidate nested selection replay (pooled & within-fold pair-weighted;
# note: the 2,000 refit swaps above test the primary model only, not all 4 candidates jointly)
python -B -X utf8 examples/empirical-qol-stress/reproduce.py --n-refits 2000 --seed 42 --replay-selection

# Optional: rebuild derived CSVs from raw Zenodo 24345701 files (CC-BY-4.0)
python -B -X utf8 examples/empirical-qol-stress/build_qol_v2_dataset.py --raw-dir /path/to/QoL_Stress/data --out-dir /tmp/qol_rebuilt
```

*Data attribution*: Derived tables come from QoL_Stress v1.1 (Zenodo `24345701`, DOI `10.5281/zenodo.24345701`, CC-BY-4.0). Raw ECG/EDA waveforms are not bundled in this repository.

## Verified results on deduplicated cohort (`52` subjects, `104` records)

| Setting / Model | OOF AUROC | Macro-F1 | PairWin | Verification |
| --- | ---: | ---: | ---: | --- |
| `eda_scl_mean` (level only, matches README null) | `0.5152` | `0.5460` | `0.4808` | No detectable mean-level shift |
| 5-feature confounder model (`dur/valid/n_samp/age/wire`) | `0.6128` | `0.6191` | `0.6154` | OOF prob `r = 0.0313` vs primary model (nearly orthogonal) |
| 2 QC features (`valid_frac` + `duration`) | `0.5987` | — | — | Independent auditor split |
| **Primary single-recording `eda_disp3_log1p`** | **`0.6568`** | **`0.6627`** | **`0.7885` (41/52)** | 95% CI `[0.5640, 0.7404]`; 2,000 refit swaps **`p = 0.02499`** |
| Strict 45-subject sensitivity (drop all 15 involved in dup groups) | **`0.6519`** | — | — | `60 - 15 = 45`; signal holds with all duplicate components removed |
| **EDA rate + ECG combined (single-recording)** | **`0.6775`** | `0.6141` | **`0.7885`** | Jointly adds `eda_rate_abs_mean` + 3 ECG features; Macro-F1 drops vs `0.6627`; cross-watch leave-out: `0.5992 / 0.7067`; ECG standalone gain varies across splits |
| **EDA dispersion + 2 QC features (auditor check)** | **`0.7064`** | — | — | Refit delta 95% CI `[0.0106, 0.2384]`; partial **`r = 0.487`**, joint **`p = 0.000210`**, **`OR = 3.64`** |
| Offline within-subject centered `eda_disp3_log1p`* | **`0.8240`** | **`0.8077`** | **`0.8077` (42/52)** | *Embeds 1:1 balanced-pair prior; not deployable single-record |

## Honest limitations (`YELLOW / L3`)

- All participants completed the fixed order `relax -> stress` without counterbalancing, so offline analysis establishes **phase discrimination**, not causal psychological-stress specificity independent of elapsed time.
- `STAI-S` dose-response across the `48` complete questionnaire pairs was positive in sign but statistically non-significant (`p = 0.4767` for `Δlog1p(IQR)`, `p = 0.2306` for `Δdetrend_std`).
- `96/104` scans showed larger variability in the first half than the second half, indicating within-scan temporal position effects.
- Cross-watch transfer (`0.5992` vs `0.7067`) shows moderate device heterogeneity across the two watches.
