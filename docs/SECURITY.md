# Security Model and Operating Notes

## Threat model

### Assets

- Uploaded transaction and network observations, normalized Parquet files, model artifacts, investigative alerts, local accounts, signing key, and audit history.
- User passwords are stored only as Argon2id hashes. JWT signing key material and the SQLite security database live in the runtime security directory, not in the source tree or container image layer.

### Actors and trust boundaries

- Analysts and viewers are authenticated local users. Administrators bootstrap and manage accounts.
- CSV/JSON/XML uploads, URL/query parameters, saved model files, and browser requests are untrusted.
- The FastAPI process, local SQLite database, Docker volumes, and host-provided mounted datasets are separate trust boundaries. The API does not treat IP correlation as identity evidence.
- The reference Compose setup publishes the frontend only on loopback and places backend/frontend on an internal Docker network. Host filesystem and Docker-daemon administrators remain trusted.

### Abuse cases

- Credential guessing, token forgery/replay after role changes, privilege escalation, SQL/path injection, malicious XML, oversized uploads, audit alteration, and tampering with model artifacts.
- A compromised host or Docker administrator can read or replace local volumes and keys. Hash chaining and container controls do not protect against a fully privileged host attacker.

## Implemented controls mapped to AGENTS.md S1-S19

| Requirement | Current implementation / status |
|---|---|
| S1 | SQLite users, Argon2id password hashes, non-echoing `scripts/create_admin.py`, one-time initial-admin bootstrap, 12-character minimum, and five-failure lockout. |
| S2 | HS256 JWTs expire after 15 minutes. All registered API routes except `/api/health` and login require an active account; the legacy `/health` alias and `/` also require a token. Current role is re-read from SQLite. Viewers are read-only; analysts/admins can upload and run analysis; user and audit management is admin-only. |
| S3 | Case reads, writes, pinning, assignments, and exports enforce owner/assignment checks. Unauthorized object lookups return 404; role checks separately restrict writes and exports to analysts/admins. |
| S4 | Existing upload code streams to random temporary paths, caps upload size, checks extension/content type and file signatures, rejects archive signatures, and hashes bytes. Path traversal, upload limits, and content behavior are covered by existing upload tests. |
| S5 | XML parsing uses `defusedxml`; parser tests cover hostile/malformed inputs. |
| S6 | Existing request schemas apply field bounds. New auth write schemas reject unknown fields. Unknown-field policy has not been audited across every legacy write schema. |
| S7 | PDF case exports prefix formula-leading text with `'` and HTML-escape user content before ReportLab rendering. Exported PDF bytes are SHA-256 hashed and streamed; there is no CSV export route. React renders case text as text and does not use `dangerouslySetInnerHTML`. |
| S8 | Model loaders check SHA-256 against model cards before `joblib.load`. The verified Phase 3B model directory is mounted read-only in Compose. Some training/evaluation directories remain writable; they are not the API's verified model mount. Graph persistence uses GraphML/Parquet, not pickle. |
| S9 | JWT key is generated on first use in the configured security directory (default: `~/.nirikshak/security`) and never embedded in the image. Compose uses a named `security` volume. The security scanner is implemented and its latest results are saved by `.\tasks.ps1 security`; `.env.example` is a template, not a credential. |
| S10 | SQLite stores users, audit records, and case data in the runtime security directory. Directory/database permissions are best-effort on Windows and effective in the Linux container. Case notes and decisions are plaintext; optional Fernet field-level encryption and key rotation remain unimplemented. PDF exports are streamed rather than saved to disk. |
| S11 | Login success/failure, upload, analysis start/completion, user management, case listing/detail access, case mutations, and exports append metadata-only events to the SHA-256 chain. Case snapshots, notes, decisions, lead snapshots, export records, and audit rows have SQLite update/delete protections where applicable. Admin-only `/api/audit/verify` detects altered, missing, or reordered audit rows. A host-level database administrator can bypass SQLite triggers, but snapshot digests detect changed stored snapshot content. |
| S12 | CORS uses an explicit configured origin allow-list. Responses include CSP, `X-Content-Type-Options`, frame, referrer, and permissions policies. TLS is left to a local reverse proxy and HSTS is not set by the app. |
| S13 | Login failures are throttled by hashed client address and account lockout; uploads/benchmark loads are limited to ten per user/source per minute; analysis runs are limited to three per user/source per minute and capped at one process-local concurrent run. Requests have a configurable 300-second response timeout (bounded to 1-900 seconds). Multi-worker shared concurrency limits are not implemented. |
| S14 | Compose has a healthcheck, 12 GiB memory limit, internal backend network, and loopback-only published web port. Non-root execution, read-only root filesystem, `cap_drop: ALL`, and `no-new-privileges` are not yet configured; they remain Phase 11 work. |
| S15 | Runtime dependencies are pinned and `package-lock.json` is present. The security task captures Bandit, pip-audit, npm audit, and the repository secret-scan outputs under `docs/security/`. Semgrep is not included in the offline task. The documented unfixed Pillow advisory remains an explicit pip-audit exception in `docs/DECISIONS.md`. |
| S16 | OpenAPI/docs are disabled by default. When explicitly enabled, the exposed schema/docs endpoints require an administrator. FastAPI debug mode is not enabled. |
| S17 | Security tests cover authentication boundaries, role denial, one-time bootstrap, lockout/rate limiting, tamper detection, case IDOR/role checks, immutable snapshots, formula and markup handling, deterministic hashed PDF export, and mocked outbound socket access. Existing tests cover SQL/path injection, upload validation, and XML defenses. Runtime no-network coverage is limited to tested requests and is not a packet-level proof. |
| S18 | This document provides the threat model, requirements mapping, residual risks, key operations, backup/restore notes, and incident response guidance. |
| S19 | The signing key and SQLite database are stored on a named Docker volume rather than an image layer. Windows permission changes are best-effort; container filesystem controls are authoritative. Docker root-filesystem and capability controls listed under S14 remain outstanding. |

