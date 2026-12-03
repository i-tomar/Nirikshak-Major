# Phase 1 ingestion benchmark

Measured on 27 November 2026 with `backend/scripts/benchmark_ingest.py`. The script writes source rows sequentially, then calls `ingest_file` and verifies exact valid/rejected counts. It reports elapsed ingestion time separately from generation time. Peak memory is the operating system's peak working set for the Python process on Windows and `ru_maxrss` peak RSS on Linux. The peak covers generation plus ingestion; source generation itself holds one row at a time. Each case uses a temporary source and output directory, which is removed after the run. `docker compose` sets the backend limit to 12 GB. Output tables contain transactions, wallets, network observations, input and output edges, rejected rows and IP enrichment. The benchmark used supplied synthetic geo/ASN for 250 IPs and offline MMDB for one destination IP.

| Runtime | Rows | Format | Source bytes | Generation s | Ingestion s | Peak process MiB | Valid | Rejected |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Windows | 100,000 | CSV | 20,534,722 | 1.408 | 7.398 | 324.9 | 100,000 | 0 |
| Windows | 100,000 | JSON array | 38,134,627 | 0.803 | 25.163 | 318.7 | 100,000 | 0 |
| Windows | 100,000 | XML | 57,334,609 | 1.078 | 25.881 | 323.9 | 100,000 | 0 |
| Windows | 1,000,000 | CSV | 205,345,942 | 54.853 | 5.810 | 1,925.3 | 1,000,000 | 0 |
| Windows | 1,000,000 | JSON array | 381,345,847 | 8.193 | 192.351 | 1,914.2 | 1,000,000 | 0 |
| Windows | 1,000,000 | XML | 573,345,829 | 36.956 | 178.274 | 2,054.6 | 1,000,000 | 0 |
| Docker Linux, 12 GB limit | 100,000 | CSV | 20,534,722 | 1.181 | 5.235 | 543.7 | 100,000 | 0 |
| Docker Linux, 12 GB limit | 100,000 | JSON array | 38,134,627 | 0.692 | 6.971 | 649.4 | 100,000 | 0 |
| Docker Linux, 12 GB limit | 100,000 | XML | 57,334,609 | 0.798 | 9.880 | 571.7 | 100,000 | 0 |
| Docker Linux, 12 GB limit | 1,000,000 | CSV | 205,345,942 | 11.755 | 8.615 | 2,252.7 | 1,000,000 | 0 |
| Docker Linux, 12 GB limit | 1,000,000 | JSON array | 381,345,847 | 7.302 | 43.415 | 2,377.4 | 1,000,000 | 0 |
| Docker Linux, 12 GB limit | 1,000,000 | XML | 573,345,829 | 9.052 | 40.249 | 2,205.1 | 1,000,000 | 0 |

Five million rows were not run. The measured one million row case was below the configured 12 GB container memory limit for each format. This measures the data ingestion path, not the subsequent graph or ML analysis runtime.

## Phase 3A full-stage benchmark

Measured on 28 November 2026 with `docker compose run --rm backend python scripts/benchmark_phase3a.py --rows 1000000` using the 1M-row CSV generator. The script verified exactly 1,000,000 valid transactions, 200,000 wallets, 200,000 common-input entity clusters, six behavioral groups and zero pattern candidates in this deliberately regular workload. The core scans, entity clustering and KMeans fit used all rows; the pre-existing silhouette diagnostic samples at most 2,000 wallets and is not used to fit clusters. All stages completed under the configured 12 GiB container limit. Linux `ru_maxrss` recorded the **whole process peak of 6,339.6 MiB**, including source generation and ingestion; its per-stage readings are cumulative upper bounds, not independent stage peaks.

| Stage | Elapsed seconds | Cumulative process peak MiB |
| --- | ---: | ---: |
| Ingestion, including correlation | 60.134 | 6,339.6 |
| Six pattern detectors | 2.812 | 6,339.6 |
| Common-input entity clustering | 1.159 | 6,339.6 |
| Extended wallet features | 2.057 | 6,339.6 |
| Existing behavioral KMeans clustering | 2.430 | 6,339.6 |

The 1M-row workload has one input and one output per transaction and repeated source wallets; it tests complete scans and clustering at scale, but yields no positive patterns. Positive detector recall is measured separately against a 1,000-row seeded profile in backend tests. An attempted second Docker run with additional high-frequency RSS sampling did not finish after 14 minutes despite no OOM event, so it was stopped and is not used as a timing result. The first complete run above is the benchmark evidence; independent per-stage peak RAM remains unmeasured.

