# Phase 3A features, entity clustering and patterns

28 November 2026 · Windows PowerShell and Docker · **GREEN**

## What was built

The 24 existing numerical model inputs and API fields remain intact. `backend/app/ml/features.py` adds 18 finite, label-free wallet features, for 42 numerical features in the output; `docs/features.md` defines each. `backend/app/ml/clustering.py` creates deterministic common-input entities, excludes CoinJoin-like transactions from ownership merges, and records change-address links separately as inferred evidence. Fixed-seed random-walk suggestions are also labelled inferred. `backend/app/ml/patterns.py` detects peeling, CoinJoin-like, rapid multi-hop, fan-in, fan-out and burst patterns with structured evidence and thresholds in `backend/config/patterns.json`. The analysis pipeline adds entity IDs and pattern memberships to leads and features without renaming existing columns. Bounded `/api/clusters` and `/api/patterns` routes expose the new results. New tests cover hand-built positive and negative cases, injection and bounds, label isolation, determinism and seeded detector recall. No existing test was removed, skipped or weakened.

## Commands and actual outputs

Final `.\tasks.ps1 check` exited **0**:

```text
Windows pytest: 85 passed, 1 warning in 98.86s
verify_phase1.py: PHASE 1 VERIFICATION SUCCESSFUL
verify_phase2.py: PHASE 2 IMPLEMENTATION & VERIFICATION COMPLETED SUCCESSFULLY
verify_phase3.py: PHASE 3 SUITE VERIFICATION SUCCESSFUL: All 8 Tests Passed
verify_phase4.py: PHASE 4 VERIFICATION SUITE SUCCESSFUL: ALL 8 TESTS PASSED
verify_phase5.py: PHASE 5 VERIFICATION COMPLETE: ALL 24 TESTS PASSED
ruff: All checks passed!
mypy: Success: no issues found in 46 source files
bandit: High 0, Medium 0, Low 0
pip-audit: No known vulnerabilities found
frontend lint: 0 errors, 2 existing warnings
frontend build: built in 14.04s
npm audit --omit=dev: found 0 vulnerabilities
Docker pytest: 85 passed, 1 warning in 82.99s
docker compose stop: backend and frontend Stopped
CHECK_EXIT=0
```

`docker compose up --build -d` showed a healthy backend and running frontend. Both were stopped afterward; `docker compose ps --status running` showed only its header. The new routes passed TestClient bounds and injection cases. The seeded 1,000-row detector test reported peeling **8/8**, CoinJoin **1/1** and fan-in **8/8** scenario recall; labels were read only by the test. A seeded 5,000-row analysis yielded 4,915 feature rows, six behavioral groups and finite feature values.

## Measured performance and limits

`docker compose run --rm backend python scripts/benchmark_phase3a.py --rows 1000000` completed on all **1,000,000** transactions and **200,000** wallets under the configured 12 GiB memory limit. Ingestion including correlations took **60.134 s**; six detectors **2.812 s**; entity clustering **1.159 s**; extended features **2.057 s**; existing behavioral KMeans **2.430 s**. Whole-process peak RSS was **6,339.6 MiB**. Stage readings are cumulative upper bounds, not independent peaks. The regular million-row workload produced no positive patterns; the seeded test supplies positive recall evidence. Core scans and KMeans fitting used all rows; the pre-existing silhouette diagnostic samples up to 2,000 wallets. `docs/benchmarks.md` contains the table and measurement method. Fixed UTC detector buckets can miss activity across a boundary, and rule confidences are heuristic. The 24-input trained model remains unchanged for Phase 3A.

## Security, decisions and Git state

New API inputs have bounded Pydantic types; database predicates use bound parameters. Injection cases include SQL syntax, null bytes, Unicode lookalikes, long values and traversal strings, and assert no leaked rows, stack traces or changed Parquet hashes. Feature code does not read `ground_truth.json`; an instrumented test enforces this. `docs/DECISIONS.md` records inference and benchmark limitations, including the narrow missing-stub type ignore. At report commit time the branch is `phase/3a-features-patterns`; implementation commits are `6e0c91e`, `5e0bb5b`, `da7632b` and `0000d73`. The final merge and tag are recorded in Git after this report commit. No external data, geoip data, virtual environment, cache, secret, key or file over 5 MiB was staged. The branch was not pushed.
