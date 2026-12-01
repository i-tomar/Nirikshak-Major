# BitcoinHeist data audit

Audited 1 December 2026 from the unchanged `backend/data/external/bitcoinheist/BitcoinHeistData.csv` (235,882,597 bytes) using lazy Polars scans. The CSV has **2,916,697 rows** and an explicit header. No file from this directory is tracked by Git.

| Column | Inferred dtype | Parsed nulls | Adapter role |
| --- | --- | ---: | --- |
| `address` | String | 0 | Entity key and overlap guard; never a model feature |
| `year` | Int64 | 0 | Chronological split; never a model feature |
| `day` | Int64 | 0 | Day-of-year, 1–365; excluded from the model to avoid seasonal shortcuts |
| `length` | Int64 | 0 | Numeric feature |
| `weight` | Float64 | 0 | Numeric feature |
| `count` | Int64 | 0 | Numeric feature |
| `looped` | Int64 | 0 | Numeric feature |
| `neighbors` | Int64 | 0 | Numeric feature |
| `income` | Float64 | 0 | Numeric feature |
| `label` | String | 0 | Public class label, never a model feature |

The file covers 2011–2018. There are **2,631,095 unique addresses**; 96,767 appear on multiple rows, 27,661 span more than one year, and the maximum is 420 rows for one address. No address has conflicting labels, and there are zero exact duplicate rows. Repeated addresses create a real leakage risk in a naive year split. The adapter will assign each address to its earliest observed year slice and discard its later rows when they fall in another slice. Audit counts for the proposed split are: 2011–2015 fit 1,837,577 rows (22,293 ransomware); 2016 validation 372,784 retained rows (15,478 ransomware) and 7,847 excluded overlaps; 2017–2018 test 691,733 retained rows (3,424 ransomware) and 6,756 excluded overlaps. No address then straddles fit, validation or test.

| Year | Rows | `white` | Other labels |
| --- | ---: | ---: | ---: |
| 2011 | 355,349 | 355,284 | 65 |
| 2012 | 365,714 | 365,000 | 714 |
| 2013 | 372,494 | 365,000 | 7,494 |
| 2014 | 375,319 | 365,000 | 10,319 |
| 2015 | 368,701 | 365,000 | 3,701 |
| 2016 | 380,631 | 365,000 | 15,631 |
| 2017 | 368,486 | 365,000 | 3,486 |
| 2018 | 330,003 | 330,000 | 3 |

The `white` count is **2,875,284**; all 28 other label strings total **41,413**, or 1.42% of rows. Family counts from the actual label column are:

| Family | Rows | Family | Rows |
| --- | ---: | --- | ---: |
| montrealAPT | 11 | montrealComradeCircle | 1 |
| montrealCryptConsole | 7 | montrealCryptXXX | 2,419 |
| montrealCryptoLocker | 9,315 | montrealCryptoTorLocker2015 | 55 |
| montrealDMALocker | 251 | montrealDMALockerv3 | 354 |
| montrealEDA2 | 6 | montrealFlyper | 9 |
| montrealGlobe | 32 | montrealGlobeImposter | 55 |
| montrealGlobev3 | 34 | montrealJigSaw | 4 |
| montrealNoobCrypt | 483 | montrealRazy | 13 |
| montrealSam | 1 | montrealSamSam | 62 |
| montrealVenusLocker | 7 | montrealWannaCry | 28 |
| montrealXLocker | 1 | montrealXLockerv5.0 | 7 |
| montrealXTPLocker | 8 | paduaCryptoWall | 12,390 |
| paduaJigsaw | 2 | paduaKeRanger | 10 |
| princetonCerber | 9,223 | princetonLocky | 6,625 |

The observed header supplies the adapter mapping: `white` is the negative reference class, every other observed label is a positive family, and `length`, `weight`, `count`, `looped`, `neighbors`, `income` are the six numeric model features. This is an address-level dataset with no IP, port or ASN columns. The 2018 test year has only three positive rows before overlap removal, so its per-year recall will be unstable even when the combined 2017–2018 test slice is sizeable.
