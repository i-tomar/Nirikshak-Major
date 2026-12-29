# Phase 10 Plan — Cases and provenance

## Scope

Implement local case management for investigative leads: owned/assigned cases,
pinned lead snapshots, analyst notes and decisions, immutable provenance, and
hashed PDF export. Keep the existing authenticated role model and append-only
audit ledger. Do not start Phase 11 packaging work.

## Files and changes

- Inspect and reuse the Phase 8 SQLite connection, case-access policy, audit
  append helpers, neutralization helpers, current dataset manifest, analysis
  summary/model card, and PDF dependency before adding abstractions.
- Add typed case and case-item schemas plus a cases router; register routes in
  `backend/app/main.py`. Enforce analyst/admin writes, viewer read-only access,
  and owner/assignment checks on every case object.
- Store case metadata, assigned users, pinned lead snapshots, notes, and
  decisions in the existing local SQLite security store. Snapshot the dataset
  hash, parser/model/rule versions, run ID and timestamp at case creation;
  never mutate that snapshot when notes or decisions change.
- Export a bounded PDF from stored case/snapshot content, escape user text,
  include the exact “investigative lead — not proof” wording, calculate and
  persist/return the SHA-256 digest, and append an audit event without logging
  tokens, notes, or payloads.
- Extend the typed frontend API and live dashboard with case create/list/detail,
  pin/annotate/decision, and export interactions only if the existing
  dashboard structure supports them without duplicating backend policy.
- Add focused tests for role boundaries, IDOR across owners/assignments,
  snapshot immutability and deterministic regeneration, note/decision updates,
  PDF wording/hash, formula and markup injection, audit events, and missing
  or malformed lead inputs.

## Gate evidence

- Run focused case/security tests and frontend lint/build while iterating.
- Run `.\tasks.ps1 check` and `.\tasks.ps1 security` after implementation;
  require Windows and Docker backend suites, verifiers, static checks, supply
  chain checks, frontend checks, and secrets scan to pass.
- Exercise the TestClient flow: create case → pin a lead → annotate/decide →
  export PDF → verify its SHA-256 and immutable source snapshot; repeat the
  backend tests inside Docker through the standard check target.
- Confirm unauthorized users cannot read or mutate another user's case,
  existing endpoints remain green, generated exports/database files remain
  outside git, and Docker containers stop after checks.

## Out of scope

Do not change Docker packaging, offline installers, image hardening, or
operations instructions (Phase 11). Do not train or silently retrain models
from case decisions; decisions are retained only as future evaluation labels.
