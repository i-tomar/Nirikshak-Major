# Phase 4b: BitcoinHeist diagnostics

1 December 2026 · branch `phase/4b-bitcoinheist-diagnostics` · data source `real_public`

## Work and evidence

The offline diagnostic runner `backend/scripts/external/bitcoinheist_diagnostics.py` audits the unchanged 2,916,697-row CSV and compares the original strict year/address-disjoint holdout, fixed-seed random rows, and a chronological split that retains repeated addresses. `real-eval` now regenerates ignored `bitcoinheist_diagnostics.json` and a separate measured section in `docs/real_data_results.md`. Five new fixture tests cover strict zero address overlap, random overlap accounting, raw-label/feature audit, validation-only threshold choice, and stale diagnostic schema handling. Existing tests were retained. The original Phase 4 strict result was not removed or replaced.

The final `.\tasks.ps1 real-eval` exited **0**. It printed Elliptic evaluated in 2.503 s (1,067.8 MiB cumulative process peak), BitcoinHeist evaluated in 13.889 s (1,245.7 MiB), and BitcoinHeist diagnostics in 44.428 s (3,154.5 MiB cumulative process peak). The process maximum is cumulative across all three stages, not independent peak memory for each. The diagnostic output is computed from the full CSV, without sampling model rows. No external file was modified or committed.

### Sanity checks

The raw label audit printed `white` plus all 28 ransomware family strings, their mapping, and every family/year count in `docs/real_data_results.md`. Across all years it found 96,767 repeated addresses, 285,602 additional rows for those addresses, 27,661 cross-year addresses, and **0 exact duplicate rows**. The strict split has 22,293 positive / 1,815,284 negative fit rows, 15,478 / 357,306 validation rows, and 3,424 / 688,309 test rows. Its measured address overlap is **0**. The diagnostic report prints every strict test family count and one-vs-rest negative count.

The six model features are the CSV's `length`, `weight`, `count`, `looped`, `neighbors`, and `income`. Their audited dtypes, minimum/maximum, distinct counts, nulls, and modal shares are printed in the results document. All have zero nulls, and none is constant or ≥99% constant. XGBoost consumes raw numeric values, with no scaling or transformation; the separate logistic baseline alone uses `StandardScaler`. `address`, `year`, `day`, and `label` are excluded from model arrays, and the adapter builds no feature from the label. The upstream provenance of the published numeric columns cannot be established from the CSV alone.

The strict test has **3,423 positives in 2017 and only 1 in 2018**. A year with fewer than 30 positives has statistically unreliable year-level recall; the combined holdout is effectively a 2017 test. `princetonCerber` contributes **3,180 of 3,424** positive strict test rows. It has **zero positives in strict fit** and 6,043 raw rows in 2016 validation. Other family/year counts are printed in the generated report.

### Comparison experiments

All models use seed 42. The diagnostic operating point selects a threshold on validation for a **5% precision target**, then prints actual test precision separately. Precision@K uses K=100. A 10% target was checked on strict validation and was unreachable. Trivial PR-AUC is the test positive rate; its score is constant training prevalence.

| Split | Address overlap | Test PR-AUC | Trivial PR-AUC | Recall at validation threshold | Actual test precision | Precision@100 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Strict year, address-disjoint | 0 | 0.006154 | 0.004950 | 0.9019 | 0.0058 | 0.0000 |
| Naive random rows | 46,015 | 0.078506 | 0.014419 | 0.5908 | 0.0566 | 0.0800 |
| Year, overlap allowed | 7,696 | 0.006177 | 0.004995 | 0.8541 | 0.0062 | 0.0000 |

The naive random score is about 12.8 times the strict PR-AUC, but its test positive rate is also about 2.9 times higher and 46,015 addresses cross slices. The gain is consistent with leakage and easier same-period interpolation; it cannot be assigned to one cause from this experiment. The year split with address overlap barely changes PR-AUC.

The unchanged Phase 4 F1-selected validation threshold is **0.0527859**. At that threshold strict test recall is **0.03125**; excluding Cerber raises recall to **0.3197** among the remaining 244 positive rows. Validation positive rate is **4.1520%**, test positive rate **0.4950%**. A separate 5%-validation-precision threshold of **0.0244996** gives strict test recall **0.9019**, but actual test precision is only **0.0058**, close to prevalence. Thus threshold choice and calibration transfer badly to the later year; high recall here comes with many false positives. Without Cerber, strict PR-AUC is **0.000791** against a **0.000354** trivial baseline, on 244 positives.

Only `montrealDMALocker` has ≥30 positives in both strict fit and validation; its strict test has **zero** positives, so test PR-AUC is not measurable. A separate address-disjoint family diagnostic uses 2016 days 1–240 fit, 2016 days 241–365 validation, and 2017 test. It gives Cerber 2,898 / 3,145 / 3,180 positives and PR-AUC **0.051843** against **0.008734** trivial; Locky 5,574 / 1,011 / 40 positives and PR-AUC **0.004007** against **0.000110** trivial. Locky has only 40 test positives, so uncertainty remains high. `montrealCryptXXX` has zero positive test rows and no measurable test PR-AUC. These are independent diagnostic splits; they do not alter the strict benchmark.

The bounded grid used 80 trees/depth 2/rate 0.05, 120/depth 4/rate 0.05, and 160/depth 3/rate 0.1. Their validation PR-AUCs were **0.048340**, **0.055567**, and **0.057389**. The last candidate was selected using validation only, calibrated there, and evaluated once on the original strict test: PR-AUC **0.005356** versus **0.004950** trivial, recall **0.8782** at its validation precision threshold, Precision@100 **0**. Tuning did not improve the held-out PR-AUC.

### Conclusion and limits

The audit and fixtures found no label parsing, feature-selection, scaling, or strict address-overlap bug in the benchmark pipeline. The original near-chance score persists after a validation-only hyperparameter search. Family emergence, prevalence shift, and poor threshold transfer are concrete reasons this strict later-year task is difficult. The random-row score does not establish future-year performance. Public labels and collection may be incomplete or sampled; these results do not estimate field performance or attribution accuracy. The separate family experiment shows some later-emerging labels are learnable when present in training, under a different chronological question.

## Verification and security

The focused Phase 4/4b fixtures passed (10 tests). `git ls-files backend/data/external` printed nothing. All diagnostic SQL uses fixed audited identifiers and bound values for parameters. The application and tests make no outbound calls. Generated results and models remain ignored. The final `.\tasks.ps1 check` exited **0**. Windows pytest: **107 passed, 1 warning in 34.69 s**; Docker pytest: **107 passed, 1 warning in 85.23 s**. Verifiers 1–5 passed, including Phase 3 and 4 eight-test suites and Phase 5's 24 tests. Ruff: **All checks passed**; mypy: **no issues in 60 source files**; Bandit: **no issues identified**; pip-audit: **no known vulnerabilities**; frontend lint: **0 errors, 2 existing warnings**; frontend build succeeded; `npm audit --omit=dev`: **0 vulnerabilities**. The check log confirms `docker compose stop` stopped backend and frontend. Docker Desktop was unavailable for a later `compose ps` query, so that later query could not independently inspect containers.

## Final gate and Git state

Final settled-file check: `PHASE4B_CHECK_FINAL_EXIT=0`. Final real-data regeneration: `PHASE4B_REAL_EVAL_FINAL_EXIT=0`. Branch before merge: `phase/4b-bitcoinheist-diagnostics`, based on clean `main` at `8101f30`. Staged paths and sizes are audited before each commit. Merge `--no-ff` and tag `phase-4b-done` are conditional on the clean Git audit. No push.
