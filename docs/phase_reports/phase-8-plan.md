# Phase 8 Plan — Auth & Security Hardening

## Scope and implementation plan

- Add a `backend/app/security/` package for SQLite-backed users, Argon2id password verification, bounded login lockout, short-lived JWTs, role dependencies, secret loading, and hash-chained audit events.
- Add `/api/auth/login`, `/api/auth/me`, admin-only user management, and `/api/audit` plus admin-only `/api/audit/verify`. Protect all existing API routes except health and login; keep `/` behind authentication as well. Use read-only access for viewer, analyst/admin analysis and investigation access, and admin-only user/config/model management. Reject malformed, expired, disabled-user, and insufficient-role tokens.
- Use a persistent writable runtime directory for the SQLite security database. Require an externally mounted JWT key in production; permit deterministic in-memory test configuration only in tests. Add a prompted, non-echoing `scripts/create_admin.py` command with no built-in credentials.
- Add per-client login throttling, bounded analysis concurrency, and request timeouts; set restrictive security headers and a self-only CSP without changing CORS allow-list behavior.
- Verify model artifacts against their existing model cards immediately before loading. Add a reusable case ownership/assignment authorization helper for the Phase 10 case API; do not invent case CRUD where none exists. Add formula-injection neutralization helper for future CSV/PDF exports and focused unit tests.
- Document threat model, security controls, residual risks, key setup/rotation, backup/restore, and incident handling in `docs/SECURITY.md`. Extend `.\tasks.ps1 security` to save real Bandit, pip-audit, npm audit, and secrets-scan evidence under `docs/security/`.

## Expected files

- Create: `backend/app/security/` modules; `backend/app/routers/auth.py`, `backend/app/routers/audit.py`; `scripts/create_admin.py`; focused security tests; `docs/SECURITY.md`; security evidence outputs.
- Change: `backend/app/main.py`; `backend/app/routers/*.py` where dependencies and audit events must be applied; `backend/app/ml/realdata/common.py` and model-loading call sites if hash verification needs tightening; Docker Compose/runtime settings; `scripts/tasks.py`; `docs/DECISIONS.md` and `docs/BLOCKERS.md` as evidence requires.
- No datasets, secrets, generated model artifacts, or application features unrelated to Phase 8.

## Tests and gates

- Unit/API tests: Argon2id and login lockout; JWT expiry/signature/role enforcement; all API route auth boundaries; viewer write denial; admin user administration; audit chain verification and tamper detection; key absence/permissions behavior; concurrency and throttling; model hash mismatch; CSV formula neutralization; case ownership/assignment policy; existing generic-error, CORS/docs, SQL/path, and ground-truth protections.
- S17 coverage: query injection, upload/export traversal, XML XXE/entity bomb, malformed/oversized uploads, auth bypass, role escalation, case IDOR policy, rate limiting, audit tamper, label non-leakage, runtime no-network, and secrets scan. Reuse existing parser/loader tests and add only Phase 8 gaps.
- Run the focused security tests, `.\tasks.ps1 security`, then `.\tasks.ps1 check` and the Phase 8 verifier/gates on Windows and inside Docker. Record actual outputs and any environmental/network blocker; do not merge or tag unless every required gate passes.
- Before commit, inspect `git status --short` and staged paths for forbidden data, secrets, caches, generated models, and files over 5 MB. Merge `phase/8-auth-security` into `main` with `--no-ff` and tag only after the green gate.

## Decisions to validate during implementation

- The repository has no case CRUD API yet, so Phase 8 will provide and test reusable ownership/assignment authorization policy rather than pre-empt Phase 10 by creating a partial case system.
- Keep secrets out of the repository and image layers. If Docker secret/mounted-key wiring or the current compose topology cannot satisfy this securely, document the exact blocker rather than silently generating a weak/default production key.
