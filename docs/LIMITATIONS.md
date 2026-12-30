# Limitations and honest caveats

## Interpretation

- A lead, risk score, pattern, graph edge, or network correlation is not proof
  of identity, intent, guilt, or wrongdoing.
- Shared IP/ASN, VPN/Tor, NAT, exchange services, relays, timing errors, and
  missing observations can produce false associations. Geography and ASN
  enrichment depend on the supplied offline database or fallback source.
- Evidence sufficiency measures available evidence, not truth. Model
  confidence is not a probability of guilt.
- Case PDF hashes detect changes to a file; they do not establish chain of
  custody or legal admissibility.

## Model and dataset limits

- Synthetic data is deterministic and useful for testing, but can be easier
  and more regular than real traffic. Synthetic results are not field results.
- Elliptic late-step recall is `0.0178` for steps 43–49 versus `0.8501` for
  steps 35–42 in the recorded benchmark. This is a material temporal
  generalization failure.
- BitcoinHeist strict test PR-AUC is `0.0062` against a `0.0049` trivial
  baseline. The 2018 test slice has only one ransomware label; family and
  year-specific estimates can be unstable.
- Public data labels may be incomplete, biased, or dataset-specific.
  BitcoinHeist's `white` label is not a guarantee of benign behavior.
- Neither Elliptic nor BitcoinHeist supplies IP/port/ASN observations. Real
  benchmark results do not test network correlation.
- Sparse expansion showed no detectable sparse Precision@20 difference
  across evaluation seeds. It is not demonstrated to increase ranking quality
  on real data.
- The default Compose runtime does not configure a verified XGBoost model
  directory. Model-backed alert scoring and SHAP should not be assumed active.
  Missing evaluation artifacts are correctly reported as `not_evaluated`.
- Five-million-row evaluation was not run. One-million-row measurements used
  a specific synthetic benchmark and Docker memory limit; they are not
  universal performance guarantees.

## Product and operational limits

- Some explicit demo-mode screens still show sample data. Confirm the UI says
  live workspace and check the source label before describing a result as live.
- A fresh Docker build can need image/package network access; no complete,
  verified offline bundle is supplied.
- The current security documentation identifies plaintext case notes and
  decisions and incomplete container hardening. Do not treat Compose defaults
  as a production or classified deployment.
- The runtime no-network tests do not constitute packet-level proof that every
  process is unable to reach an external network.
- Real external datasets and GeoIP databases are user-provided, ignored by
  Git, and subject to their own license/usage terms. Do not commit or package
  them.

For detailed measured results, see [TECHNICAL_WRITEUP.md](TECHNICAL_WRITEUP.md),
[evaluation.md](evaluation.md), [real_data_results.md](real_data_results.md),
and [benchmarks.md](benchmarks.md). See [SECURITY.md](SECURITY.md) for the
security threat model and residual risks.
