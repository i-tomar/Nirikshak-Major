# Phase 5 report: explainability and evidence

3 December 2026. Branch: `phase/5-explainability`. Scope was limited to additive alert explanations and evidence. The existing 24 required numerical features, alert fields, tests and earlier phase behavior remain available.

## Implementation

- `ml/explain.py` verifies the saved Phase 3B XGBoost model hash and data hash, then computes raw-margin Tree SHAP for the highest-priority K alerts (default 2,000). Each saved alert has the base value, eight largest signed contributions, the all-feature contribution sum, model version and model file hash. The 24-feature Isolation Forest receives a separate percentile-deviation explanation, explicitly labelled as a deviation rather than SHAP. Alerts beyond K receive the deviation and evidence ledger without claiming SHAP was run.
- `ml/evidence.py` writes separate Behavioural, Structural and Network/Contextual groups. Each item has an evidence type, confidence, reference, bounded source transaction IDs and correlation caveats where applicable. Direct observations are kept distinct from inferred cluster/pattern/propagation evidence and contextual infrastructure links.
- `ml/sufficiency.py` and `backend/config/sufficiency.json` implement a validated, monotone 0–1 evidence quantity score with LOW/MEDIUM/HIGH labels. The exact formula, bounds and one-transaction cap are in `docs/sufficiency.md`. Priority, model confidence and evidence sufficiency stay separate.
- Signal-backed blind spots explain shared or masked network context, CoinJoin ambiguity, sparse history and simulated network observations. Missing external verification labels and real-world identity attribution are always disclosed.
- The analysis saves bounded alert dossiers, measured SHAP feature importance, and a compact previous-run snapshot. `/api/alerts/{id}/changes` returns `no_previous_run` when appropriate or priority/tier movement, leading feature movement and evidence item additions/removals. The alert detail API adds typed explanation, ledger, sufficiency, blind spots, provenance and the requested interpretation disclaimer. The frontend change is limited to additive TypeScript API types.

## Seeded alert gate

` .\tasks.ps1 seed` generated 5,000 transactions, 4,915 wallets and 10,650 graph nodes. The Phase 3B trainer produced a verified model and regenerated dossiers. A real seeded alert returned `status=explained`, eight Tree SHAP contributions, all three ledger groups and model provenance. Its measured raw-margin additivity error was `1.3677490642294288e-06`. `/api/model/features` returned importance computed from stored SHAP results. A one-transaction wallet returned sufficiency `LOW` with score `0.34` and `SPARSE_HISTORY`; `/changes` returned `no_previous_run` before a second analysis.

## Tests

Hand-built fixtures cover SHAP additivity and fixed-seed determinism, model tampering refusal, ledger source IDs and evidence-type boundaries, blind-spot triggers, sufficiency arithmetic/boundaries/monotonicity, a one-transaction end-to-end alert, whole-dossier deterministic hashing at a fixed run time, previous-run changes, API bounds/injection and forbidden wording/ground-truth leakage. The legacy verifier's blanket prohibition on frontend edits was updated to permit only `frontend/src/lib/api.ts`, as required by this phase. No existing test was removed, skipped or weakened; the reason for that verifier adjustment is recorded in `docs/DECISIONS.md`.

The final `.\tasks.ps1 check` exited **0** on Windows. The Windows backend suite had **115 passed, 1 warning** in 48.01 seconds. The existing Phase 5 graph verifier passed all **24** checks. Ruff, mypy, Bandit and `pip-audit` passed; frontend lint exited 0 with two pre-existing React Hook warnings, TypeScript/Vite built successfully, and production `npm audit` found **0 vulnerabilities**. The Docker image built, seeded 5,000 transactions, and the same **115 tests passed, 1 warning** in 90.95 seconds. `docker compose stop` stopped the backend and frontend containers at the end of the gate. The sole warning in both pytest runs was an upstream Starlette `TestClient` deprecation.

## 1M-row Docker explanation benchmark

The offline container processed all 1,000,000 Phase 1 transactions and 200,000 wallets under `--memory 12g --memory-swap 12g`. Preparation/training/scoring peaked at 6,272.3 MiB. An isolated child process verified the model and source hashes and generated exactly 2,000 top-priority explanations in **3.303 seconds**, with **2,354.9 MiB** peak RSS and 31 measured aggregate SHAP importance features. It used a fixed-seed 32-row SHAP background and retained eight signed contributions per explained alert. No source rows were sampled for ranking or scoring. The full command and measurement method are in `docs/benchmarks.md`; the benchmark exited 0.

## Interpretation and limits

Tree SHAP explains the supervised model's raw margin, not its calibrated probability or blended priority. The deviation explanation is a population comparison, not a causal explanation of Isolation Forest. Correlation and graph structure remain investigative leads, with direct, inferred and contextual evidence separated. The benchmark fixture's arbitrary hash-derived labels exercise throughput only and are not accuracy evidence. Snapshots retain the top K alerts, so a wallet outside the prior snapshot correctly reports no previous run.
