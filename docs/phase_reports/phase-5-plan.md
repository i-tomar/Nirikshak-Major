# Phase 5 plan: explainability and evidence

3 December 2026. Scope: additive alert explanations and evidence for the existing synthetic wallet pipeline. Preserve all existing API fields, verifiers, tests and 24 required numerical feature names. No Phase 6 UI or sparse engine work.

## Files and implementation

- Add `backend/config/sufficiency.json` and a validated settings loader; implement `backend/app/ml/sufficiency.py`, document the exact monotone formula and thresholds in `docs/sufficiency.md`, and record choices in `docs/DECISIONS.md`.
- Implement bounded, deterministic Phase 3B Tree SHAP and Isolation Forest percentile deviation in `backend/app/ml/explain.py`. Verify the model file hash before deserializing. Explain top-K alerts only (default 2,000), store base value and top eight signed values with model provenance, and retain all contributions internally for additivity checks.
- Extend `backend/app/ml/evidence.py` with three separately typed ledger groups built from existing transactions, patterns, propagation and Phase 2 correlation artifacts. Bind source transaction IDs to actual data and keep confidence and evidence-type boundaries explicit. Add structured signal-backed blind spots.
- Extend the analysis runner and stored outputs with bounded explanation artifacts, run provenance and a small prior-run snapshot for deterministic risk-change descriptions. Add `GET /api/alerts/{id}/changes` and additive Pydantic fields on alert detail; preserve existing alert responses. Make model-feature/importance routes read saved model metadata and explanation results instead of fixed values. Update `frontend/src/lib/api.ts` types only.
- Add a dedicated explanation benchmark command/script and document measured K=2,000 Docker time and peak RAM on the complete 1M-row Phase 1 fixture in `docs/benchmarks.md`.

## Tests and gates

- Hand-built tests: SHAP additivity, deterministic output and tampered-file refusal; deviation label; evidence provenance and direct/inferred/contextual boundaries; no forbidden ledger wording or ground-truth labels; sufficiency boundaries, monotonicity and hand calculation; every blind-spot trigger; snapshot change/no-prior behavior; route bounds, injection payloads and deterministic output; one-transaction LOW + SPARSE_HISTORY end to end.
- Run focused tests, legacy verifiers, `.\tasks.ps1 check` (Windows and Docker backend tests, linters, security audits, frontend lint/build), the seeded alert-detail gate, and the 1M-row Docker explanation benchmark under the 12 GB limit. Record actual outputs in `docs/phase_reports/phase-5.md`. If a development network step alone is blocked, record `BLOCKED: network` in `docs/BLOCKERS.md`, commit completed work and stop unmerged/untagged.
- Before each commit print `git status --short` and audit every staged path and size. Never stage external data, environments, caches, secrets, `.mmdb`, generated models or any file above 5 MB. Stop Docker containers. Merge `--no-ff` into `main` and tag `phase-5-done` only after all gates are green; do not push.

The requested fixed disclaimer is an explicit exception to the forbidden-word scan because it contains the words “proof” and “identity”; tests will enforce it only in that disclaimer and reject those words in evidence and explanation statements.
