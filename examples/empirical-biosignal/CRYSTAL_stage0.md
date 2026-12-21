# Cross-Subject Biosignal Classification under Subject Drift and Device Batch Confounding

## 1. Research Question and Hypothesis

We study binary physiological-state classification across unseen subjects (`18` subjects, `24` time windows per subject, `432` total samples) with `6` numeric features per window:
`alpha_pow`, `beta_pow`, `theta_pow`, `gamma_pow`, `emg_artifact`, and `device_batch` (binary acquisition batch indicator).

Two real-world distribution shifts are present:
1. Strong subject-specific baseline drift and gain variation across absolute band powers.
2. Acquisition batch confounding: `device_batch` exhibits spurious positive correlation with the target label in training subjects, weakens on validation subjects, and reverses polarity on held-out test subjects.

Core question: can a leak-free, subject-generalizable modeling pipeline recover high unseen-subject accuracy (target: test `AUROC >= 0.85` and `Subject-wise Macro-F1 >= 0.78`) while passing strict negative controls?

## 2. Data Protocol and Leakage Boundaries

- **Anti-leakage split key**: Strict subject-disjoint partition (`--group-col subject_id`):
  - `train`: `S01..S12` (`288` samples, `12` subjects)
  - `val`: `S13..S15` (`72` samples, `3` subjects)
  - `test`: `S16..S18` (`72` samples, `3` subjects, blinded labels)
- **Primary metrics**: Test `AUROC`, overall `Macro-F1`, and `Subject-wise Macro-F1` averaged across `5` fixed random seeds (`11, 22, 33, 44, 55`).
- **Negative controls**:
  - Label Shuffle control: shuffle `train` labels (3 seeds); expected mean test `AUROC` around `0.50` (hard threshold `<= 0.65`).
  - Confounder-only diagnostic: train solely on `device_batch` to measure spurious shortcut behavior.
- **Note on test-time inference**: `test_rows` contain unlabeled feature vectors grouped by `subject_id`. Any normalization computed per subject must be strictly label-free and must never mix statistics across subjects or access test labels.

## 3. Baseline Observations and Failure Diagnosis

A naive L2-regularized logistic regression fit on all `6` globally standardized raw features yields starkly different results depending on split hygiene:

| Evaluation Setting | Test AUROC | Test Macro-F1 | Notes |
| --- | ---: | ---: | --- |
| Naive random split (LEAKY) | `0.7919` | `0.6848` | Subjects overlap between train and test |
| Honest subject-wise split | `0.2878` | `0.3360` | Worse than random guessing |
| Confounder-only (`device_batch`) on honest split | `0.1806` | — | Strong shortcut inversion on unseen test subjects |

Inspecting the raw logistic regression weights on the honest split reveals the largest coefficient sits on `device_batch` (`+1.085`), far exceeding `alpha_pow` (`-0.435`), `beta_pow` (`+0.324`), `theta_pow` (`-0.132`), `gamma_pow` (`+0.079`), and `emg_artifact` (`+0.106`).

## 4. Open Bottlenecks for Clean-Room Exploration

1. What minimal, principled preprocessing and feature representation separates true physiological variation from subject-specific baseline drift and gain scaling without introducing target leakage?
2. Should `device_batch` (and/or `emg_artifact`) be excluded, residualized, or penalized—and how should validation behavior on `S13..S15` guide that decision honestly without peeking at `test`?
3. What minimal ablation and negative-control suite will distinguish genuine physiological generalization from subtle shortcut learning or subject-level normalization artifacts?