## Phase 2B isolated correlation benchmark

Measured 29 November 2026 in fresh offline Docker containers with a 12 GiB memory and swap limit. The same complete Phase 1 CSV generator produced 1,000,000 valid rows and zero rejected rows. Correlation alone was timed after normalization. Linux `ru_maxrss` measures process peak, while cgroup `memory.peak` includes the container. The baseline came from the cached Phase 3A image. The hardened run mounted the changed application and config read-only. No row sampling was used.

| Version | TXID | Shared IP | Shared ASN | First relay | Total | Correlation s | Process peak MiB | Container peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Phase 2 baseline | 6,000,000 | 4,000,000 | 2,000,000 | 2,000,000 | 14,000,000 | 84.942 | 6,587.4 | 7,257.3 |
| Phase 2B | 6,000,000 | 0 | 0 | 2,000,000 | 8,000,000 | 45.508 | 6,102.9 | 6,156.9 |

All 250 source IPs and the destination IP, plus the fixture ASN, exceeded the chosen hub thresholds, so this fixture emitted no shared infrastructure spokes. Its run summary records 4,000,000 suppressed shared IP rows and 2,000,000 suppressed shared ASN rows. The exact TXID and first relay evidence remains present. The measured 6,156.9 MiB container peak is below the 12 GiB limit.

The 5,000-transaction seeded fixture has 710 IPs and 16 ASNs. Distinct-wallet counts per IP have max 99, nearest-rank p99 85 and median 41. Per ASN they have max 1,114, nearest-rank p99 1,114 and median 845. The top 1% means the highest eight IPs and highest one ASN, rounding group counts upward. Before hardening they produced 737 of 28,660 shared IP rows (2.57%) and 1,479 of 14,330 shared ASN rows (10.32%). After hardening they produced 32 of 18,994 shared IP rows (0.17%) and 0 of 254 shared ASN rows (0%). Total seeded output fell from 100,310 to 76,568 rows. Baseline and hardened isolated runs took 0.329 and 0.512 seconds respectively, with process peaks of 400.2 and 267.4 MiB. The seeded metrics were computed from the saved normalized fixture and correlation Parquet, with all groups retained in the denominator.

## Phase 3B model throughput benchmark

Measured 30 November 2026 with `docker run --rm --network none --memory 12g --memory-swap 12g ... python scripts/benchmark_phase3b.py` against the complete 1,000,000-row Phase 1 CSV generator. The benchmark verified 1,000,000 valid normalized transactions and 200,000 wallets. A fresh child process measured model preparation, training and scoring so its reported process peak excludes source generation and ingestion. The fixture has no ground truth, so benchmark labels were generated from a fixed SHA-256 wallet hash solely to exercise the same XGBoost training path. Its classification metrics are not used as evaluation results. The trainer selected 31 timing-safe feature columns from the Phase 3A table. Preparation, including pattern detection, entity clustering and feature extraction, took 18.102 s. XGBoost fitting, validation calibration and model serialization took 3.563 s. Baseline Isolation Forest fitting, verified supervised scoring, bounded propagation from one training-slice seed and combined priority scoring took 5.810 s. Child-process peak RSS was 6,265.1 MiB under the 12 GiB Docker limit. This peak is cumulative for preparation, training and scoring; independent stage peaks were not measured.

On the seeded 5,000-row synthetic fixture, `python scripts/train_phase3b.py` generated 4,915 wallet features. The held-out test PR-AUC was 0.9842437 and ROC-AUC was 0.9997033. Ten fixed shuffled-label controls (both training and calibration labels permuted, test labels retained) averaged PR-AUC 0.0449020 and ROC-AUC 0.5285982. Test prevalence was 51/1,538, or 0.03316, so shuffled PR-AUC was close to the class-prevalence baseline. Those values are specific to the synthetic fixture and its chronological entity split. Preparation took 2.293 s, XGBoost training 0.416 s, the 24-feature Isolation Forest baseline 0.782 s, ten shuffled-label fits 3.910 s, and full analysis with scoring 5.245 s. Whole-process peak working set was 518.3 MiB. The two detectors agreed on 92.1465% of wallets; each flagged 246 outliers. Their per-wallet agreement and percentiles are saved in `wallet_anomalies.parquet`, and the aggregate is in `anomaly_summary.json`.

