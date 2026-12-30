# Phase 12 — Documentation and demo

## 1. What changed

- Replaced the aspirational README with verified product scope, Windows/Docker
  setup, data handling, and limitations.
- Added `docs/TECHNICAL_WRITEUP.md`, `docs/DEMO_SCRIPT.md`,
  `docs/JUDGE_QA.md`, and `docs/LIMITATIONS.md`.
- Updated the Phase 12 plan to retain the repository's existing MIT license
  rather than replacing it with a placeholder.
- Removed `frontend/public/vite.svg` after confirming there were no repository
  references.
- No application code, tests, or runtime configuration were changed.

## 2. Commands and actual outcomes

| Command | Actual result |
|---|---|
| `.\tasks.ps1 seed` | `synthetic: 5000 transactions, 4915 wallets, 10650 graph nodes`; generated CSV size was `1661196` bytes. |
| `.\tasks.ps1 check` | Exit code `0`. Windows pytest: `151 passed, 9 skipped, 1 warning in 187.18s`. |
| Phase verifiers invoked by `check` | Phase 1–5 verifier output reported success. Phase 2 deliberately logged the malformed-JSON rejection (`Incomplete JSON transaction array`) while its expected rejection tests passed. |
| Ruff | `All checks passed!` |
| Mypy | `Success: no issues found in 99 source files` |
| Bandit | `No issues identified.`; 10,830 lines scanned. |
| pip-audit | `No known vulnerabilities found, 1 ignored`; the single ignored medium Pillow advisory is documented in `docs/DECISIONS.md`. |
| Frontend lint | `0 errors, 2 React Hook dependency warnings` in `WalletInvestigation.tsx` and `GraphPathInvestigator.tsx`. |
| Frontend build | Succeeded. Vite emitted its existing chunk-size warning; the generated `DemoDashboard` JavaScript chunk was `1,563.90 kB` before gzip. |
| npm audit | `found 0 vulnerabilities` (`--omit=dev`). |
| Docker backend build and test | Backend image built. Docker pytest: `151 passed, 9 skipped, 1 warning in 272.19s`. |
| Docker cleanup | The check ran `docker compose stop`; a subsequent `docker compose ps` showed only the empty table header. |
| Docker UI/API smoke | `GET /login` returned HTTP 200; `/api/health` returned `{"status":"ok","service":"nirikshak-backend","version":"0.1.0"}`. `docker compose down` completed and `docker compose ps` was empty. |
| Documentation checks | `git diff --check` returned no issues. Relative Markdown links in the changed docs resolved. `rg "vite.svg"` returned no references. |

The test warning is the existing Starlette/httpx deprecation warning. The
Pillow audit exception and remaining frontend warnings are not hidden or
changed by this documentation phase.

## 3. Metrics and performance

No new ML evaluation or scale benchmark was run for this documentation phase.
The synthetic seed counts above describe generated fixture size, not model
quality. Measured benchmark results already present in the repository are
summarized, with `synthetic` and `real_public` labels and caveats, in
`docs/TECHNICAL_WRITEUP.md`. No external dataset was read or modified for this
phase.

## 4. Demo validation and unverified steps

Verified the documented seed command, the Compose UI login route, backend
health response, service health, and clean container shutdown. The complete
authenticated browser walkthrough (upload, alert detail, expansion, case, and
PDF download) was not manually performed: no demo administrator was created
for this session. The instructions require the presenter to create one
interactively; do not describe the unperformed browser steps as manually
verified. Backend and integration behavior remains covered by the passing
test suite.

## 5. Security checks

Bandit found no issues and npm audit found no production dependency
vulnerabilities. pip-audit found no unignored known vulnerabilities; one
documented medium Pillow advisory is ignored because no fixed release was
available when recorded. The technical write-up and limitations document
retain the known plaintext case-note/decision and incomplete container
hardening caveats. A fresh image build may use the network; no offline bundle
was produced or claimed.

## 6. Decisions and risks

- Retained the existing MIT `LICENSE`; it was not replaced with a no-rights
  placeholder.
- Removed only the unreferenced Vite starter SVG.
- The default Compose configuration does not configure the verified model
  directory, so the docs do not claim that XGBoost/SHAP is active by default.
- Phase 11 remains explicitly out of scope and was not changed.
- The authenticated UI presentation path remains manually unverified; see
  Section 4.

## 7. Git state at report creation

- Branch: `phase/12-docs-demo`.
- HEAD: `cced794` (`phase-10: cases and provenance`).
- The Phase 12 documentation changes were still uncommitted when this report
  was written; the report itself is intended to be included in the Phase 12
  branch commit. Commit, merge, tag, and push outcomes are recorded in the
  final session summary and Git history.