## Key setup, rotation, and backups

- The first token signing or verification creates a random 48-byte key at `NIRIKSHAK_JWT_KEY_FILE`, or `<NIRIKSHAK_SECURITY_DIR>/jwt.key`; the default security directory is outside the repository. Docker Compose mounts a persistent named `security` volume at `/app/security`.
- Protect the volume or mounted key file as a secret. Do not copy it into source control, build context, logs, or an image. Restrict access to the Docker host and its backups.
- To rotate the signing key, stop the service, back up the security volume, replace `jwt.key` with a new random key of at least 32 bytes, then restart. This invalidates every existing bearer token; users sign in again. There is no multi-key overlap/zero-downtime rotation endpoint.
- Back up the entire security volume (SQLite database plus signing key) using a SQLite-consistent backup or while the service is stopped. Restore the database and matching key together. Restoring only one can invalidate tokens or make audit history unavailable. Test restores on an isolated local volume.
- `scripts/create_admin.py` prompts interactively and writes no password to command history. Run it from `backend` for native Python, or in the backend container with the `security` volume attached.

## Audit and incident handling

- Review `/api/audit` and verify `/api/audit/verify` as an administrator. Entries intentionally contain event metadata, identifiers, and hashes only; never add passwords, tokens, or uploaded payloads.
- On suspected credential compromise, disable the account, reset its password, rotate the JWT key to revoke all tokens, preserve a copy of the security volume, and verify the audit chain before restoring service.
- On suspected dataset/model tampering, preserve the affected files and model cards, compare SHA-256 values, and rerun analysis only from validated input and read-only verified model mounts.
- Record the incident, timestamps, affected artifacts, containment, recovery, and follow-up changes without publishing sensitive dataset contents.

## Residual risks

- Anyone with host/Docker-daemon control can access or replace the security volume and data; SQLite triggers are not a defense against that administrator.
- Case notes and decisions are stored unencrypted in the local security database. Hosts and Docker administrators remain trusted; use a protected storage volume and backups. No user self-service password change exists.
- The app-level timeout returns a bounded response but cannot forcibly stop a synchronous worker thread already executing. The single analysis slot prevents a second analysis from starting in that process.
- Login and analysis limits are process-local or local-database controls; they are not a distributed rate limiter for multiple workers. Only direct client IPs are trusted; forwarded proxy headers are not used.
- Docker privilege hardening and frontend token/session integration remain incomplete. Do not expose the backend directly to an untrusted network.