## Phase 4 complete real-data evaluation benchmark

Measured 1 December 2026 with `docker run --rm --network none --memory 12g --memory-swap 12g` and `backend/data/external` mounted at `/app/data/external:ro`. The image excluded `data/` and `models/` from its build context. `python scripts/external/real_eval.py --no-docs` scanned the full 689,683,771-byte Elliptic features CSV and the full 235,882,597-byte BitcoinHeist CSV. Elliptic materialized only its 46,564 labeled rows after lazy projection and filtering. BitcoinHeist streamed bounded DuckDB chunks and retained model arrays after an address-year overlap guard. No source rows were sampled for fitting or metrics; SHAP was intentionally bounded to 256 test rows.

| Dataset stage | Source rows | Held-out labeled rows | Elapsed seconds | Cumulative process peak MiB |
| --- | ---: | ---: | ---: | ---: |
| Elliptic | 203,769 | 16,670 | 14.627 | 1,215.4 |
| BitcoinHeist | 2,916,697 | 691,733 | 21.482 | 1,629.3 |

The peak uses Linux `ru_maxrss` for the one complete process and is cumulative, so the second value is the measured process peak for the full two-dataset run, not BitcoinHeist's independent peak. The run finished under the configured 12 GiB container limit with networking disabled. A Windows `.\tasks.ps1 real-eval` run also completed and regenerated both separate JSON reports and `docs/real_data_results.md`; its timings vary with filesystem cache and are not used as the Docker benchmark.

## Phase 5 bounded explanation benchmark

Measured 3 December 2026 in an offline Docker container using `docker run --rm --network none --memory 12g --memory-swap 12g -v phase5-benchmark-data:/app/data nirikshak-backend:latest python scripts/benchmark_phase3b.py --with-explanations`. The unchanged Phase 1 generator wrote and ingested **1,000,000 complete source transactions**, yielding **200,000 wallets**. The fixture has no ground-truth labels, so fixed hash-derived labels exercised Phase 3B training throughput only; no classification quality metric is inferred from them. The preparation/training/scoring process peaked at **6,272.3 MiB**.

A fresh child process then read the full feature and lead tables, verified the Phase 3B model and input hashes, selected exactly the highest **K=2,000** wallet priorities, computed Tree SHAP with its declared 32-row fixed-seed background and eight stored signed contributions per alert, and built transaction-backed evidence, sufficiency, blind spots and provenance. It wrote **2,000 explanation rows** and measured **3.303 s** elapsed, **2,354.9 MiB** peak process RSS, and **31** aggregate SHAP importance features. The peak is isolated to this child process, while its timing includes loading source tables and writing the explanation Parquet. The 32-row SHAP background is an explicit explanation bound; no source transactions or wallets were sampled for preparation, training, scoring or top-K selection. The run exited 0 under the configured 12 GiB container limit and used no network.

## Phase 6 sparse expansion and counterfactual benchmark

Measured 3 December 2026 with `docker run --rm --network none --memory 12g --memory-swap 12g -v phase6-benchmark-data:/app/data nirikshak-backend:latest python scripts/benchmark_phase3b.py --with-sparse`. The streaming Phase 1 scale writer produced all **1,000,000** transactions. For this explicitly sparse scale profile, the first 1,000 transactions received unique source and target wallets; the remaining 999,000 rows kept the Phase 1 scale mapping. This yielded **202,000** wallets and at least 2,000 one-transaction wallets. The whole dataset was ingested, prepared, trained and scored; no transaction row was sampled. The source writer held one transaction at a time. Preparation took **8.871 s**, fitting **1.620 s**, scoring **2.397 s**, and the parent process peaked at **6,232.7 MiB**.

An isolated child process selected the first 1,000 sparse wallet IDs in lexical order, scanned the saved typed edge table for their one- and two-hop candidates, constructed a bounded adjacency index, then ran expansion and the configured top-three counterfactual for every selected wallet. It inspected **1,000 nodes**, computed **1,000 single-edge removals**, and took **0.261 s total**, or **0.000261 s per wallet**, with **2,346.3 MiB peak process RSS**. The measured time includes loading leads, candidate edge scans, index construction, expansion and counterfactuals. The unique-wallet slice gives each selected wallet one direct neighbour, so this measurement tests the sparse one-link case, not a dense two-hop graph. Hub and budget behaviour are separately exercised by known-answer fixtures. The run exited 0 below the configured 12 GiB Docker limit with networking disabled.
