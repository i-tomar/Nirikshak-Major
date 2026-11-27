# Phase 3A plan — features, entity clustering and patterns

Branch `phase/3a-features-patterns` starts from clean Phase 2 `main`.

1. Preserve the existing 24 feature names, KMeans behavioral outputs, analysis APIs and legacy verifiers. Add measured wallet features with DuckDB/Polars, all finite, and document definitions and label isolation in `docs/features.md`.
2. Add deterministic common-input union-find clusters excluding CoinJoin-like transactions. Keep inferred change links and fixed-seed similar-entity suggestions separate from asserted common-input links. Publish profiles and assignments without replacing legacy behavioral columns.
3. Add configurable, structured peeling, CoinJoin, multihop, fan-in, fan-out and burst detectors. Publish pattern membership to feature/lead outputs and a bounded, validated `/api/patterns` endpoint. Keep labels and scenario names out of API data.
4. Add hand-built positive and negative fixtures, synthetic detector recall measured only in a test or evaluation script, determinism and input safety tests. Do not edit or weaken existing tests.
5. Benchmark features, clustering and detectors on a full 1M-row dataset inside the 12 GB Docker limit. Record measured time and peak RAM in `docs/benchmarks.md`; fail honestly if the stage exceeds resources.
6. Run focused tests, `\.\tasks.ps1 check`, seeded integration, API and Docker gates. Record actual output and remaining limits in `phase-3a.md` and decisions in `DECISIONS.md`. Check staged paths and sizes before every commit. Merge and tag only if green; do not push.
