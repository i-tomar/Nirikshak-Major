# NIRIKSHAK

NIRIKSHAK is a local Bitcoin transaction and network-metadata analysis
prototype for Smart India Hackathon problem statement 26146 (NTRO). It turns
imported records into ranked, explainable **investigative leads**. A correlation
or score is not proof of identity, guilt, or wrongdoing.

This repository contains a working FastAPI backend, React dashboard, local
storage and analysis pipeline, synthetic-data tools, public-data benchmark
adapters, authentication, and case workflows. It is not a production-hardened
or prebuilt air-gap appliance. In particular, a fresh Docker build may need
network access to obtain images and dependencies. See
[LIMITATIONS](docs/LIMITATIONS.md) before relying on the system.

## What is implemented

- CSV, JSON, and XML dataset upload with validation, rejected-row reporting,
  source hashing, and optional offline GeoIP enrichment.
- Parquet datasets and DuckDB analysis, typed correlation evidence, a bounded
  transaction/entity graph, wallet features, clustering, and pattern detectors.
- Anomaly and risk scoring, evidence ledgers, provenance, bounded investigation
  expansion, and a live dashboard.
- Local user authentication and roles, cases, notes/decisions, audit records,
  and hashed PDF export.
- Separate benchmark tracks for generated data, Elliptic, and BitcoinHeist.

The supervised XGBoost model is not silently assumed to be available in a
fresh default Compose stack. Model-backed scoring and SHAP require a verified
model directory configured for the backend. Missing evaluation reports are
shown as `not_evaluated`. Public-dataset benchmarks are separate from live
wallet alerts.

## Windows quick start

Prerequisites: Windows, PowerShell, Python 3.11, Node.js 20, and Docker Desktop
using Linux containers. A fresh setup/build can require internet access.

```powershell
# Install the local development dependencies (first run; may use the network)
.\tasks.ps1 setup

# Make a deterministic local synthetic CSV for upload
.\tasks.ps1 seed

# Build images, then create the first administrator interactively
docker compose build
docker compose run --rm backend python scripts/create_admin.py

# Start the stack and open the dashboard
docker compose up -d
docker compose ps
Start-Process "http://127.0.0.1:5173/dashboard"
```

Sign in with the account just created. In **Dataset import**, upload
`backend\data\demo_transactions.csv`, then choose **Run analysis on active
dataset** if analysis is not already shown as computed. Review **Alerts**,
open an alert, and inspect its source label and evidence before exploring
**Graph**, **Clusters**, **Patterns**, or **Cases**. Do not copy or upload
`ground_truth.json`; it is backend-only evaluation data.

Stop the containers while retaining local named volumes:

```powershell
docker compose down
```

To run the repository check gate:

```powershell
.\tasks.ps1 check
```

The configured check includes backend tests, phase verifiers, Python and
frontend checks, security tooling, and a backend test run in Docker. A failed
or network-blocked check is not a pass; see [AGENTS.md](AGENTS.md) and
[docs/PHASES.md](docs/PHASES.md) for the phase workflow.

## Useful tasks

Run `.\tasks.ps1` without arguments for supported targets. Common examples:

```powershell
.\tasks.ps1 run          # Start the Compose application
.\tasks.ps1 test         # Run backend tests
.\tasks.ps1 evaluate     # Evaluate generated/synthetic data
.\tasks.ps1 real-eval    # Run public-data benchmarks when datasets are present
.\tasks.ps1 security     # Run configured security checks
```

`real-eval` requires the user's local datasets in the ignored
`backend\data\external\` directory. Do not commit, copy into an image, or
redistribute those files; check each dataset's license and terms. See
[DEMO_SCRIPT](docs/DEMO_SCRIPT.md) for a guided presentation and
[TECHNICAL_WRITEUP](docs/TECHNICAL_WRITEUP.md) for design and measured results.

## Data and interpretation

The canonical input describes transaction timing, network endpoints, TXID,
wallet input/output addresses and amounts, fee, script type, and optional
country/ASN. IP/ASN timing correlation supplies context only. Shared
infrastructure, VPN/Tor use, exchanges, CoinJoin-like activity, incomplete
observations, and public-label bias can all mislead.

Synthetic ground truth is intended only for backend training/evaluation and
must never be treated as operational evidence. Results from Elliptic and
BitcoinHeist use public labels and do not establish field performance. Every
lead should be read with its evidence, confidence, data-source label, and
limitations.

## License and project documents

The repository includes an MIT `LICENSE`. Dataset licenses remain separate and
must be checked by the person obtaining them. Project rules and phase gates are
in [AGENTS.md](AGENTS.md) and [docs/PHASES.md](docs/PHASES.md).
