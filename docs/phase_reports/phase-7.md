# Phase 7 — Evaluation and benchmarks

## Result

Phase 7 evaluation and full `check` gates passed on 30 December 2026. Work was completed on `phase/7-evaluation`; merge and tag follow this report commit.

## What was completed

- Added the resumable 50,000-transaction synthetic evaluation for normal, sparse and adversarial profiles, five paired seeds, complete-entity chronological splits, validation-only calibration/threshold selection, test-set cluster bootstrap intervals, baselines, ablations, label-shuffle controls and expansion analysis. Full tables are in `docs/evaluation.md`.
- Ran isolated Docker Linux scale and API benchmarks at 100,000 and 1,000,000 transactions with networking disabled and a configured 12 GiB limit. Results are in `docs/benchmarks.md`, `docs/phase7_scale_100000.json` and `docs/phase7_scale_1000000.json`. Five million rows were not attempted because the measured 1M container peak multiplied by five exceeds the measured effective Docker memory limit.
- Removed dynamic SQL assembly from the large-graph builder by materializing wallet nodes separately before the static parameterized union query. Narrowed the graph type in the one-row correlation regression test.
- Updated the frontend lockfile to resolve the high-severity `es-toolkit` advisory. Added the narrowly scoped, no-fix Pillow CVE exception to the shared task runner and documented its rationale in `docs/DECISIONS.md`.

## Commands and actual gate results

| Command/check | Result |
| --- | --- |
| `.\tasks.ps1 evaluate` | Exit 0. Reused completed caches for all profile/seed evaluations, reran normal seed 41 for reproducibility in 696.508 seconds, built the backend image, completed 100K and 1M Docker build/API/expansion measurements, and printed `phase7 benchmark finalization complete`. |
| `.\tasks.ps1 check` — Windows | Exit 0. Backend tests: `140 passed, 1 warning in 187.92s`. Verifiers `verify_phase1.py` through `verify_phase5.py` completed successfully; Phase 5 graph verifier reported all 24 checks passed. |
| Ruff | `All checks passed!` |
| Mypy | `Success: no issues found in 79 source files` |
| Bandit | `No issues identified`; 0 low, medium or high findings. |
| pip-audit | `No known vulnerabilities found, 1 ignored`. The single ignored item is documented CVE-2026-137940; no fixed Pillow version was listed by the advisory at check time. |
| Frontend lint | 0 errors, 2 existing React Hook dependency warnings. |
| Frontend build | Succeeded in 10.91 seconds; Vite emitted its existing large-chunk warning. |
| `npm audit --omit=dev --audit-level=high` | `found 0 vulnerabilities`. |
| Docker build and seed | Backend image built; `docker compose run --rm backend python scripts/seed_demo.py` completed. |
| Docker backend tests | `140 passed, 1 warning in 252.05s`. |
| Docker cleanup | `docker compose stop` completed; `docker ps` showed no running containers. |
| Fixed-metric source scan | No matches for `0.962`, `0.931`, `0.968`, `0.925`, or `0.928` in `backend/app` or `frontend/src`. |

The verifier logs include expected negative-test errors and a warning that the optional external live Uvicorn probe was not running; the in-process verifier tests passed. The full check’s first attempt exposed root-scoped Ruff import ordering, which was corrected and the complete check rerun successfully.

## Measured results

Synthetic results below are means across five seeds from `docs/evaluation.md`; they are not real-world estimates. The test-positive counts for seeds 41–45 were normal `320, 267, 327, 439, 370`; sparse `837, 812, 838, 920, 920`; adversarial `400, 396, 305, 369, 379`.

| Synthetic profile | Behavior-only mean PR-AUC | Full with expansion mean PR-AUC | Full without expansion mean PR-AUC |
| --- | ---: | ---: | ---: |
| normal | 0.0160 | 0.9938 | 0.9926 |
| sparse | 0.0339 | 0.9932 | 0.9855 |
| adversarial | 0.0174 | 0.9919 | 0.9907 |

The report finds no detectable expansion difference in sparse Precision@20 across seeds. The high synthetic scores and the large gaps to behavior-only baselines warrant caution: the generator’s patterns are more regular than field traffic, and these metrics say nothing about investigator outcomes.

Real-public benchmark values are separate from synthetic wallet evaluation and do not feed the alert pipeline. `docs/evaluation.md` reports Elliptic with 1,083 test positives, XGBoost PR-AUC `0.744819` versus trivial baseline `0.064967`; BitcoinHeist with 3,424 test positives, XGBoost PR-AUC `0.006154` versus trivial baseline `0.004950`. They describe the public dataset labels and remain subject to sampling and distribution limitations.

The scale JSON files and `docs/benchmarks.md` label the measurements `synthetic`:

- 100K transactions: container peak `4,491.6 MiB`; 299,254 graph nodes. Alert-list p95 was `43.592 ms`, detail p95 `99.888 ms`, and 150-node graph-subgraph p95 `254.307 ms`.
- 1M transactions: container peak `6,371.2 MiB`; 1,203,254 graph nodes. Alert-list p95 was `53.430 ms`, detail p95 `107.679 ms`, and 150-node graph-subgraph p95 `14.673 ms`.
- The measured effective Docker memory limit was `7,802.6 MiB`, below the configured 12 GiB. 5M was not measured; the report records the capacity-based reason. Expansion stress-test numbers are fixture-specific; the dense test observed 38 nodes versus 10,519 naive two-hop nodes, while the sparse test did not reduce the one-node neighborhoods.

## Security and caveats

The large-graph query now keeps values in DuckDB parameters and no longer interpolates the wallet query into SQL. Bandit is clean. The only audit exception is the single medium Pillow advisory described in `docs/DECISIONS.md`; the application and scripts do not use PIL/ImageMath, and the advisory had no fixed version at the time. The frontend audit’s fixable high advisory was resolved through the lockfile.

The 1M API latency is from a bounded Docker benchmark with 200 calls per endpoint and includes cache-warmed repeated requests; it is not cold-start latency. The report’s hash-derived throughput labels have no classification meaning. Expansion results are synthetic, expansion gain is not statistically established for sparse Precision@20, and performance on dense production neighbourhoods is not established by these fixtures.

## Git state

This report is committed on `phase/7-evaluation`. The final phase branch is eligible for the required `--no-ff` merge into `main` and `phase-7-done` tag because the evaluation and full check gates passed. No dataset, external data, model artifact, secret, or file over 5 MB was staged.
