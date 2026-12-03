# Real public data benchmark results

These are offline benchmark scores against public labels, not wallet alerts. They do not measure field performance or establish identity or culpability. Public labels and collection methods may be incomplete or sampled, and neither dataset has IP, port or ASN observations.

| Dataset | Status | XGBoost test PR-AUC | Logistic test PR-AUC | Trivial test PR-AUC | XGBoost illicit/ransomware recall |
| --- | --- | ---: | ---: | ---: | ---: |
| elliptic | evaluated | 0.7448 | 0.2402 | 0.0650 | 0.7202 |
| bitcoinheist | evaluated | 0.0062 | 0.0055 | 0.0049 | 0.0312 |

Elliptic measures transaction classification at held-out later time steps. Unknown labels are excluded from every fit and metric. Local transaction features only are used; the forward-neighbor aggregate columns are excluded.

BitcoinHeist measures address observations in held-out later years. Repeated addresses are assigned to their first year slice and later cross-slice rows are discarded. Its white class is a dataset reference label, not a guarantee that an address is benign. The 2018 slice has very few labeled ransomware observations, so year-specific recall is unstable.

Elliptic test recall steps 35–42: 0.8501; steps 43–49: 0.0178. Measured late recall decline flag: True.

## Elliptic held-out time steps

| Step | Known labels | Illicit | PR-AUC | Precision | Recall | F1 | Precision@K |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 35 | 1341 | 182 | 0.9696 | 0.9243 | 0.9396 | 0.9319 | 1.0000 |
| 36 | 1708 | 33 | 0.9483 | 0.5333 | 0.9697 | 0.6882 | 0.3200 |
| 37 | 498 | 40 | 0.7219 | 0.8929 | 0.6250 | 0.7353 | 0.3300 |
| 38 | 756 | 111 | 0.9294 | 0.9167 | 0.8919 | 0.9041 | 0.9800 |
| 39 | 1183 | 81 | 0.9087 | 0.7660 | 0.8889 | 0.8229 | 0.7300 |
| 40 | 1211 | 112 | 0.7083 | 0.6696 | 0.6696 | 0.6696 | 0.7400 |
| 41 | 1132 | 116 | 0.9552 | 0.8385 | 0.9397 | 0.8862 | 1.0000 |
| 42 | 2154 | 239 | 0.8609 | 0.8622 | 0.8117 | 0.8362 | 1.0000 |
| 43 | 1370 | 24 | 0.0383 | 0.0000 | 0.0000 | 0.0000 | 0.0800 |
| 44 | 1591 | 24 | 0.0277 | 0.0164 | 0.0417 | 0.0235 | 0.0200 |
| 45 | 1221 | 5 | 0.0047 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| 46 | 712 | 2 | 0.1746 | 0.0556 | 0.5000 | 0.1000 | 0.0100 |
| 47 | 846 | 22 | 0.0250 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| 48 | 471 | 36 | 0.0742 | 0.0000 | 0.0000 | 0.0000 | 0.0500 |
| 49 | 476 | 56 | 0.1149 | 0.1111 | 0.0179 | 0.0308 | 0.0900 |

## BitcoinHeist held-out families

| Family | Test rows | Recall at validation threshold |
| --- | ---: | ---: |
| montrealCryptConsole | 7 | 0.0000 |
| montrealDMALockerv3 | 129 | 0.2636 |
| montrealEDA2 | 3 | 0.3333 |
| montrealFlyper | 1 | 0.0000 |
| montrealGlobe | 1 | 0.0000 |
| montrealGlobev3 | 7 | 0.0000 |
| montrealSamSam | 20 | 0.2500 |
| montrealWannaCry | 28 | 0.1429 |
| montrealXLocker | 1 | 0.0000 |
| montrealXLockerv5.0 | 7 | 0.5714 |
| princetonCerber | 3180 | 0.0091 |
| princetonLocky | 40 | 0.7500 |

| Test year | Rows | Ransomware | PR-AUC | Recall |
| ---: | ---: | ---: | ---: | ---: |
| 2017 | 363524 | 3423 | 0.0120 | 0.0313 |
| 2018 | 328209 | 1 | 0.0000 | 0.0000 |

Machine-readable per-step and per-family tables, class counts, thresholds, Precision@K and shuffled-label controls are in the separate `backend/data/analysis/real_eval_*.json` files. Model files and original public datasets remain outside Git.

## BitcoinHeist diagnostics

Data source: `real_public`. All scores use the audited six numeric features only; address, year, day and label are excluded. XGBoost uses their raw values without scaling. The positive class is every raw label other than `white`. The adapter constructs no feature from the label; upstream feature provenance cannot be established from this CSV alone.

Rows: 2,916,697; repeated addresses: 96,767; extra repeated rows: 285,602; cross-year addresses: 27,661; exact duplicate extra rows: 0.

