# Phase 9 — Frontend on live data

## Result

The Phase 9 implementation and configured gates passed on Windows and inside
Docker. Work was performed on `phase/9-frontend-live`, based on `0ef6250`
(`phase-8: authentication and security hardening`). This report is written
before the Phase 9 commit, merge, and tag; those actions remain pending.

## What was built

- Added the live dashboard as the default and retained the prior dashboard as
  an explicitly opted-in demo (`VITE_DEMO_MODE=true`) with a visible status
  banner.
- Added a login screen and an in-memory bearer-token flow. Tokens are cleared
  on reload and are not written to local or session storage.
- Added live overview, ranked/paginated alerts and detail evidence, bounded
  Cytoscape link analysis, wallet investigation and bounded expansion, cluster
  and pattern views, dataset upload/quarantine results, and separate synthetic
  and real-public model report sections.
- Added source labels, explicit unavailable/empty/error states, and a
  high-priority count from the analysis-status response. The count is left
  unavailable until analysis exists rather than taking the active manifest's
  default zero.
- Added backend alert pagination, offset and pattern filtering, result source
  reporting, and compatibility for older Parquet schemas. SQL uses static
  statements and bound user values.
- Added focused alert pagination/source regression tests and recorded Phase 9
  decisions. Updated the Phase 5 verifier to check its historical tagged
  frontend delta, and made its final status line Windows-console safe.

## Commands run and actual results

| Command | Result |
|---|---|
| `.\tasks.ps1 seed` | Exit 0: `synthetic: 5000 transactions, 4915 wallets, 10650 graph nodes`. |
| `.\tasks.ps1 check` | Exit 0. Final Windows suite: `148 passed, 9 skipped, 1 warning in 183.77s`. |
| Phase verifiers invoked by `check` | Passed; Phase 5 printed `PHASE 5 VERIFICATION COMPLETE: ALL 24 TESTS PASSED!`. |
| Ruff | `All checks passed!` |
| Mypy | `Success: no issues found in 96 source files`. |
| Bandit | `No issues identified.` |
| pip-audit | `No known vulnerabilities found, 1 ignored`; the ignored Pillow advisory `CVE-2026-137940` is documented in `docs/DECISIONS.md`. |
| Frontend lint | 0 errors, 2 React Hook dependency warnings in the existing `WalletInvestigation.tsx` and `GraphPathInvestigator.tsx`. |
| Frontend build | Succeeded. Vite retained its large-chunk warning; the opt-in `DemoDashboard` bundle was 1,563.90 kB minified. |
| `npm audit --omit=dev --audit-level=high` | `found 0 vulnerabilities`. |
| Docker backend tests | `148 passed, 9 skipped, 1 warning in 270.07s`. Docker Compose stopped its services after the check; a subsequent `docker ps` showed no running containers. |
| `.\tasks.ps1 security` | Exit 0: Bandit reported no issues, pip-audit reported no known vulnerabilities with the documented single ignored advisory, npm audit found 0 vulnerabilities, and `Secret scan passed: 250 repository paths inspected.` |
| Focused backend regressions | `14 passed, 1 warning in 3.96s` for Phase 0 security, Phase 5 explanations, and Phase 9 alert pagination tests. |
| Browser smoke | Unauthenticated `/dashboard` redirected to login. With a disposable local account, the live UI loaded the seeded dataset; uploading its CSV returned `PASSED · SUCCESS`, 5,000 rows read, 5,000 valid, 0 rejected, and source `unlabelled_upload`. Running analysis updated the overview to 5,000 transactions, 4,915 wallets, and 622 high-risk leads, all labelled `unlabelled_upload`. Alerts/detail, graph, patterns, clusters, and model reports loaded; the bounded graph returned 11 nodes and 30 visible edges in the seeded run. The report page separately displayed `synthetic` and `real_public` labels for its existing reports. Temporary authentication files were removed after the smoke test. |
| `git diff --check` | Passed. |

Expected malformed-upload logging from the regression verifiers was part of
negative tests and did not fail a verifier. The single test warning is the
existing Starlette `TestClient`/httpx deprecation warning.

## Measurements and data source

The browser smoke used the locally generated synthetic dataset and then
uploaded its CSV through the UI. The UI correctly treated that upload as
`unlabelled_upload`; these counts are workflow evidence, not model-quality
results. No real-public benchmark was rerun and no new scale, peak-RAM, or
model-performance measurement was produced in Phase 9. Existing benchmark
reports remain separate from wallet-alert results.

## Security and honest caveats

- The live dashboard is the default; demo fixtures remain in a separate,
  opt-in route with a visible simulated-data banner. The legacy demo view still
  contains sample figures and persists its selected investigation wallet; it
  is not the live view and does not store authentication tokens.
- Alert filters keep request values parameterized. Bandit reports zero
  findings, and the historical-schema tests cover alert files without optional
  pattern, confidence, or source columns.
- Browser smoke was manual; no frontend browser-test runner was added. The
  full UI flow was exercised locally against the API, but the smoke is not a
  repeatable automated gate.
- The two lint warnings and Vite bundle-size warning remain. Docker hardening
  and offline packaging remain Phase 11; this phase did not change them.
- No cases, notes, exports, or provenance snapshots were added; those remain
  Phase 10 work. Phase 11 was intentionally left untouched.

## Git state

At report creation: branch `phase/9-frontend-live`, base commit `0ef6250`;
implementation and this report are uncommitted. No Phase 9 commit, merge,
`phase-9-done` tag, or push exists yet. The gate passed, so the prescribed
commit/merge/tag sequence is now eligible.
