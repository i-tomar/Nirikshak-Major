# Phase 7 Docker scale benchmark

Data source: `synthetic`. Network was disabled. The source contains all rows; fixed hash labels exercise model throughput only and have no classification meaning.

Process memory is the measured cumulative peak at the end of each stage; container peak is the high-water mark across the isolated build and API processes.

Configured cgroup limit: 12 GiB. Measured effective Docker memory limit: 7802.6 MiB.

| Rows | Stage | Seconds | Cumulative process peak MiB |
| ---: | --- | ---: | ---: |
| 100000 | clustering | 0.268 | 1215.2 |
| 100000 | correlation | 3.343 | 1215.2 |
| 100000 | explanation_and_evidence_top_k | 1.961 | 1457.5 |
| 100000 | features | 0.741 | 1345.0 |
| 100000 | graph_build | 20.678 | 3487.4 |
| 100000 | ingest | 1.229 | 735.8 |
| 100000 | patterns | 0.734 | 1215.2 |
| 100000 | publication_and_behavioral_groups | 2.230 | 1619.6 |
| 100000 | scoring | 1.226 | 1345.0 |
| 100000 | source_generation | 1.242 | 296.1 |
| 100000 | training_preparation | 1.706 | 1215.2 |
| 100000 | training_throughput_only | 1.039 | 1215.2 |
| 1000000 | clustering | 0.964 | 6289.8 |
| 1000000 | correlation | 42.067 | 6289.8 |
| 1000000 | explanation_and_evidence_top_k | 3.377 | 6289.8 |
| 1000000 | features | 2.426 | 6289.8 |
| 1000000 | graph_build | 10.082 | 6289.8 |
| 1000000 | ingest | 3.378 | 2399.6 |
| 1000000 | patterns | 4.415 | 6289.8 |
| 1000000 | publication_and_behavioral_groups | 2.326 | 6289.8 |
| 1000000 | scoring | 1.750 | 6289.8 |
| 1000000 | source_generation | 12.672 | 297.2 |
| 1000000 | training_preparation | 7.716 | 6289.8 |
| 1000000 | training_throughput_only | 2.264 | 6289.8 |

| Rows | Endpoint | Calls | Median ms | p95 ms |
| ---: | --- | ---: | ---: | ---: |
| 100000 | alert_detail | 200 | 85.133 | 99.888 |
| 100000 | alerts_list | 200 | 37.894 | 43.592 |
| 100000 | correlations | 200 | 49.025 | 60.922 |
| 100000 | expansion | 200 | 221.238 | 255.525 |
| 100000 | graph_subgraph_150 | 200 | 229.880 | 254.307 |
| 1000000 | alert_detail | 200 | 92.034 | 107.679 |
| 1000000 | alerts_list | 200 | 40.035 | 53.430 |
| 1000000 | correlations | 200 | 59.039 | 70.487 |
| 1000000 | expansion | 200 | 245.257 | 298.333 |
| 1000000 | graph_subgraph_150 | 200 | 7.264 | 14.673 |

| Rows | Source bytes | Normalized bytes | Analysis bytes | Graph bytes | Container peak MiB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100000 | 20552892 | 32571217 | 17839500 | 419438096 | 4491.6 |
| 1000000 | 205364112 | 331594782 | 18641313 | 413655370 | 6371.2 |

## Bounded expansion and counterfactual work

The dense set forces expansion as a stress test even if an operational sufficiency check would skip it.

| Rows | Set | Wallets | Skipped | Naive 2-hop nodes | Inspected nodes | Reduction vs naive | Useful items | Removals | Engine seconds per wallet | End-to-end seconds per wallet | Fresh process peak MiB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100000 | dense | 20 | 0 | 10519 | 38 | 99.64% | 38 | 38 | 0.000215 | 0.019661 | 2596.3 |
| 100000 | sparse | 1000 | 0 | 1000 | 1000 | 0.00% | 1000 | 1000 | 0.000056 | 0.000453 | 2596.3 |
| 1000000 | dense | 20 | 0 | 10519 | 38 | 99.64% | 38 | 38 | 0.000214 | 0.018124 | 1943.5 |
| 1000000 | sparse | 1000 | 0 | 1000 | 1000 | 0.00% | 1000 | 1000 | 0.000045 | 0.000398 | 1943.5 |

Five million transactions were not run. The measured 1M container peak times five exceeds the effective Docker memory limit; this is a decision bound, not a measured 5M memory value.
