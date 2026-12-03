# Phase 4b plan: BitcoinHeist diagnostics

1 December 2026. Scope is the real-public BitcoinHeist benchmark only. Preserve the Phase 4 strict holdout and keep all generated datasets and model artifacts outside Git.

## Files and work

- Inspect the actual CSV and current adapter. Add a reproducible diagnostic runner under `backend/scripts/external/` and narrowly reusable helpers under `backend/app/ml/realdata/` as needed. Print and save raw-label, per-year and per-family counts; class counts per slice; address duplicates and overlap; feature dtypes, ranges, variation, transformations, and feature/label separation.
- Compare the existing strict year/address-disjoint split with a fixed-seed random-row split and a year split that allows repeated addresses. Report overlap explicitly. Keep validation separate from training and test in every experiment.
- Run eligible family one-vs-rest diagnostics with stated minimum support. Use a predeclared chronological family split if the strict split has no eligible family. Run a small, fixed hyperparameter grid selected solely on the strict validation slice, then evaluate its selected model once on the unchanged strict test slice.
- Compute PR-AUC, recall at a validation-selected fixed-precision operating point, Precision@K, and prevalence baseline for each comparable experiment. Report strict metrics with and without Cerber, the validation threshold, prevalence shift, and the unusable 2018 year-level positive count. Write machine-readable diagnostics to ignored `backend/data/analysis/` and render a separate section in `docs/real_data_results.md`.
- Add focused fixture tests for split overlap, label/feature mapping, diagnostic metric and threshold behavior, and any bug fixed. Record decisions in `docs/DECISIONS.md` and actual commands/results in `docs/phase_reports/phase-4b.md`.

## Gates

- Run diagnostic CLI against the unchanged real CSV, `.\tasks.ps1 real-eval`, `.\tasks.ps1 check`, and the relevant Docker test/run. Confirm the normal evaluation preserves the strict-split result, all existing verifiers and tests pass, and `git ls-files backend/data/external` is empty.
- Before every commit inspect `git status --short` and staged names/sizes; stage no external data, environment, cache, secret, `.mmdb`, generated model, or file above 5 MB. Stop Docker containers. If only development network is blocked, record `BLOCKED: network`, commit completed work, and stop without merging or tagging. Otherwise merge `--no-ff` into `main`, tag `phase-4b-done`, and do not push.
