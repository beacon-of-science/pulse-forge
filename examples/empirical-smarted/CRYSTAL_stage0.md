# Cross-Subject Physiological Emotion Recognition on SMARTED (Zenodo 6900984)

## 1. Research Question and Falsifiable Hypothesis

On a real, open-access, multi-cohort smartwatch emotion dataset (**SMARTED**, Microsoft Band 2, Zenodo `6900984`, DOI `10.5281/zenodo.6900984`, CC-BY-4.0), can physiological features reliably distinguish positive-emotion video watching (`Video_Positivi`, `label=1`) from negative-emotion video watching (`Video_Negativi`, `label=0`) across **unseen subjects**, or is apparent separability dominated by **fixed protocol ordering, wrist skin-temperature warm-up drift, GSR sensor drift/outliers, or motion artifacts**?

Fixed experimental sequence for every participant:
`Rest_1 (>= 3 min) -> Video_Positivi (6 positive clips) -> Rest_2 (>= 3 min) -> Video_Negativi (6 negative clips)`.

## 2. Frozen Dataset and Anti-Leakage Protocol

- **Cohorts**: 27 total participants (`AG`=8 adults, `YG`=8 young adults, `PwPD`=11 people with Parkinson's disease).
- **Inclusion criteria**: Complete non-empty files for all 6 sensors (`gsr`, `hr`, `rr`, `st`, `acc`, `gyro`) across all 4 trials and at least 1 valid 60 s non-overlapping window in both emotion trials.
- **Included**: `24` subjects (`AG`=8, `PwPD`=9, `YG`=7), yielding **`501` non-overlapping 60 s windows** (`281` positive, `220` negative).
- **Excluded (3 subjects)**: `PwPD_p10` (missing `Rest_2`), `PwPD_p7` (missing `Video_Negativi`), `YG_yg6` (only 23 s of `Video_Positivi`).
- **Features per 60 s window** (16 raw features across 4 modalities):
  - GSR: `gsr_mean`, `gsr_std`, `gsr_slope`, `gsr_diff_mean`
  - HR / HRV: `hr_mean`, `hr_std`, `rr_mean`, `rr_sdnn`, `rr_rmssd`
  - Skin Temperature (ST): `st_mean`, `st_std`, `st_slope`
  - Motion (potential confounder): `acc_mag_mean`, `acc_mag_std`, `gyro_mag_mean`, `gyro_mag_std`
- **Strictly causal preceding-rest baseline columns** (from `Rest_1` for `Video_Positivi` and `Rest_2` for `Video_Negativi`): `prev_rest_gsr_mean`, `prev_rest_gsr_std`, `prev_rest_hr_mean`, `prev_rest_rr_mean`, `prev_rest_st_mean`, `prev_rest_acc_mag_mean`, `prev_rest_gyro_mag_mean`.
- **Cross-validation split**: 5-fold cohort-stratified **GroupKFold** by `subject_id` (seed `42`, fold sizes: 5/5/5/5/4 subjects; 117/107/99/97/81 windows), verified zero subject overlap and sealed read-only with `seal_split.py --fold-col fold --group-col subject_id`.
- **Primary metrics**: Out-of-fold (OOF) `AUROC`, `Macro-F1`, `Subject-wise Macro-F1 (mean ± std)`, per-cohort (`AG`/`YG`/`PwPD`) metrics.
- **Mandatory controls**: group-level two-sided permutation test (`n_perms=200`), `>= 5` full-pipeline Label-Shuffle retrains (`eval_controls.py null-check`), prediction collapse check (`eval_controls.py collapse-check`), and single-window inference check.

## 3. Clean Beat-1 Baselines (LogisticRegression, C=1.0, balanced, fold-train StandardScaler)

| Setting | OOF AUROC | Macro-F1 | Subject Macro-F1 |
| --- | ---: | ---: | ---: |
| Leaky random 5-fold (all 16 raw, subject overlap) | `0.5473` | `0.5394` | — |
| Honest GroupKFold: all 16 raw | `0.4399` | `0.4450` | `0.4122 ± 0.1303` |
| Honest GroupKFold: GSR only raw | `0.4359` | `0.4126` | `0.3938 ± 0.1330` |
| Honest GroupKFold: HR/HRV only raw | `0.4772` | `0.4990` | `0.4569 ± 0.1474` |
| Honest GroupKFold: ST (temp) only raw | `0.4299` | `0.4467` | `0.3859 ± 0.1366` |
| Honest GroupKFold: Motion only raw | `0.4815` | `0.4940` | `0.4693 ± 0.1877` |
| Honest GroupKFold: all 16 minus `prev_rest` | `0.5879` | `0.5908` | `0.5357 ± 0.2401` |
| Honest GroupKFold: ST minus `prev_rest` | `0.6360` | `0.6259` | `0.5739 ± 0.2667` |
| Honest GroupKFold: GSR+HRV minus `prev_rest` | `0.5392` | `0.5343` | `0.4780 ± 0.1954` |

### Preliminary Baseline-Drift Observations (`Rest_2 - Rest_1` across 24 subjects)

- **ST**: mean `+0.0933 °C`, std `1.4012` (`Rest_2 > Rest_1` in `14/24` subjects).
- **GSR**: mean `+18,572.36`, std `66,514.08` (`Rest_2 > Rest_1` in `7/24` subjects — **extreme heavy-tailed outliers / possible wrist contact resistance jumps!**).
- **HR**: mean `-0.02 bpm`, std `6.56` (`11/24`).
- **RR**: mean `-0.0198 s`, std `0.0962` (`12/24`).
- **ACC**: mean `+0.0019 g`, std `0.0127` (`12/24`).

## 4. Open Scientific Bottlenecks for Clean-Room Exploration

1. **Why does `ST minus prev_rest` jump from `0.4299` to `0.6360` AUROC?** Is it genuine autonomic affective response, OR simply monotonic wrist skin-temperature warm-up / session-length drift (notice `Video_Positivi` median duration is ~718 s vs `Video_Negativi` ~557 s, and `Rest_1` vs `Rest_2` differ in length and elapsed time since wearing the smartwatch)?
2. **GSR scale explosion (`std = 66,514`)**: Raw GSR in Microsoft Band 2 is skin resistance (kOhm) with massive nonlinear skew/saturation. Could linear models on raw GSR be completely blinded by outliers (and would `log1p`/robust scaling/rank transforms recover real affective signal without cheating)?
3. **Trial duration / `window_idx` / `trial_rel_sec` confounding**: Because `Video_Positivi` has 281 windows and `Video_Negativi` has 220 windows, a model might exploit temporal drift or elapsed time.
4. **Cohort heterogeneity (`AG`, `YG`, `PwPD`)**: Does any signal hold across all three cohorts (especially Parkinson's patients with autonomic dysregulation and tremor)?
