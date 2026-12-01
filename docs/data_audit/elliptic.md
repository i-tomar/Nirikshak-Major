# Elliptic data audit

Audited 1 December 2026 from the unchanged local files in `backend/data/external/elliptic/` using lazy Polars scans and header inspection. No file from this directory is tracked by Git.

| File | Bytes | Rows | Columns and inferred dtypes |
| --- | ---: | ---: | --- |
| `elliptic_txs_features.csv` | 689,683,771 | 203,769 | No header: `column_0` Int64 transaction ID, `column_1` Int64 time step, `column_2`–`column_166` Float64 (165 numeric feature columns) |
| `elliptic_txs_classes.csv` | 3,305,144 | 203,769 | `txId` Int64, `class` String |
| `elliptic_txs_edgelist.csv` | 4,470,584 | 234,355 | `txId1` Int64, `txId2` Int64 |

The 203,769 feature IDs and 203,769 class IDs are individually unique, and joining on them leaves zero unlabeled-by-file rows. All 234,355 edge pairs are unique. Every feature, class and edge field has zero parsed nulls. There are 49 distinct steps, minimum 1 and maximum 49; the file gives no calendar timestamps. Class counts are **4,545 `1`**, **42,019 `2`**, and **157,205 `unknown`**. Thus only 46,564 rows have a known binary label, and `1` is 9.76% of those labeled rows (2.23% of all rows). The dataset publisher identifies class `1` as illicit and class `2` as licit in [its description](https://medium.com/elliptic/the-elliptic-data-set-opening-up-machine-learning-on-the-blockchain-e0a343d99a14). That semantic mapping is not encoded in the CSV alone.

| Audited step slice | All rows | Class `1` | Class `2` | Unknown |
| --- | ---: | ---: | ---: | ---: |
| 1–28, proposed fit | 116,529 | 2,542 | 22,665 | 91,322 |
| 29–34, proposed validation | 19,736 | 920 | 3,767 | 15,049 |
| 35–49, proposed test | 67,504 | 1,083 | 15,587 | 50,834 |

The observed file layout supplies the adapter mapping: join `column_0` to `txId`; use `column_1` only for chronology; use numeric `column_2`–`column_94` as local model inputs; map `class='1'` to positive and `class='2'` to negative; exclude `unknown` from fit, calibration, threshold selection and metrics. The publisher says the first 94 features include the time step and local transaction information, while the last 72 include one-hop backward and forward aggregates. Excluding `column_95`–`column_166` avoids potential future-neighbor information in a chronological benchmark. The edge file is audited but is not a model input. The proposed fit/validation/test boundaries leave test at the requested steps 35–49 while reserving earlier steps 29–34 for calibration and threshold selection.

The files have no wallet address, IP, port or ASN fields. This benchmark is transaction-level only and cannot test the network correlation or wallet alert pipeline.
