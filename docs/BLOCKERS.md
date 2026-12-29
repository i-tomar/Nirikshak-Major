# Blockers

No open Phase 0 blockers after the full Windows and Docker check on 27 November 2026.

## Phase 7 evaluation — passed 30 December 2026

The final `.\tasks.ps1 evaluate` and `.\tasks.ps1 check` completed successfully after starting Docker Desktop, correcting root-scoped Ruff imports, removing the large-graph SQL construction warning, and fixing the frontend lockfile advisory. The check reports 140 passing tests on Windows and 140 in Docker. The medium Pillow CVE with no published fix is narrowly documented in `docs/DECISIONS.md` and is the only pip-audit exception. There are no open Phase 7 blockers.

## Phase 2B gate blocked on offline security database and image rebuild

29 November 2026. `.\tasks.ps1 check` reached the audit and Docker steps. Windows pytest passed 91 tests, verifiers 1–5 passed, Ruff and mypy passed, Bandit reported High 0, frontend lint reported 0 errors and 2 existing warnings, frontend build succeeded, and `npm audit --omit=dev` reported 0 vulnerabilities. `pip-audit` exited 1 while requesting `https://pypi.org/pypi/annotated-doc/0.0.7/json`, with `ProxyError` against the deliberately blocked local proxy. No outbound call completed. The same check then lost the Docker Desktop engine. After Docker Desktop was restarted, `docker compose build backend` exited 1 at the uncached Dockerfile `apt-get update` step because `deb.debian.org` could not resolve with build networking disabled. An isolated, offline run in the cached backend image with the changed app, config and tests mounted read-only and a newly seeded data volume passed `91 passed, 1 warning in 23.78s`. This verifies Linux test behavior but does not meet the required fresh image build or check exit 0. The branch remains unmerged and untagged.

This describes the gate state at the time of that attempt. The later repository history contains the `phase-2b-done` tag; this paragraph is retained as a historical blocker record, not a current Phase 2B status.
