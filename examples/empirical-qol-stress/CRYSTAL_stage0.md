# Cross-Subject Multimodal Physiological Stress Recognition on QoL_Stress (Zenodo 24345701)

## 1. Research Question and Falsifiable Hypothesis

On the real, open-access **QoL_Stress v1.1** dataset (Zenodo `24345701`, DOI `10.5281/zenodo.24345701`, CC-BY-4.0), the authors' README notes that **simple paired tests found no detectable difference in mean ECG heart rate or mean EDA between `relax` and `stress`**.

Our falsifiable hypothesis: **short-term cognitive stress (Geometry Dash + Stroop vs relaxation video) alters *phasic EDA variability / dynamic fluctuation* (`scl_std`, `scl_iqr`, `range_90_10`, and first-difference magnitude) more reliably than absolute mean levels**, producing genuine cross-subject discrimination above chance and above acquisition/demographic confounders.

Note the critical protocol caveat stated in the dataset README: every participant completed the fixed order `relax -> stress` (no counterbalancing). Therefore, findings establish phase/state discrimination under this protocol and cannot by themselves isolate psychological stress from elapsed session order or watch warm-up.

## 2. Frozen Dataset and Anti-Leakage Protocol

- **Participants**: 66 raw participants; **`60` complete paired participants** (`120` recordings: `60 relax`, `60 stress`) pass inclusion (both `ecg.csv` and `eda.csv` present with `>= 10` valid EDA rows and valid adjacent-peak HRV). Excluded `6` participants (`P01, P15, P36, P37, P44, P61`) due to missing EDA scans.
- **Acquisition symmetry**: Median EDA duration is `161.5 s` (`relax`) vs `162.0 s` (`stress`); median rows `163` vs `162`; median `valid_data` fraction `0.9816` in both phases.
- **Feature groups (`sealed_oracle/qol_features.csv`)**, extracted strictly per recording without touching any other recording or label:
  - **ECG HR & HRV (time + freq)**: `ecg_hr_reported`, `hr_from_rr`, `rr_mean`, `rr_sdnn`, `rr_rmssd` (strictly consecutive valid intervals), `rr_pnn50`, `rr_cv`, `lf_power`, `hf_power`, `lf_hf_ratio`.
  - **ECG waveform morphology**: `wf_std`, `wf_iqr`, `wf_rms`, `wf_skew`, `wf_kurt`, `r_amp_mean`, `r_amp_cv`.
  - **EDA core (14 features)**: level (`eda_scl_mean`, `eda_scl_median`), **dynamic variability** (`eda_scl_std`, `eda_scl_iqr`, `eda_scl_range_90_10`, `eda_scl_cv`, `eda_scl_abs_diff_mean`, `eda_scl_pos_diff_mean`, `eda_scl_diff_std`, `eda_scl_pos_burst_frac`, `eda_scl_slope`), and device-provided activation (`eda_activation_mean`, `eda_activation_std`, `eda_activation_nonzero_frac`).
  - **Confounder / metadata controls** (never fed into primary physio models): `eda_duration_sec`, `ecg_n_samples`, `eda_valid_frac`, `eda_n_rows`, `eda_n_valid`, `sex`, `age`, `wire_id`.
  - **Questionnaire reference (not an input feature)**: `stai_score_complete` (`116/120` complete forms).
- **CV split (`sealed_oracle/cv_folds.csv`)**: 5-fold **GroupKFold** by `subject_id` (seed `42`, `12` subjects / `24` records per fold), sealed read-only with `seal_split.py --fold-col fold`.
- **Primary metrics**: OOF `AUROC`, `Macro-F1` (fixed threshold `0.5`), **Paired Subject Win-Rate** (`P(stress) > P(relax)` per subject), per-fold AUROC.
- **Mandatory controls**: `>= 2000` paired subject sign-swap permutations (`eval_oracle.py`), `>= 10` full-pipeline Label-Shuffle retrains with strict mean/std/single-run band checks, prediction collapse check, and single-recording inference invariance.

## 3. Clean Beat-1 Baselines (5-Fold GroupKFold, LogisticRegression C=0.5, fold-train StandardScaler)

| Setting | OOF AUROC | Macro-F1 | Paired Win-Rate |
| --- | ---: | ---: | ---: |
| Confounder: `meta + dur + n_samples + valid_frac` | `0.5465` | `0.5323` | `0.5167` |
| `ECG HR reported` only (raw) | `0.4506` | `0.4706` | `0.3833` |
| `ECG HRV` only (raw) | `0.5164` | `0.5083` | `0.5333` |
| `ECG morph` only (raw) | `0.5167` | `0.5328` | `0.5000` |
| `EDA core` (raw, 14 feats) | `0.6061` | `0.5804` | `0.7167` |
| `EDA dynamic` (6 feats, raw single-rec) | `0.6378` | `0.6205` | `0.7500` |
| **`EDA dynamic` (`log1p`, raw single-rec)** | **`0.6483`** | **`0.6324`** | **`0.7667`** |
| **`ECG HRV + EDA dynamic` (`log1p`, raw single-rec)** | **`0.6511`** | **`0.6077`** | **`0.7500`** |
| `STAI-S` questionnaire reference (raw, `n=116`) | `0.6169` | `0.5946` | — |
| `EDA dynamic` (`log1p`, within-subj centered*) | `0.8233` | `0.8000` | `0.8000` |
| `ECG HRV + EDA dynamic` (`log1p`, within-subj*) | `0.7461` | `0.7333` | `0.7333` |

*\*Note on within-subject centering*: With only 2 balanced records per subject (`1 relax + 1 stress`), offline within-subject centering embeds a **strong balanced-pair prior** (if one record is above the subject mean, the other is forced below it). Single-recording online inference MUST always be reported separately as the primary deployable score.

## 4. Open Scientific Bottlenecks for Clean-Room Exploration

1. **What physically drives `EDA dynamic` (`0.6483` single-rec / `0.8233` paired)?** Is it genuine phasic SCR bursts, outliers/motion spikes during Geometry Dash gameplay, drift (`eda_scl_slope`), or heavy-tail variance? Note that `log1p` was applied using full-dataset skewness in the quick baseline — solver MUST compute skew/transform choices strictly inside each training fold!
2. **Can ECG (e.g., `lf_power`/`hf_power` or morphology) genuinely add orthogonal gain over `EDA dynamic`, or does it dilute signal?**
3. **Device `wire_id`, `valid_data` gaps, and outlier subjects**: Could a handful of noisy EDA scans or watch differences drive the `0.65` / `0.82` jump?
4. **Honest protocol boundary**: How does the EDA dynamic effect compare against `STAI-S` score *change* (`ΔSTAI-S = STAI_stress - STAI_relax`) — do participants who actually felt MORE anxious also show larger `Δ(eda_scl_std)`? (A real dose-response check breaks pure fixed-order drift!)