### Raw labels by year

| Year | Raw label | Parsed class | Rows |
| ---: | --- | --- | ---: |
| 2011 | montrealCryptoLocker | ransomware | 65 |
| 2011 | white | white | 355,284 |
| 2012 | montrealCryptoLocker | ransomware | 714 |
| 2012 | white | white | 365,000 |
| 2013 | montrealCryptoLocker | ransomware | 7,484 |
| 2013 | montrealNoobCrypt | ransomware | 2 |
| 2013 | montrealRazy | ransomware | 8 |
| 2013 | white | white | 365,000 |
| 2014 | montrealCryptoLocker | ransomware | 1,050 |
| 2014 | montrealCryptoTorLocker2015 | ransomware | 1 |
| 2014 | montrealGlobeImposter | ransomware | 2 |
| 2014 | montrealNoobCrypt | ransomware | 109 |
| 2014 | paduaCryptoWall | ransomware | 9,157 |
| 2014 | white | white | 365,000 |
| 2015 | montrealCryptoLocker | ransomware | 2 |
| 2015 | montrealCryptoTorLocker2015 | ransomware | 53 |
| 2015 | montrealDMALocker | ransomware | 73 |
| 2015 | montrealGlobeImposter | ransomware | 38 |
| 2015 | montrealNoobCrypt | ransomware | 300 |
| 2015 | montrealRazy | ransomware | 2 |
| 2015 | paduaCryptoWall | ransomware | 3,233 |
| 2015 | white | white | 365,000 |
| 2016 | montrealAPT | ransomware | 5 |
| 2016 | montrealComradeCircle | ransomware | 1 |
| 2016 | montrealCryptXXX | ransomware | 2,419 |
| 2016 | montrealCryptoTorLocker2015 | ransomware | 1 |
| 2016 | montrealDMALocker | ransomware | 178 |
| 2016 | montrealDMALockerv3 | ransomware | 193 |
| 2016 | montrealEDA2 | ransomware | 3 |
| 2016 | montrealFlyper | ransomware | 7 |
| 2016 | montrealGlobe | ransomware | 28 |
| 2016 | montrealGlobeImposter | ransomware | 4 |
| 2016 | montrealGlobev3 | ransomware | 22 |
| 2016 | montrealJigSaw | ransomware | 4 |
| 2016 | montrealNoobCrypt | ransomware | 72 |
| 2016 | montrealRazy | ransomware | 2 |
| 2016 | montrealSam | ransomware | 1 |
| 2016 | montrealSamSam | ransomware | 42 |
| 2016 | montrealVenusLocker | ransomware | 1 |
| 2016 | montrealXTPLocker | ransomware | 8 |
| 2016 | paduaJigsaw | ransomware | 2 |
| 2016 | paduaKeRanger | ransomware | 10 |
| 2016 | princetonCerber | ransomware | 6,043 |
| 2016 | princetonLocky | ransomware | 6,585 |
| 2016 | white | white | 365,000 |
| 2017 | montrealAPT | ransomware | 6 |
| 2017 | montrealCryptConsole | ransomware | 7 |
| 2017 | montrealDMALockerv3 | ransomware | 161 |
| 2017 | montrealEDA2 | ransomware | 3 |
| 2017 | montrealGlobe | ransomware | 4 |
| 2017 | montrealGlobeImposter | ransomware | 11 |
| 2017 | montrealGlobev3 | ransomware | 12 |
| 2017 | montrealSamSam | ransomware | 20 |
| 2017 | montrealVenusLocker | ransomware | 6 |
| 2017 | montrealWannaCry | ransomware | 28 |
| 2017 | montrealXLocker | ransomware | 1 |
| 2017 | montrealXLockerv5.0 | ransomware | 7 |
| 2017 | princetonCerber | ransomware | 3,180 |
| 2017 | princetonLocky | ransomware | 40 |
| 2017 | white | white | 365,000 |
| 2018 | montrealFlyper | ransomware | 2 |
| 2018 | montrealRazy | ransomware | 1 |
| 2018 | white | white | 330,000 |

### Strict test labels

| Raw label | Positive rows | One-vs-rest negative rows |
| --- | ---: | ---: |
| montrealCryptConsole | 7 | 691,726 |
| montrealDMALockerv3 | 129 | 691,604 |
| montrealEDA2 | 3 | 691,730 |
| montrealFlyper | 1 | 691,732 |
| montrealGlobe | 1 | 691,732 |
| montrealGlobev3 | 7 | 691,726 |
| montrealSamSam | 20 | 691,713 |
| montrealWannaCry | 28 | 691,705 |
| montrealXLocker | 1 | 691,732 |
| montrealXLockerv5.0 | 7 | 691,726 |
| princetonCerber | 3,180 | 688,553 |
| princetonLocky | 40 | 691,693 |
| white | 0 | 688,309 |

