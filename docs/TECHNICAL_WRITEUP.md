# NIRIKSHAK technical write-up

## Purpose and trust boundary

NIRIKSHAK addresses SIH 26146 (NTRO): analyze Bitcoin transaction metadata
alongside network observations and present a small, explainable set of
investigative leads. The input is investigator-supplied data; the system does
not identify a real-world person. Network correlation is contextual, not
identity evidence. The system does not determine guilt or provide
court-admissibility guarantees.

The current implementation is a local web application: React/TypeScript UI,
FastAPI service, filesystem-backed Parquet/JSON analysis data, DuckDB queries,
and SQLite security/case records. Docker Compose is the reference runtime.
There is no Neo4j, ClickHouse, Kafka, cloud service, or production-ready
offline installation bundle in the core deployment.

## Processing path

```text
CSV / JSON / XML
       |
       v
Upload validation, format detection, SHA-256, streaming parse
       |                         \
       v                          -> rejected rows / quarantine details
Normalized Parquet + optional offline GeoIP enrichment
       |
       +--> DuckDB analytics and transaction/wallet/network tables
       +--> Exact-TXID, time-window, and shared-IP/ASN correlations
       +--> Bounded graph and typed evidence edges
       |
       v
Wallet features -> patterns / clusters -> anomaly and risk signals
       |                                               |
       +------------------ scoring and evidence <------+
                               |
                               v
              Alerts, investigations, cases, dashboard
```

### Ingestion and storage

The upload path accepts CSV, JSON, and XML. XML parsing uses `defusedxml`;
uploads are validated and hashed, and invalid records are reported separately
instead of being silently treated as valid. The canonical record includes
`timestamp`, `src_ip`, `dst_ip`, ports, `txid`, input/output addresses and
amounts, `fee`, `script_type`, and optional `geo_country`/`asn`. Existing
aliases are retained for older input formats.

Normalized analytical data is stored in Parquet; DuckDB is used for
column-oriented queries. The analysis data includes transactions, wallets,
network observations, inputs, outputs, rejected records, and IP enrichment
when available. SQLite stores users, cases, and audit/security records.
Ground-truth labels are kept in backend-side files and are used only by
training/evaluation code; they are not alert evidence or frontend fields.

GeoIP enrichment can use a locally supplied database. Such databases are not
included in Git or downloaded at runtime. A small fallback mapping exists for
synthetic fixtures; it must not be interpreted as authoritative real-world
geolocation.

### Correlation and graph

Correlation prefers exact TXID matches, then configurable as-of time windows,
then shared IP/ASN context. Correlation records retain rule/evidence type and
confidence. Shared infrastructure and high-degree hubs are treated cautiously;
an IP or ASN match does not establish wallet ownership or that a relay directly
observed a transaction.

The graph represents wallet, transaction, and network entities with typed
edges. Traversal and subgraphs are bounded. Persistent graph data uses
non-executable formats rather than Python pickle. Graph edges support
structural and contextual evidence in investigations.

### Features, patterns, and clustering

Wallet features cover transaction/input/output counts and value, graph degree
and counterparties, activity timing, amount behavior, scripts, network
observations, clusters, pattern memberships, and propagated risk. Missing or
non-finite values are handled before scoring.

Detectors return structured evidence for peeling-chain-like behavior,
CoinJoin-like transactions, rapid multi-hop activity, fan-in/fan-out, and
bursts. These are pattern indicators, not labels of intent. Common-input
clustering avoids merging participants through transactions identified as
CoinJoin-like; any change-address link is explicitly inferential.

### Scores and explanations

Anomaly signals include Isolation Forest and a second unsupervised signal.
Risk combines available model/anomaly signals, patterns, and bounded
seed-wallet propagation. The priority score is distinct from confidence and
must not be read as a calibrated probability unless the configured model and
calibration report say so.

When a verified supervised model is available, the backend can use XGBoost
and produce top-feature SHAP contributions for a bounded set of leads.
Without that model, feature-deviation explanations are not SHAP. The default
Compose configuration does not point at a verified model directory, so the
presence of a model-backed score or SHAP output must be checked in the running
configuration rather than assumed.

Alert detail groups evidence into behavioral, structural, and
network/contextual items. Each item distinguishes direct, inferred, and
contextual support where applicable. Evidence sufficiency, blind spots, source
hashes, parser/rule/model versions, and run identifiers provide context. The
sparse-evidence workflow limits graph expansion (up to two hops and 150
nodes), records inspected/useful evidence, offers counterfactual signal
removal, and suggests a next investigative action. Suggestions remain
investigative leads, not proof.

