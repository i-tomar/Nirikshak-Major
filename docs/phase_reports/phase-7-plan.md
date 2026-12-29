# Phase 7 plan: evaluation and benchmarks

3 December 2026. Base: clean `main`. Branch: `phase/7-evaluation`.

## Files to create or change

- Add an offline, deterministic evaluation runner in `backend/scripts/evaluate.py` and focused metric/bootstrap/report modules under `backend/app/ml/`. Reuse the Phase 1 generator, Phase 3B grouped chronological training and Phase 6 sparse engine without reading test labels for fitting, calibration, seed selection or threshold choice.
- Update `tasks.ps1`, `Makefile` and their shared runner so `evaluate` regenerates `backend/data/analysis/evaluation_report.json`, `docs/evaluation.md` and `docs/benchmarks.md`.
- Change `backend/app/routers/models.py` to read and validate the saved report, returning `not_evaluated` when absent. Update only `frontend/src/lib/api.ts` types in frontend source.
- Add tests for known-answer ranking metrics, bootstrap and paired differences, calibration, schema, missing-report API, data-source and positive-support labels, deterministic tiny runs, shuffled-label and ground-truth isolation.
- Record methodology and any deviations in `docs/DECISIONS.md`, blockers in `docs/BLOCKERS.md`, and actual outputs in `docs/phase_reports/phase-7.md`.

## Evaluation design and gates

- Use three synthetic profiles, five data/model seeds and a documented transaction count. Fit only training groups, calibrate and choose thresholds on validation, and measure only test rows. Report per-seed and aggregate performance with 1,000 or more fixed-seed cluster bootstrap resamples, including sparse paired intervals and support counts. Keep real-public reports separate.
- Run normal-to-adversarial transfer, prevalence and behaviour baselines, supervised model, required ablations, label shuffle, sparse expansion/counterfactual efficiency and two-run ranking/explanation hash checks. Mark unavailable measures explicitly rather than fabricating them.
- Measure scale stages and API latencies in Docker with a 12 GiB limit, 200 calls per endpoint, and dense as well as sparse expansion. Record an unrun 5M benchmark with its actual reason if it does not fit.
- Run `./tasks.ps1 evaluate` and `./tasks.ps1 check` in PowerShell, including Docker pytest; run the fixed-number source scan and inspect outputs. Do not merge or tag unless all gates pass. Before each commit inspect `git status --short`, staged paths and staged file sizes; keep datasets, models, secrets and large files unstaged. Stop containers after checks.
