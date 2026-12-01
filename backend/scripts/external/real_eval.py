"""Run isolated, offline benchmarks on local real public dataset files."""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter
from typing import Any

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))

from app.ml.realdata import bitcoinheist, elliptic
from scripts.benchmark_ingest import peak_ram_mib


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def _metric(value: float | None) -> str:
    return "not measurable" if value is None else f"{value:.4f}"


def write_results_document(path: Path, results: dict[str, dict[str, Any]]) -> None:
    """Summarize computed public-label metrics and their practical limits."""
    lines = [
        "# Real public data benchmark results",
        "",
        ("These are offline benchmark scores against public labels, not wallet alerts. "
         "They do not measure field performance or establish identity or culpability. "
         "Public labels and collection methods may be incomplete or sampled, and "
         "neither dataset has IP, port or ASN observations."),
        "",
        "| Dataset | Status | XGBoost test PR-AUC | Logistic test PR-AUC | Trivial test PR-AUC | XGBoost illicit/ransomware recall |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for name, result in results.items():
        if result["status"] != "evaluated":
            lines.append(f"| {name} | not_available | — | — | — | — |")
            continue
        comparison = result["comparison"]
        lines.append(
            f"| {name} | evaluated | {_metric(comparison['xgboost']['pr_auc'])} "
            f"| {_metric(comparison['logistic_regression']['pr_auc'])} "
            f"| {_metric(comparison['trivial_prevalence']['pr_auc'])} "
            f"| {_metric(comparison['xgboost']['recall'])} |"
        )
    lines.extend(
        [
            "",
            ("Elliptic measures transaction classification at held-out later time steps. "
             "Unknown labels are excluded from every fit and metric. Local transaction "
             "features only are used; the forward-neighbor aggregate columns are excluded."),
            "",
            ("BitcoinHeist measures address observations in held-out later years. "
             "Repeated addresses are assigned to their first year slice and later "
             "cross-slice rows are discarded. Its white class is a dataset reference "
             "label, not a guarantee that an address is benign. The 2018 slice has "
             "very few labeled ransomware observations, so year-specific recall is unstable."),
            "",
        ]
    )
    elliptic_result = results["elliptic"]
    if elliptic_result["status"] == "evaluated":
        lines.append(
            "Elliptic test recall steps 35–42: "
            f"{_metric(elliptic_result['early_test_steps_35_42']['recall'])}; "
            "steps 43–49: "
            f"{_metric(elliptic_result['late_test_steps_43_49']['recall'])}. "
            f"Measured late recall decline flag: {elliptic_result['late_recall_decline']}."
        )
        lines.append("")
        lines.extend(
            [
                "## Elliptic held-out time steps",
                "",
                "| Step | Known labels | Illicit | PR-AUC | Precision | Recall | F1 | Precision@K |",
                "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for item in elliptic_result["per_step"]:
            lines.append(
                f"| {item['step']} | {item['rows']} | {item['positive']} "
                f"| {_metric(item['pr_auc'])} | {_metric(item['precision'])} "
                f"| {_metric(item['recall'])} | {_metric(item['f1'])} "
                f"| {_metric(item['precision_at_k'])} |"
            )
        lines.append("")
    heist_result = results["bitcoinheist"]
    if heist_result["status"] == "evaluated":
        lines.extend(
            [
                "## BitcoinHeist held-out families",
                "",
                "| Family | Test rows | Recall at validation threshold |",
                "| --- | ---: | ---: |",
            ]
        )
        for item in heist_result["per_family"]:
            lines.append(
                f"| {item['family']} | {item['rows']} | {_metric(item['recall'])} |"
            )
        lines.extend(
            [
                "",
                "| Test year | Rows | Ransomware | PR-AUC | Recall |",
                "| ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for item in heist_result["per_year"]:
            lines.append(
                f"| {item['year']} | {item['rows']} | {item['positive']} "
                f"| {_metric(item['pr_auc'])} | {_metric(item['recall'])} |"
            )
        lines.append("")
    lines.append(
        "Machine-readable per-step and per-family tables, class counts, thresholds, "
        "Precision@K and shuffled-label controls are in the separate "
        "`backend/data/analysis/real_eval_*.json` files. Model files and original "
        "public datasets remain outside Git."
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(
    data_root: Path,
    output: Path,
    models: Path,
    docs: Path | None,
) -> dict[str, dict[str, Any]]:
    """Regenerate both independent reports or explicit missing-data states."""
    results: dict[str, dict[str, Any]] = {}
    for name, files in (
        ("elliptic", ["elliptic_txs_features.csv", "elliptic_txs_classes.csv"]),
        ("bitcoinheist", ["BitcoinHeistData.csv"]),
    ):
        directory = data_root / name
        if not all((directory / filename).is_file() for filename in files):
            result: dict[str, Any] = {
                "status": "not_available",
                "data_source": "real_public",
                "dataset": name,
                "missing_files": [
                    filename for filename in files if not (directory / filename).is_file()
                ],
            }
        else:
            start = perf_counter()
            if name == "elliptic":
                result = elliptic.evaluate(directory, models / name)
            else:
                result = bitcoinheist.evaluate(directory / files[0], models / name)
            result["dataset"] = name
            result["elapsed_seconds"] = round(perf_counter() - start, 3)
            result["cumulative_process_peak_mib"] = round(peak_ram_mib(), 1)
        _write_json(output / f"real_eval_{name}.json", result)
        results[name] = result
        print(
            json.dumps(
                {
                    "dataset": name,
                    "status": result["status"],
                    "elapsed_seconds": result.get("elapsed_seconds"),
                    "cumulative_process_peak_mib": result.get(
                        "cumulative_process_peak_mib"
                    ),
                },
                sort_keys=True,
            ),
            flush=True,
        )
    if docs is not None:
        write_results_document(docs, results)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, default=BACKEND / "data" / "external")
    parser.add_argument("--output-dir", type=Path, default=BACKEND / "data" / "analysis")
    parser.add_argument("--models-dir", type=Path, default=BACKEND / "models" / "realdata")
    parser.add_argument("--no-docs", action="store_true")
    args = parser.parse_args()
    document = None if args.no_docs else BACKEND.parent / "docs" / "real_data_results.md"
    run(args.data_root, args.output_dir, args.models_dir, document)


if __name__ == "__main__":
    main()
