# Phase 6 report: sparse-evidence engine

3 December 2026 · `phase/6-sparse-engine` · Windows PowerShell and Docker. The Phase 5 decision entry about `verify_phase5.py` step 23 was checked before this phase; it was already present in `docs/DECISIONS.md`.

## Built

`backend/app/ml/sparse.py` computes 15-component transaction DNA from a wallet's own transactions, empirical population percentiles, and similarity to hash-verified pattern centroids fitted only on chronological training groups and labels. `backend/app/ml/sparse_service.py` reads actual local transactions, priorities, correlations and saved typed edges for a bounded expansion, counterfactual removals, next actions and cached API responses. `backend/config/sparse.json` validates every limit and weight; `docs/sparse_engine.md` gives the vector and formulas. Analysis now writes `wallet_dna.parquet` and `sparse_edges.parquet` in ignored analysis data. The existing alert score and Phase 5 evidence remain intact.

`POST /api/investigations/{wallet}/expand` and cached `GET` use additive bounded Pydantic models. The body allows only `max_hops` 1–2, `max_nodes` 1–150 and `epsilon` 0–1; unknown fields and injection strings are rejected, and missing wallets receive generic 404 responses. The frontend change adds TypeScript API types only. The application reads no hidden labels. The offline trainer alone fits pattern centroids and verifies their source, centroid and parent-model hashes before runtime use.

`backend/scripts/sparse_eval.py` is an evaluation hook for Phase 7. It generates an isolated sparse synthetic profile, uses complete chronological entity groups for a 40/20/40 train/validation/test split, fits supervised and the original 24-feature Isolation Forest on training rows, calibrates with validation, and uses training-only propagation seeds. It writes ignored `backend/data/analysis/sparse_eval.json` with `data_source=synthetic`, sparse-wallet precision@K and recall@K for behaviour-only, full without expansion and full with expansion. These are preliminary synthetic hook values, not a final model comparison; Phase 7 will evaluate across profiles and ablations. The split change from the default 60/20/20 is documented in `DECISIONS.md` because that default produced zero sparse positives in the final slice, making recall undefined.

## Seeded gate and fixture evidence

`.\tasks.ps1 seed` exited 0 and generated 5,000 transactions, 4,915 wallets and 10,650 graph nodes. `backend/scripts/train_phase3b.py` exited 0 and reported 2,517 DNA training wallets. A real one-transaction seeded wallet returned HTTP 200 with sufficiency `LOW` (`0.34`) both before and after expansion, four added neighbours, priority **99.76 → 100.00**, three counterfactual removals, `fragile=false`, three next actions and provenance. With the verified model directory, its DNA nearest training-pattern centroid was `rapid_multihop` with similarity `0.665199`. The response disclosed limited history and did not include hidden labels or synthetic scenario identifiers. The cached GET returned the same result.

Eight hand-built Phase 6 tests passed. They include one-transaction DNA, train-only centroid fitting, tampered-artifact refusal, group-preserving time split, exact epsilon/node/hop/efficiency behavior, a hub with 41 naive two-hop nodes versus one inspected bounded node, fragile single-link and robust redundant-link cases, conditional next actions, forbidden wording, deterministic API hash, unknown-wallet and body/path injection bounds, and a one-transaction end-to-end LOW-sufficiency API fixture. No prior test was removed, skipped or weakened.

## 1M-row Docker benchmark

The first benchmark attempt correctly stopped when the original 1M-row Phase 1 scale fixture had fewer than 1,000 wallets with 1–2 transactions. The corrected streaming fixture retained all 1,000,000 source rows and assigned distinct wallets to its first 1,000 transactions, yielding 202,000 wallets and at least 2,000 one-transaction wallets. No source row was sampled. `docker run --rm --network none --memory 12g --memory-swap 12g ... python scripts/benchmark_phase3b.py --with-sparse` exited **0**. Preparation took **8.871 s**, model fitting **1.620 s**, scoring **2.397 s**, and parent process peak RSS was **6,232.7 MiB**.

The isolated expansion child scanned one- and two-hop typed edge candidates for 1,000 sparse wallets, inspected **1,000 nodes**, computed **1,000 single-edge counterfactual removals**, and completed in **0.261 s**, or **0.000261 s per wallet**, with **2,346.3 MiB** peak RSS. The measurement includes loading leads and candidate edges, constructing the index, expansion and counterfactuals. This fixture exercises the sparse one-link case, not a dense two-hop graph; separate known-answer tests cover hub and budget behavior. `docs/benchmarks.md` records the command and method. No Docker container remained after the offline run.

## Full check and security

The settled-tree `.\tasks.ps1 check` exited **0**. Its actual output was:

```text
Windows pytest: 123 passed, 1 warning in 39.60s
verify_phase1.py: PHASE 1 VERIFICATION SUCCESSFUL
verify_phase2.py: PHASE 2 IMPLEMENTATION & VERIFICATION COMPLETED SUCCESSFULLY
verify_phase3.py: PHASE 3 SUITE VERIFICATION SUCCESSFUL: All 8 Tests Passed
verify_phase4.py: PHASE 4 VERIFICATION SUITE SUCCESSFUL: ALL 8 TESTS PASSED
verify_phase5.py: PHASE 5 VERIFICATION COMPLETE: ALL 24 TESTS PASSED
Ruff: All checks passed
mypy: Success: no issues found in 71 source files
Bandit: No issues identified
pip-audit: No known vulnerabilities found
frontend lint: 0 errors, 2 existing warnings
frontend build: built in 12.72s
npm audit --omit=dev: found 0 vulnerabilities
Docker pytest: 123 passed, 1 warning in 78.89s
docker compose stop: backend and frontend Stopped
PHASE6_CHECK_EXIT=0
```

The pytest warning is the existing Starlette `TestClient` deprecation. New SQL binds wallet identifiers and request values. Generated caches use SHA-256 wallet filenames and current-run provenance checks. There are no application or test outbound calls. The legacy verifier and 24 numerical feature names are preserved. Model and external dataset artifacts remain ignored and unstaged. `docker ps` printed no running containers after the gate.

## Limits and Git

The edge recency input uses the later endpoint wallet event as a proxy because typed wallet edges do not retain an exact relay time. A one-transaction wallet's burst-gap component uses the capped value 1 to indicate no observed within-wallet proximity, with no claim of repeated activity. The Phase 6 benchmark's 1,000 wallets each had one direct neighbour; throughput for dense two-hop neighbourhoods and the full 1M-row DNA population build is not measured by that fixture. Contextual priority is capped at 20 points and reported separately from saved Phase 3B priority. The evaluation hook retains the current full pipeline's population ranks and pattern context, so its synthetic output is not a prospective field-performance estimate.

At report-writing time the branch is `phase/6-sparse-engine`, with plan commit `f81c780` and green implementation commit `507388d`. The report commit, no-fast-forward merge and `phase-6-done` tag follow only after the final staged audit. No push will be made.
