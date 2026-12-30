# Phase 12 plan — Docs and demo

## Files to create or change

- Rewrite `README.md` to reflect checked-in implementation and actual runtime
  requirements, clearly separating working features from roadmap.
- Create `docs/TECHNICAL_WRITEUP.md`, `docs/DEMO_SCRIPT.md`,
  `docs/JUDGE_QA.md`, and `docs/LIMITATIONS.md`.
- Retain the existing MIT `LICENSE`; do not replace a real license with a
  placeholder. Describe the checked-in license as-is.
- Remove only assets proven unused by repository references and builds; keep
  anything referenced by the app or required by existing tests.
- Create `docs/phase_reports/phase-12.md` with actual gate output and final Git
  state.

## Tests and verification

- No application, test, or configuration behavior is in scope. Add no code
  tests unless inspection reveals a documentation-specific check already used
  by the repository.
- Validate every documented command against `tasks.ps1`, `Makefile`,
  `scripts/tasks.py`, and the Compose configuration.
- Follow `docs/DEMO_SCRIPT.md` using the available Windows/Docker workflow and
  record any step that cannot be exercised as unverified or blocked.
- Run `.\tasks.ps1 check` and capture actual Windows and Docker outputs; verify
  Docker cleanup afterward.
- Review changed documentation for unsupported product, security, licensing,
  performance, and model claims; preserve explicit uncertainty and limitations.
- Before commit, inspect `git status --short`, staged paths, and sizes to ensure
  no datasets, generated artifacts, secrets, caches, virtual environments, or
  files over 5 MB are staged.

## Phase gate

The gate is satisfied only if a teammate can follow the demo script without
unstated setup assumptions, the documentation describes the repository as
implemented rather than aspirational, all configured checks pass, and the
phase report records actual results. If Docker/network/tooling prevents a
required gate, document the exact blocker and do not merge or tag.
