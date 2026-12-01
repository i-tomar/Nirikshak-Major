# Phase 3B models, propagation and scoring

1 December 2026 · Windows PowerShell and offline Docker

## Delivered

The original 24-feature Isolation Forest, legacy `risk_score`, existing API response fields and all previous tests remain in place. A robust median-deviation detector adds anomaly percentiles and detector agreement. XGBoost uses 31 timing-safe wallet features from Phase 3A; global or full-cluster values that can incorporate later observations are excluded from supervised training. Complete entity clusters are assigned to ordered training, validation and test slices by their latest wallet or correlation observation. Isotonic calibration uses validation labels only, and the model card reports test metrics only. The card contains dataset and model SHA-256 hashes, feature names, parameters, seed, class and cluster counts, split times, source, scoring weights and training date. Loading refuses a tampered artifact or a dataset hash mismatch. The 24-feature Isolation Forest training data and card are stored separately as a behavior-only baseline for Phase 7.

Risk propagation uses typed direct, inferred and contextual wallet links with 0.5 hop decay, a three-hop limit, confidence floor and hub influence cap. Seeds come from the reviewed local watch list; when it is empty or missing, a loaded verified model supplies only high-confidence positive wallets from its training slice. `priority_score` blends calibrated probability, anomaly percentile, pattern flags and propagation at 0.45/0.25/0.15/0.15. `confidence` is a separate 0–1 blend of detector agreement and evidence quantity. Leads also carry priority tier, pattern name, model version, source and provenance. The old score remains in `legacy_risk_score` and `risk_score` for existing callers. The Docker API sees trained models through a read-only mount when `NIRIKSHAK_VERIFIED_MODEL_DIR=/app/verified_models` is set; a write attempt in that mount raised `OSError`.

## Evaluation and scale

On the seeded 5,000-transaction fixture, 4,915 wallets yielded 31 supervised inputs. The grouped chronological split had 2,517 training clusters (237 positive, 2,280 negative), 838 validation clusters (39 positive, 821 negative) and 839 test clusters (51 positive, 1,487 negative). The final training, validation and test feature times were 2025-01-06T11:12:28.816128Z, 2025-01-07T19:34:52.964349Z and 2025-01-08T16:37:53.606381Z. Held-out test PR-AUC was **0.9842437** and ROC-AUC **0.9997033**. Ten fixed shuffled-label controls averaged PR-AUC **0.0449020** and ROC-AUC **0.5285982**; test prevalence was 51/1,538 (**0.03316**). These are synthetic-fixture results. The two unsupervised detectors agreed for **92.1465%** of wallets and each flagged 246. No comparison with the baseline is reported in this phase.

The offline Docker benchmark used the full 1,000,000-row Phase 1 CSV fixture, with 1,000,000 valid normalized transactions and 200,000 wallets. The fixture has no ground truth, so fixed hash-derived labels exercised training throughput only; their classification metrics are not used. Preparation took **18.102 s**, XGBoost fitting, validation calibration and serialization **3.563 s**, and baseline fitting plus verified scoring, active one-seed propagation and priority scoring **5.810 s**. Fresh child-process peak RSS was **6,265.1 MiB**, below the 12 GiB configured container limit. The peak covers all three stages cumulatively; separate stage peaks were not measured. `docs/benchmarks.md` records the method and numbers.

## Verification

Hand-built tests cover chronological cluster containment, future-dependent feature exclusion, correlation observation time, shuffled labels, training-only seeds, missing watch-list fallback, tampered model rejection, propagation decay and hops, confidence floor, hub cap and deterministic paths. Existing tests check API label exclusion and no forbidden correlation wording. The source-tree guard finds no ground-truth file reference in application modules. No test was removed, skipped or weakened. Phase 5 graph verification still reports 10,650 nodes and 78,427 edges. The frontend lockfile resolves transitive `cross-spawn` 7.1.2 after a newly reported critical npm audit advisory; frontend source is unchanged.

Final `.\tasks.ps1 check` exited **0**:

```text
Windows pytest: 97 passed, 1 warning in 105.15s
verify_phase1.py: PHASE 1 VERIFICATION SUCCESSFUL
verify_phase2.py: PHASE 2 IMPLEMENTATION & VERIFICATION COMPLETED SUCCESSFULLY
verify_phase3.py: PHASE 3 SUITE VERIFICATION SUCCESSFUL: All 8 Tests Passed
verify_phase4.py: PHASE 4 VERIFICATION SUITE SUCCESSFUL: ALL 8 TESTS PASSED
verify_phase5.py: PHASE 5 VERIFICATION COMPLETE: ALL 24 TESTS PASSED
ruff: All checks passed
mypy: Success: no issues found in 52 source files
bandit: No issues identified
pip-audit: No known vulnerabilities found
frontend lint: 0 errors, 2 existing warnings
frontend build: built in 11.22s
npm audit --omit=dev: found 0 vulnerabilities
Docker pytest: 97 passed, 1 warning in 77.97s
docker compose stop: backend and frontend Stopped
FINAL_CHECK_EXIT=0
```

After the gate stopped writing fixture outputs, `.\.venv\Scripts\python.exe backend\scripts\train_phase3b.py` exited 0. Its final leads table had 4,915 rows, **4,903** nonzero propagated risks, `pattern_name` and `confidence` columns, confidence range **0.083–0.896**, no label, scenario name or ground-truth column, and `high_confidence_training_slice` as the seed source. `docker ps` showed no running containers.

## Limits and Git

The split orders each entity by its latest feature observation. Earlier transaction history inside a later entity can precede the training boundary; each feature row is nevertheless assigned by its own latest wallet or correlation observation. The model card hashes normalized transactions, while the supervised feature selection is fixed in code and verified at load. The reference Docker mount is read-only for the API process; the Windows host account can write its local training directory. No generated model file is committed. An earlier check was interrupted by Docker Desktop exiting, and a subsequent run found the new npm advisory. Both were addressed before the final green gate. The branch is `phase/3b-models-risk`; implementation and report commit, merge and tag are recorded in Git after this report was written.
