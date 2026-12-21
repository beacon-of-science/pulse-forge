# Empirical Track Walkthrough (Synthetic Cross-Subject Biosignal)

This directory contains a sanitized, self-contained summary of an end-to-end **PulseForge v1.1 Empirical Track** run on a synthetic multi-subject biosignal classification benchmark (`18` subjects, `24` windows each, `432` total rows).

## Why this benchmark is a useful sanity check

The synthetic dataset reproduces two common failure modes in experimental ML and biomedical engineering:

1. **Subject-specific drift and gain variation**: absolute band powers shift sharply between individuals, making naive global thresholds unreliable.
2. **Spurious acquisition batch confounding**: `device_batch` correlates positively with the target label in training subjects (`S01..S12`), weakens in validation (`S13..S15`), and inverts polarity in held-out test subjects (`S16..S18`).

## Files included

- `CRYSTAL_stage0.md`: purified problem note written before clean-room exploration
- `model_pipeline.py`: final leak-free standard-library implementation (`A4`: 4 physiological bands + within-subject unlabeled Z-score + deterministic L2 logistic regression)
- `EXPERIMENT_REPORT.md`: solver report covering `train` 12-fold LOSO, `val`, `test`, ablations, and permutation controls

*(Distilled auditor findings are summarized below from the independent `AUDIT_EMP1` session.)*

## Key outcomes

| Setting | Test AUROC | Test Macro-F1 | Test Subject Macro-F1 |
| --- | ---: | ---: | ---: |
| Naive random split (leaky, pre-check) | `0.7919` | `0.6848` | — |
| `device_batch` only (honest split) | `0.1806` | `0.1804` | `0.1762` |
| `A0` all 6 raw features, global Z | `0.3017` | `0.3143` | `0.3053` |
| `A2` 4 bands only, global Z | `0.8742` | `0.6443` | `0.5844` |
| Within-subject mean-centering only (auditor check) | `0.9992` | `0.9861` | `0.9861` |
| `A4` 4 bands, within-subject Z | `1.0000` | `1.0000` | `1.0000` |

## What the independent auditor caught (Yellow Light, L3)

- Verified zero `subject_id` overlap across splits and zero SHA-256 drift in both `split_manifest.json` and `oracle_manifest.json`.
- Verified `0.0` floating-point difference when shuffling `test_rows` 100 times or evaluating each test subject separately.
- Flagged that the oracle's 3-seed one-sided `Label Shuffle` check (`mean AUROC = 0.2595 <= 0.65`) is statistically weak and can miss strong inverse shortcuts; recommended two-sided permutation tests.
- Built a **mean-centering-only** ablation (`Subject Macro-F1 = 0.9861` test, `0.9757` LOSO), showing that most of the gain came from baseline offset removal rather than variance scaling.
- Built a **single-window inference** counterexample (all 72 predictions collapse to `0.5117`, `AUROC = 0.5000`), confirming the model strictly requires multi-window offline unlabeled calibration per subject.
- Noted the synthetic dataset size (`3` test subjects) and absence of an external real cohort, capping the evidence rating at **L3**.
