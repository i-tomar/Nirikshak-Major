# Phase 9 Plan — Frontend on live data

## Scope

Build the authenticated live frontend described in `docs/PHASES.md` while
keeping the existing demonstration experience opt-in and visibly labelled.
Do not begin Phase 10 or Phase 12 before Phase 9 is green, and do not touch
Phase 11 packaging work.

## Files and changes

- Add an in-memory authentication context and login page; update
  `frontend/src/App.tsx` and `frontend/src/lib/api.ts` so protected routes use
  `/api/auth/login` and `/api/auth/me`, tokens are never persisted in browser
  storage, and unauthenticated sessions return to login.
- Preserve the current demo dashboard as a demo-only module selected only by
  `VITE_DEMO_MODE=true`; show an explicit demo banner. Make live mode the
  default and ensure it has no demo data fallbacks.
- Replace the live `Dashboard.tsx` with modular views for live overview,
  investigation, alerts/detail, graph, clusters/patterns, datasets, and model
  analytics. Reuse typed API contracts and show loading, empty, and error
  states rather than fabricated values.
- Convert dataset import to the authenticated upload API and show the actual
  validation/quarantine response. Add typed API methods for patterns,
  clusters, real-data reports, analysis, and alert pagination/filtering.
- Add the Phase 9 minimum API support required by the UI: stable alert
  pagination and supported risk/pattern filters. Update backend schemas/routes
  and add regression tests without changing existing defaults.
- Add Cytoscape for bounded live link analysis while retaining the existing 3D
  visualization as an opt-in/demo secondary view. Remove all
  `dangerouslySetInnerHTML` usage and ensure every displayed metric is
  source-labelled.

## Tests and gate evidence

- Add focused backend tests for alert offsets, filters, and response counts.
- Run `.\tasks.ps1 check` (Windows and Docker suites, phase verifiers, Ruff,
  mypy, Bandit, pip-audit, frontend lint/build/audit).
- Run `.\tasks.ps1 security` and retain current scan outputs.
- Run a fresh-dataset UI smoke test through login, upload/result rendering,
  alert detail, graph browsing, and cluster/pattern/model empty or populated
  states. Verify the default build has no demo-mode banner/data and that
  `VITE_DEMO_MODE=true` visibly identifies the demo.
- Search frontend source for `dangerouslySetInnerHTML` and persistent token
  storage; verify `git ls-files backend/data/external` remains empty.

## Out of scope

Do not implement cases, notes, exports, or provenance snapshots (Phase 10);
Docker hardening/offline installer work (Phase 11); or project write-up/demo
documents (Phase 12). Do not remove existing demo assets unless the live build
can run with them absent and demo mode remains explicitly opt-in.
