# Phase 8 — Auth & security hardening

## Result

The Phase 8 implementation and required gates passed on Windows and in Docker.
The phase is on `phase/8-auth-security`; it remains unmerged and untagged until
the report and implementation are committed.

## What was built

- Added `backend/app/security/` for SQLite-backed users, Argon2id password
  verification, signed short-lived JWTs, live role checks, login lockout,
  request throttling, audit chaining, and input-safety helpers.
- Made the one-time administrator bootstrap atomic under concurrent starts and
  added a concurrent-bootstrap regression test.
- Added authenticated login, administrator user management, audit listing, and
  audit-chain verification routes. Protected the existing API and legacy root
  and health routes; `/api/health` and login remain public.
- Added analysis concurrency limiting, request timeout handling, restrictive
  security headers, generic validation/server errors, and explicit CORS
  origins. Docker Compose now uses a persistent security volume.
- Added interactive one-time administrator bootstrap, authenticated phase
  verifier helpers, a secret scan, focused security tests, and `docs/SECURITY.md`.
- Updated `scripts/tasks.py` security reporting and recorded security evidence
  under `docs/security/`.
- No case, export, encrypted-note, or frontend login features were introduced;
  those remain later-phase work.

## Commands run and actual results

| Command | Result |
|---|---|
| `.\tasks.ps1 check` | Exit 0. Windows backend suite: `144 passed, 9 skipped, 1 warning in 191.21s`. |
| Phase verifiers invoked by `check` | Phase 1–5 passed. Phase 2's optional external live-server probe warned that `NIRIKSHAK_VERIFY_TOKEN` was not set; its in-process suite passed. Phase 5 reported all 24 checks passed. |
| Ruff, as part of `check` | `All checks passed!` |
| Mypy, as part of `check` | `Success: no issues found in 94 source files` |
| Bandit, as part of `check` and `.\tasks.ps1 security` | `No issues identified`; zero findings at every severity. |
| pip-audit, as part of both commands | `No known vulnerabilities found, 1 ignored`; the sole ignored advisory, `CVE-2026-137940`, is documented in `docs/DECISIONS.md`. |
| Frontend lint | 0 errors, 2 existing React Hook dependency warnings. |
| Frontend build | Succeeded; Vite reported the existing large-chunk warning. |
| `npm audit --omit=dev --audit-level=high` | `found 0 vulnerabilities`. |
| Docker backend build and seed | Build succeeded; seed reported `synthetic: 5000 transactions, 4915 wallets, 10650 graph nodes`. |
| Docker backend tests | `144 passed, 9 skipped, 1 warning in 260.69s`. |
| `.\tasks.ps1 security` | Exit 0. Secret scan: `Secret scan passed: 241 repository paths inspected.` |
| Docker cleanup | `docker compose stop` completed; a subsequent `docker ps` showed no running containers. |
| Targeted verifier checks | Phase 3 reported all 8 checks passed; Phase 4 reported all 8 checks passed; Phase 5 reported all 24 checks passed. The Phase 5 verifier was rerun with `PYTHONIOENCODING=utf-8` after the default Windows code page failed to print its final emoji. |
| Changed-file typing/lint check | Verifier helper imports resolved; Ruff and mypy passed. The full check subsequently covered all changed Python sources. |

Expected negative-test logging from malformed uploads occurred during Phase 2
verification; it did not fail the verifier. Phase 2 also prints a warning when
the optional separately running Uvicorn probe is not configured.

## Measurements

No new ML quality or scale measurements were made in Phase 8. Test seed data
and verifier metrics are synthetic regression fixtures, not real-public-data
results or operational performance measurements.

## Security status and remaining limits

- Authenticated API boundaries, current database-backed roles, Argon2id,
  short-lived signed tokens, one-time prompted bootstrap, login lockout,
  per-user/source request limits, analysis concurrency cap, and an append-only
  hash-chained audit ledger are implemented and covered by tests.
- Model artifacts continue to be checked against model-card hashes; the
  verified model mount is read-only in Compose. Graph persistence does not use
  pickle. XML remains handled by `defusedxml`; upload and parser protections
  are covered by existing tests.
- The case-access helper is ready for later case routes, but Phase 10 case
  objects and export routes do not exist. Therefore full case-IDOR and export
  injection flows are not yet available to exercise end to end.
- Compose still lacks non-root execution, a read-only root filesystem,
  `cap_drop: ALL`, and `no-new-privileges`; these are Phase 11 work. Case-note
  encryption is deferred until notes exist. Rate limits and the analysis
  semaphore are process-local. The response timeout cannot forcibly stop a
  synchronous worker already running.
- Frontend token/login integration is not part of this phase. Do not expose the
  backend directly to an untrusted network.
- Security scan evidence has one documented pip-audit exception as described
  above; the frontend lint and bundle warnings remain.

## Git state

At report creation, the active branch is `phase/8-auth-security`; the report
and implementation are ready for commit. No Phase 8 merge or
`phase-8-done` tag has been created yet. Merge and tag only after this report
and the implementation are committed with the verified gates still green.
