# Phase 4 real public data track

1 December 2026 · Windows PowerShell and offline Docker

## What was built

The actual local files were audited first in `docs/data_audit/elliptic.md` and `docs/data_audit/bitcoinheist.md`. Elliptic has 203,769 transactions in 49 time steps, 46,564 known labels and a headerless 167-column feature CSV. BitcoinHeist has 2,916,697 address observations over 2011–2018, including 27,661 addresses spanning years. `backend/app/ml/realdata/` contains separate benchmark adapters, model evaluation, hash-checked joblib loading, calibration, a logistic baseline, a trivial prevalence baseline and shuffled-label controls. `backend/scripts/external/real_eval.py` regenerates separate ignored `real_eval_elliptic.json` and `real_eval_bitcoinheist.json` files and the tracked `docs/real_data_results.md`. The existing `real-eval` target in both `tasks.ps1` and `Makefile` now invokes this executable script through the shared runner. A bounded `GET /api/model/real-data` route serves aggregate reports or `{"status":"not_evaluated"}` when unavailable. No real model feeds the wallet alert pipeline.

Elliptic uses a lazy projection and filter of the 689,683,771-byte CSV, materializing only labeled rows. The model takes 93 local numeric features, excluding the time step and the publisher's 72 backward/forward neighbor aggregates. Fit uses steps 1–28, validation 29–34 for isotonic calibration and threshold choice, and test 35–49. Unknown labels appear in none of those model slices or metrics. BitcoinHeist streams bounded DuckDB chunks from its 235,882,597-byte CSV. It uses six numeric features and assigns each address to its earliest year slice, excluding 14,603 later cross-slice rows. Fit uses 2011–2015, validation 2016 and test 2017–2018. Query ordering is fixed; two complete reruns produced identical model hashes and PR-AUC values. Bounded SHAP uses 256 actual test rows. Every generated result and card is labeled `data_source=real_public`.

## Commands and measured outputs

`.\tasks.ps1 real-eval` exited **0** and regenerated both result files. Its final warm-cache run printed:

```text
elliptic: evaluated, 2.405 s, cumulative Windows peak 1,047.8 MiB
bitcoinheist: evaluated, 13.560 s, cumulative Windows peak 1,250.1 MiB
```

The full, offline Docker benchmark ran with `--network none --memory 12g --memory-swap 12g`, the external directory mounted read-only, and no source-row sampling. It exited **0**:

```text
elliptic: evaluated, 14.627 s, cumulative process peak 1,215.4 MiB
bitcoinheist: evaluated, 21.482 s, cumulative process peak 1,629.3 MiB
```

Linux `ru_maxrss` is cumulative across the process. The final 1,629.3 MiB is the peak for both stages together, below the configured 12 GiB limit. The Docker image build context excludes `data/` and `models/`. SHAP's 256-row sample is intentional and affects explanations only, not fit or evaluation. `docs/benchmarks.md` records the method.

| Public-label test | XGBoost PR-AUC | Logistic PR-AUC | Trivial PR-AUC | XGBoost precision | Recall | F1 | Precision@100 | Shuffled-label PR-AUC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Elliptic, 16,670 known-label transactions | 0.744819 | 0.240231 | 0.064967 | 0.724907 | 0.720222 | 0.722557 | 1.000000 | 0.063278 |
| BitcoinHeist, 691,733 address observations | 0.006154 | 0.005456 | 0.004950 | 0.001891 | 0.031250 | 0.003565 | 0.000000 | 0.005032 |

The exact values in the generated JSON are computed from held-out rows. The Elliptic validation-selected threshold yields recall **0.8501** on test steps 35–42 and **0.0178** on steps 43–49. The generated document shows every test step. BitcoinHeist test prevalence is about **0.00495**; its XGBoost gain over the trivial PR-AUC baseline is small, and the validation-selected threshold misses most positives. Its per-family and per-year table is in `docs/real_data_results.md`; after overlap exclusion, 2018 has only one positive observation. The shuffled-label controls are near each test prevalence. The largest BitcoinHeist SHAP mean-absolute contributors in the bounded sample are `income`, `neighbors` and `weight`, with the full computed ranking in its JSON.

## Verification and security

Tiny format-matching fixtures test chronology, known-label filtering, cross-slice address exclusion, validation-only threshold selection, near-chance label shuffle, baseline reporting, per-step and per-family outputs, bounded SHAP, deterministic model hashes, tamper refusal, missing-dataset status and bounded API output. The route strips unexpected fields, including a sentinel raw label, and rejects oversized reports. The model cards hash the real input files and exact joblib bytes; loading checks the latter before deserialization. No application or test calls an outbound service. SQL values are bound parameters. `git ls-files backend/data/external` printed nothing; external files remain unchanged and were mounted read-only in Docker. No existing test was removed, skipped or weakened.

Final `.\tasks.ps1 check` exited **0** and logged its exit code:

```text
Windows pytest: 102 passed, 1 warning in 34.17s
verify_phase1.py: PHASE 1 VERIFICATION SUCCESSFUL
verify_phase2.py: PHASE 2 IMPLEMENTATION & VERIFICATION COMPLETED SUCCESSFULLY
verify_phase3.py: PHASE 3 SUITE VERIFICATION SUCCESSFUL: All 8 Tests Passed
verify_phase4.py: PHASE 4 VERIFICATION SUITE SUCCESSFUL: ALL 8 TESTS PASSED
verify_phase5.py: PHASE 5 VERIFICATION COMPLETE: ALL 24 TESTS PASSED
ruff: All checks passed
mypy: Success: no issues found in 58 source files
bandit: No issues identified
pip-audit: No known vulnerabilities found
frontend lint: 0 errors, 2 existing warnings
frontend build: built in 11.41s
npm audit --omit=dev: found 0 vulnerabilities
Docker pytest: 102 passed, 1 warning in 81.89s
docker compose stop: backend and frontend Stopped
PHASE4_CHECK_EXIT=0
```

## Limits, decisions and Git state

These are transaction-level and address-observation public-label benchmarks. Neither dataset has network IP/port/ASN evidence, and neither result estimates wallet alert quality or field performance. The public labels and their sampling may be incomplete. The Elliptic late-step collapse and weak BitcoinHeist result are reported as measured. No simulated network overlay or BABD adapter was added. The API has no authentication yet because that remains Phase 8; it returns bounded aggregate metrics only. `docs/DECISIONS.md` records the split, feature and overlap choices. The working branch is `phase/4-real-data`; merge and tag are conditional on a captured green gate. No push will be made.
