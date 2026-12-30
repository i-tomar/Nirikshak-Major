# NIRIKSHAK demo script

## Before the presentation

This seven-minute walkthrough uses synthetic data and a Docker Compose stack.
It is a local development/demo workflow, not an offline appliance. First-time
Python setup and image builds may need internet access.

1. Start Docker Desktop with Linux containers.
2. From the repository root in PowerShell, run `.\tasks.ps1 setup` once, then
   `.\tasks.ps1 seed`. The seed task creates
   `backend\data\demo_transactions.csv` and backend-only
   `ground_truth.json`. Never upload, display, or distribute the ground-truth
   file.
3. Run `docker compose build`.
4. Create an administrator interactively with
   `docker compose run --rm backend python scripts/create_admin.py`. Use a
   unique demo password; there is no default password.
5. Start the stack with `docker compose up -d`, verify `docker compose ps`,
   then open `http://127.0.0.1:5173/dashboard` and sign in.
6. Confirm the dataset import and analysis once before presenting. Reuse the
   persisted Compose volumes for a quick presentation; avoid rebuilding or
   regenerating the dataset immediately before the demo.

The generated CSV is a host file. Do not rely on the image's optional
“Load actual synthetic benchmark dataset” button: sample data is excluded from
the Docker build context and might not exist inside the running image.

## Seven-minute walkthrough

| Time | Show | Say / do |
|---|---|---|
| 0:00–0:40 | Dashboard overview | “This is a local analysis tool. Every result is an investigative lead; correlation does not identify a wallet owner.” Point out the data-source label. |
| 0:40–1:35 | Dataset import | In **Dataset import**, choose `backend\data\demo_transactions.csv`, then **Upload dataset**. Show rows read/valid/rejected and the source SHA-256. Expand quarantine preview; report exactly what the UI displays. |
| 1:35–2:05 | Analysis status | Select **Run analysis on active dataset** if status is not computed. Wait for completion, then refresh overview. Do not invent counts or timings. |
| 2:05–3:10 | Alerts and detail | Open **Alerts**, choose a lead, and inspect its priority, separate confidence, source label, evidence groups, provenance, and blind spots. Distinguish SHAP from feature-deviation explanations if the configured model is absent. |
| 3:10–4:05 | Investigation expansion | Open the wallet investigation and request bounded expansion. Show the inspected-node bound, useful evidence, counterfactual result, and suggested next action. Describe them as suggestions, not conclusions. |
| 4:05–5:00 | Graph / patterns / clusters | Show a bounded graph and one pattern or cluster. Explain that CoinJoin-like ambiguity and shared infrastructure can create false associations. |
| 5:00–6:20 | Case workflow | In **Cases**, create a case using the current alert ID or wallet address. Add a note or decision, then export the PDF and point to its displayed SHA-256. Do not call it court-ready. |
| 6:20–7:00 | Model reports and close | Open **Model reports**. If the runtime says `not_evaluated`, say so. If reports are present, separate `synthetic` from `real_public`; the documented public benchmark results are not live alert performance. Close with the limitations. |

## Sixty-second fallback

Use this only after completing the one-time setup and confirming a dataset and
analysis are already present in the named volumes:

1. **0–10 s:** Sign in and show the source label on the overview.
2. **10–30 s:** Open one alert and point to its behavioral/structural/context
   evidence and confidence.
3. **30–45 s:** Show the bounded graph or expansion view.
4. **45–60 s:** State the caveat: “This is a synthetic investigative lead, not
   proof; the score is not an identity claim or a field-performance estimate.”

If the UI is empty or errors, do not switch to demo data while calling it live.
Show the checked-in documentation and label the demo as blocked instead.

## Shutdown and troubleshooting

Stop containers with `docker compose down`; this keeps named volumes. Do not
use `docker compose down -v` unless you intend to delete the demo state.

- If Docker is unavailable, confirm Docker Desktop is running and set to Linux
  containers.
- If setup/build fails while fetching dependencies or images, record the
  exact error; a fresh build is not guaranteed to work without network access.
- If upload fails, verify that the generated CSV exists at
  `backend\data\demo_transactions.csv` and check the API error shown in the UI.
- If the imported dataset has no alerts, do not fabricate one. Show the
  ingestion output and explain that the current synthetic run produced none.
- If **Model reports** says `not_evaluated`, that is an honest missing report,
  not a failed live alert run. Do not claim that public benchmark data is
  installed in the Compose volume.
