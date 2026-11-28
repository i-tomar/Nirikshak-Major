# Phase 2B correlation hardening plan

1. Measure the existing correlation stage alone in Docker using the complete Phase 1 million-row input under the 12 GB limit. Record elapsed time, peak memory and row counts by rule. Measure distinct-wallet distributions and top-percent contributions on the seeded fixture.
2. Use measured distributions to select validated IP and ASN thresholds. Bound shared links and time-window candidates deterministically. Report suppressed counts by rule. Document defaults and graph implications in docs/DECISIONS.md.
3. Add hand-built threshold, cap, ordering, ambiguity, malformed-input, empty-input, deterministic Parquet, leakage, wording and API validation fixtures. Preserve the existing API and verification gates.
4. Repeat identical measurements, record them in docs/benchmarks.md, and run the Windows check and Docker tests offline. Stop project containers and record actual gate results in the phase report. Inspect staging before each commit. Merge locally and tag only after all gates pass.