### Feature audit

| Feature | Type | Minimum | Maximum | Distinct | Modal share | Constant | Near constant ≥99% |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| length | BIGINT | 0 | 144 | 73 | 24.30% | False | False |
| weight | DOUBLE | 3.60647e-94 | 1943.75 | 785,669 | 18.84% | False | False |
| count | BIGINT | 1 | 14497 | 11,572 | 57.38% | False | False |
| looped | BIGINT | 0 | 14496 | 10,168 | 85.88% | False | False |
| neighbors | BIGINT | 1 | 12920 | 814 | 63.71% | False | False |
| income | DOUBLE | 3e+07 | 4.99644e+13 | 1,866,365 | 2.52% | False | False |

### Split comparison

Fixed precision target: 5%, chosen from each experiment's validation slice. A blank threshold means validation cannot reach the target; recall is then zero. Test precision may fall below the validation target under distribution shift. Precision@K uses K=100.

| Experiment | Train + / − | Validation + / − | Test + / − | Address overlap | PR-AUC | Recall at validation precision threshold | Test precision | Precision@K | Trivial PR-AUC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Strict year, address-disjoint | 22,293 / 1,815,284 | 15,478 / 357,306 | 3,424 / 688,309 | 0 | 0.0062 | 0.9019 | 0.0058 | 0.0000 | 0.0049 |
| Naive random rows | 33,014 / 2,298,857 | 4,179 / 287,984 | 4,220 / 288,443 | 46,015 | 0.0785 | 0.5908 | 0.0566 | 0.0800 | 0.0144 |
| Year, address overlap allowed | 22,293 / 1,815,284 | 15,631 / 365,000 | 3,489 / 695,000 | 7,696 | 0.0062 | 0.8541 | 0.0062 | 0.0000 | 0.0050 |

Strict test without `princetonCerber`: 244 positives, PR-AUC 0.0008, trivial PR-AUC 0.0004, recall at fixed precision 0.9016, Precision@K 0.0000. At the unchanged Phase 4 F1 threshold, recall without Cerber is 0.3197; with Cerber it is 0.0312. Cerber contributes 3,180 strict test positives.

Phase 4 F1-selected validation threshold: 0.0527859; validation positive rate 4.1520%; test positive rate 0.4950%. At that unchanged threshold, strict test recall is 0.0312. The validation fixed-precision target has threshold 0.024499552324414253; validation precision 0.0501.

Test-year support: 2017: 3,423 positives / 363,524 rows, 2018: 1 positives / 328,209 rows. A year with fewer than 30 positives has statistically unreliable year-level recall; this holdout is effectively driven by 2017.

### Family one-vs-rest models

Strict-split families with at least 30 training and validation positives: ['montrealDMALocker']. Test support may still be zero. A separate address-disjoint chronological diagnostic uses 2016 days 1-240 train, 2016 days 241-365 validation, 2017 test; independent diagnostic split; address overlap is 0.

| Family | Train + | Validation + | Test + | PR-AUC | Recall at fixed precision | Precision@K | Trivial PR-AUC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| montrealDMALocker (strict) | 73 | 102 | 0 | not measurable | 0.0000 | 0.0000 | 0.0000 | not measurable |
| montrealCryptXXX (alternative) | 2,317 | 45 | 0 | not measurable | 0.0000 | 0.0000 | 0.0000 | not measurable |
| princetonCerber (alternative) | 2,898 | 3,145 | 3,180 | 0.0518 | 0.9528 | 0.0196 | 0.1300 | 0.0087 |
| princetonLocky (alternative) | 5,574 | 1,011 | 40 | 0.0040 | 0.9000 | 0.0007 | 0.0000 | 0.0001 |

### Validation-only bounded tuning

| Estimators | Depth | Learning rate | Validation PR-AUC |
| ---: | ---: | ---: | ---: |
| 80 | 2 | 0.05 | 0.0483 |
| 120 | 4 | 0.05 | 0.0556 |
| 160 | 3 | 0.1 | 0.0574 |

Selected on validation only: `{"learning_rate": 0.1, "max_depth": 3, "n_estimators": 160}`. Final strict test was evaluated once: PR-AUC 0.0054, recall at fixed precision 0.8782, Precision@K 0.0000, trivial PR-AUC 0.0049.

The large random-row gain is compatible with repeated-address and time leakage, as well as its higher positive prevalence; it does not prove which shortcut dominates. Allowing address overlap within a chronological split changes PR-AUC little. Most strict test positives belong to a family absent from strict training, and the positive rate drops sharply after validation. These observations support a real distribution-shift limitation rather than a demonstrated feature-label mapping bug. Public labels and sampling can be incomplete; none of these scores measures field performance.
