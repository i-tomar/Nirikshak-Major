# Phase 4 plan: real public data evaluation

## Order and scope

Start from clean `main` on `phase/4-real-data`. Audit the actual Elliptic and BitcoinHeist files before choosing any column mapping or split boundary. Write `docs/data_audit/elliptic.md` and `docs/data_audit/bitcoinheist.md` with file inventory, schema, row and label counts, time coverage, missingness, imbalance and duplicates. Never modify, copy into an image, or stage external data. Do not use BABD-13 or add network fields to these datasets.

## Implementation

Add separate transaction-level Elliptic and address-level BitcoinHeist adapters and evaluation code under `backend/app/ml/realdata/` or `backend/scripts/external/`. Read the large CSVs with Polars lazy scans or bounded chunks. Use time-ordered training, validation and test slices from audited steps or years, eliminate unknown Elliptic labels from training and metrics, and prevent entity overlap across slices. Fit fixed-seed XGBoost and simple and trivial baselines, calibrate and select thresholds on validation only, and report test PR-AUC, illicit-class precision/recall/F1, Precision@K, per-step Elliptic results and per-family BitcoinHeist recall. Use bounded-sample SHAP for BitcoinHeist. Save verified model cards with data and model hashes. Keep these models and outputs separate from the wallet alert pipeline and mark every result `real_public`.

Add `backend/scripts/real_eval.py`, matching `real-eval` targets in `tasks.ps1` and `Makefile`, the bounded `/api/model/real-data` result route, `docs/real_data_results.md`, and benchmark details in `docs/benchmarks.md`. A missing external dataset must return `not_available` without breaking ordinary `check`. Generated results and model files remain ignored under backend data and models.

## Tests and gates

Use tiny format-matching fixtures to test both adapters, time ordering, no transaction/address overlap, unknown-label exclusion, calibration and threshold use of validation only, near-chance label shuffle, baseline comparisons, per-time-step/family outputs, model tamper refusal, missing-dataset behavior, and bounded API behavior without labels or raw records. Keep all existing tests and API responses. Run focused tests, `.\tasks.ps1 real-eval` on the full local files, `.\tasks.ps1 check` on Windows and the same tests in Docker, plus a 12 GB Docker real-eval timing and peak-RAM run. Confirm `git ls-files backend/data/external` is empty, audit staged paths and sizes before each commit, stop Docker containers, write actual outputs to `docs/phase_reports/phase-4.md`, and merge/tag only after every gate passes. If a development-tool step is blocked only by network, record `BLOCKED: network`, commit remaining work, and stop without merging or tagging.
