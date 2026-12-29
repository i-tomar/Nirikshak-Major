# Phase 10 — Cases and provenance

## Result

Phase 10 implementation passed the Windows and Docker check gate and the
dedicated security task. Work is on `phase/10-cases-provenance`. The
implementation commit is `95b7c2f` (`phase-10: cases and provenance`); this
report is the follow-up commit. Merge and `phase-10-done` tag are pending.
Phase 11 packaging was not started.

## What was built

- Added authenticated case list/create/detail/update/archive routes, assignment
  management, immutable lead pinning, append-only notes and decisions, and
  bounded PDF export in `backend/app/routers/cases.py`.
- Added strict request/response models in `backend/app/schemas/cases.py` and
  registered the case router and PDF digest headers in `backend/app/main.py`.
- Extended the SQLite security store with cases, assignments, pinned alert
  snapshots, notes, decisions, export digests, indexes, immutable/append-only
  triggers, and best-effort database-file permissions in
  `backend/app/security/storage.py`.
- Case provenance comes from a saved alert, not caller-supplied values. The
  first lead is pinned transactionally on case creation; additional leads must
  match the immutable dataset/parser/model/rule/run/source snapshot. Stored
  case and lead snapshots are SHA-256 verified when read.
- PDF exports render escaped, formula-neutralized text, include the required
  “investigative lead — not proof” wording and provenance, and are streamed
  without persisting the document. The database and response headers carry the
  PDF SHA-256. An invariant ReportLab canvas makes repeated exports of
  unchanged case content byte-for-byte identical.
- Added case API types and a live dashboard workflow for create, list, detail,
  edit/archive, pin, note, decision, and PDF download in
  `frontend/src/lib/api.ts` and `frontend/src/pages/LiveDashboard.tsx`.
- Added end-to-end TestClient coverage for owner/assignment scope, viewer
  read-only rules, SQL-like IDs, provenance consistency, append-only storage,
  audit events, formula/markup handling, PDF digest, and deterministic export
  in `backend/tests/test_phase10_cases.py`. Added `/api/cases` to the auth
  boundary test in `backend/tests/test_phase8_security.py`.
- Updated `docs/SECURITY.md`, `docs/DECISIONS.md`, and saved Bandit and secret
  scan results under `docs/security/`.

## Commands run and actual results

| Command | Actual result |
|---|---|
| `.\tasks.ps1 check` | Exit 0. Windows: `151 passed, 9 skipped, 1 warning in 187.85s`. Docker: `151 passed, 9 skipped, 1 warning in 271.12s`. |
| Phase verifiers invoked by `check` | Phase 1 successful; Phase 2 implementation and TestClient suite successful; Phase 3 all 8 checks passed; Phase 4 all 8 checks passed; Phase 5 all 24 checks passed. |
| Ruff | `All checks passed!` |
| Mypy | `Success: no issues found in 99 source files`. |
| Bandit (`check` and `.\tasks.ps1 security`) | `No issues identified.`; final scan covered 10,830 lines, with High 0 and no `#nosec` suppressions. |
| pip-audit | `No known vulnerabilities found, 1 ignored`; the one exception is the documented unfixed Pillow advisory `CVE-2026-137940`. |
| Frontend lint | 0 errors and 2 pre-existing React Hook dependency warnings in `WalletInvestigation.tsx` and `GraphPathInvestigator.tsx`. |
| Frontend build | Succeeded: `✓ built in 6.22s`. Vite still reports the existing large demo bundle. |
| `npm audit --omit=dev --audit-level=high` | `found 0 vulnerabilities`. |
| `.\tasks.ps1 security` secret scan | `Secret scan passed: 255 repository paths inspected.` |
| Focused case/auth tests | `16 passed, 1 warning in 2.86s`. |
| `git diff --check` | Passed. |
| Docker cleanup | `docker ps` showed only the table header; no containers remained running. |

The test warning is the existing Starlette `TestClient`/httpx deprecation
warning. Negative ingestion verification logs an expected malformed-JSON
exception while reporting its rejection as successful.

## Measurements and data source

No new ML-performance, real-public-data, throughput, latency, or peak-memory
measurement was made in Phase 10. Case tests use a mocked alert detail labelled
`synthetic`; they verify storage, access policy, provenance, and export behavior,
not model quality. Repeated PDF output was compared byte-for-byte and its
SHA-256 was checked against the response header and saved export record.

## Security status and remaining limitations

- Case object reads and writes enforce owner/assignment checks; role checks
  leave viewers read-only. Lists, detail reads, mutations, and exports append
  metadata-only audit events. Notes, decisions, pinned snapshots, export
  digests, and audit entries are append-only at the SQLite layer where
  appropriate.
- The database file and parent directory request restrictive permissions;
  Windows may ignore `chmod`. Notes and decisions remain plaintext: optional
  field-level Fernet encryption is not implemented. Host/Docker administrators
  remain inside the local trust boundary.
- Case export is streamed and hashed but is not a digital signature or a
  claim of legal admissibility. A later note/decision changes the next PDF
  content; unchanged case state regenerates identically from saved snapshots.
- Assignment management is available through the API, but the live case view
  does not yet include a user-assignment control. No automated browser smoke
  test was added; frontend lint/build passed.
- Docker hardening/offline packaging remain Phase 11 and were intentionally
  untouched.
- No open Phase 10 blocker remains. The documented Pillow advisory and existing
  frontend warnings remain visible; neither was suppressed or reclassified.

## Decisions

Case creation must pin a saved lead so provenance is not inferred from an
active-dataset manifest. Additional leads from other runs are rejected.
`DELETE` archives rather than physically erases a case so audit history and
immutable evidence remain available. Decisions are retained for later
evaluation only and are not read by training or analysis. PDF files are
generated in memory, while their hashes remain in SQLite. These choices and
the plaintext-at-rest limitation are recorded in `docs/DECISIONS.md` and
`docs/SECURITY.md`.

## Git state

At report creation: branch `phase/10-cases-provenance`; implementation commit
`95b7c2f`; report commit, merge, and `phase-10-done` tag pending. No push has
been made. The working tree will be checked before the report commit.