### API, UI, and cases

The API exposes dataset upload/status, analysis, alerts and detail,
investigation expansion, graph/cluster/pattern queries, model reports,
authentication, and cases. OpenAPI documentation is disabled by default.
Authenticated roles gate read/write operations. The dashboard's operational
views use the API; an explicit demo view still contains sample/demo data and
must not be confused with a live dataset.

Case workflows can pin a lead, record notes and decisions, and export a PDF
with a SHA-256 digest. The digest helps detect later changes to the exported
file; it does not make the contents legally admissible. See
[SECURITY.md](SECURITY.md) for controls and residual risks.

## Benchmark design and measured results

### Synthetic-only pipeline evaluation

The synthetic evaluation is generated data with hidden labels available only
to the evaluation code. In `docs/evaluation.md`, the five-seed sparse-profile
comparison reports mean PR-AUC `0.9855` for the full model without expansion.
The same report says expansion had no detectable difference in sparse
Precision@20 across seeds; its pooled PR-AUC difference was `0.0001`
(`[−0.0000, 0.0003]`). These results demonstrate behavior on the generator,
not accuracy on real-world investigations. The generator and evaluation
metrics do not establish that the generated scenarios represent operational
traffic.

### Public-label benchmark track

The real-data adapters are separate from the live wallet-alert pipeline. The
reports below are labeled `real_public`. Neither input dataset contains
IP/port/ASN observations, so these results do not evaluate network correlation.

| Dataset | XGBoost test PR-AUC | Logistic baseline PR-AUC | Trivial PR-AUC | XGBoost recall |
|---|---:|---:|---:|---:|
| Elliptic | 0.7448 | 0.2402 | 0.0650 | 0.7202 |
| BitcoinHeist | 0.0062 | 0.0055 | 0.0049 | 0.0312 |

Elliptic uses later time steps for testing and excludes unknown labels from
training and metrics. Its recall falls from `0.8501` on steps 35–42 to
`0.0178` on steps 43–49, a pronounced late-step collapse. BitcoinHeist's
strict year/address-disjoint test is highly imbalanced; only one labeled
ransomware row appears in its 2018 test slice, so year-specific recall there
is unstable. The label `white` is only the dataset's reference class. Public
labels may be incomplete or biased and say nothing about field performance.

### Synthetic scale measurements

The Phase 7 scale benchmark labels its source `synthetic`; fixed hash labels
measure throughput only and have no classification meaning. With one million
rows, measured container peak was `6371.2 MiB` under an effective Docker
memory limit of `7802.6 MiB`. Measured stage times included ingestion
`3.378 s`, correlation `42.067 s`, and graph build `10.082 s`. For the same
benchmark, p95 endpoint latency was `53.430 ms` for alerts, `107.679 ms` for
alert detail, `298.333 ms` for expansion, and `14.673 ms` for a 150-node
graph subgraph. These figures are from that benchmark environment, not service
level guarantees.

Five million rows were not run. Dense and sparse expansion stress cases are
distinct from general interactive usage; the benchmark does not establish
consistent performance on every dataset or hardware profile.

Sources: [evaluation.md](evaluation.md), [real_data_results.md](real_data_results.md),
and [benchmarks.md](benchmarks.md). The machine-readable public benchmark
outputs and original datasets remain local; no original dataset content is
included here.

## Security and deployment caveats

The application has local authentication, role checks, input validation,
parameterized analytical queries, XML hardening, model-file hash verification,
and audit records. Compose keeps the backend on an internal network and
publishes the UI only on loopback. This is not equivalent to a packet-level
proof that every process has no egress. A new image build or dependency setup
may access registries/package sources; this repository does not yet provide a
verified offline image bundle.

The security report identifies residual risks, including case notes/decisions
stored in plaintext and incomplete container hardening. Do not deploy this
stack as a production or classified environment without reviewing
[SECURITY.md](SECURITY.md), the phase reports, and the remaining packaging work.

## Reproducibility and next phase

Seeds, parser/rule versions, source digests, model cards, and benchmark reports
support reproducibility. Results remain sensitive to input quality, software
versions, and benchmark split choices. Before operational use, prioritize
completed Docker hardening/offline packaging, repeatable real-data evaluation
with licensed local files, and replacing remaining demo-only UI paths with
live API data.
