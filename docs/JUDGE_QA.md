# Judge Q&A

### Does an IP address identify a Bitcoin wallet owner?

No. Exact transaction identifiers, bounded timing, and shared IP/ASN can
correlate records, but network observations provide context only. Shared
infrastructure, VPN/Tor use, NAT, incomplete timestamps, and relays can all
confound the association.

### Does a high score mean the wallet is illicit?

No. It ranks investigative leads from the available signals. Priority and
confidence are separate, and neither is a statement of guilt or identity.
Read the evidence, data source, sufficiency, and blind spots with every lead.

### Are the public benchmark scores the same as live alert performance?

No. Elliptic and BitcoinHeist are separate public-label benchmark adapters;
they are not wired into the live wallet-alert pipeline and contain no network
IP/port/ASN observations. The scores reflect those datasets and splits only.

### What do the real-data results show?

The recorded Elliptic XGBoost test PR-AUC is `0.7448`, but recall collapses
from `0.8501` on steps 35–42 to `0.0178` on steps 43–49. BitcoinHeist test
PR-AUC is `0.0062`, only modestly above its `0.0049` trivial baseline; its
strict 2018 test slice contains one ransomware label. These outcomes
demonstrate important limits, not field performance.

### Is this an offline, air-gapped appliance?

The application is designed for local use and the backend is on a Compose
internal network, but there is no verified offline image bundle. A first
Docker build or dependency setup can require internet access. Runtime tests
are not a packet-level egress proof.

### Is XGBoost/SHAP always active?

No. The supervised model and SHAP path require a verified model directory.
The default Compose configuration does not set that directory. Without it,
the app must not describe a deviation explanation as SHAP; missing reports are
shown as `not_evaluated`.

### How are CoinJoin-like transactions handled?

The pattern detector emits an evidence-bearing “CoinJoin-like” signal, not a
conclusion. Common-input clustering excludes transactions identified by that
heuristic to reduce false merges. Heuristics can still miss or misclassify
transactions; the association must be reviewed.

### What stops hidden labels from leaking into alerts?

Synthetic ground truth is consumed by backend training/evaluation paths, not
by the public alert response or frontend. The project includes tests for this
boundary. Do not expose or upload `ground_truth.json`.

### Can an investigator create a case and export a PDF?

Yes. The UI can create a case from an alert or wallet, append notes/decisions,
and export a PDF with a displayed SHA-256. A digest helps detect file changes;
it does not certify the evidence or make the PDF court-admissible.

### Is the whole container hardened for production?

No. See [SECURITY.md](SECURITY.md). Authentication, role checks, input
validation, and audit records exist, but residual risks remain, including
plaintext case notes/decisions and incomplete read-only/non-root container
hardening.

### What if an endpoint returns no data or `not_evaluated`?

Report that state as-is. It means data or a computed report is not available in
that runtime; do not substitute a hardcoded metric or imply that an uninstalled
public dataset has been evaluated there.
