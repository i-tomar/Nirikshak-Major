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
from scripts.external.bitcoinheist_diagnostics import (
    run as run_bitcoinheist_diagnostics,
)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def _metric(value: float | None) -> str:
    return "not measurable" if value is None else f"{value:.4f}"


def write_results_document(path: Path, results: dict[str, dict[str, Any]], diagnostics: Path | None = None) -> None:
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
    if diagnostics is not None and diagnostics.is_file() and heist_result["status"] == "evaluated":
        detail = json.loads(diagnostics.read_text(encoding="utf-8"))
        if (detail.get("data_sha256") == heist_result["data_sha256"]
                and detail.get("strict_model_file_sha256") == heist_result["model_file_sha256"]
                and "family_strict_models" in detail):
            lines.extend(bitcoinheist_diagnostic_lines(detail))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def bitcoinheist_diagnostic_lines(detail: dict[str, Any]) -> list[str]:
    """Render measured Phase 4b evidence without embedding fixed result values."""
    audit = detail["audit"]
    strict = detail["strict"]
    rows = ["", "## BitcoinHeist diagnostics", "",
        "Data source: `real_public`. All scores use the audited six numeric features only; address, year, day and label are excluded. XGBoost uses their raw values without scaling. The positive class is every raw label other than `white`. The adapter constructs no feature from the label; upstream feature provenance cannot be established from this CSV alone.", "",
        f"Rows: {audit['source_rows']:,}; repeated addresses: {audit['repeated_addresses']:,}; extra repeated rows: {audit['duplicate_extra_rows']:,}; cross-year addresses: {audit['cross_year_addresses']:,}; exact duplicate extra rows: {audit['exact_duplicate_extra_rows']:,}.", "",
        "### Raw labels by year", "",
        "| Year | Raw label | Parsed class | Rows |", "| ---: | --- | --- | ---: |"]
    for item in audit["raw_labels_by_year"]:
        rows.append(f"| {item['year']} | {item['raw_label']} | {item['class']} | {item['rows']:,} |")
    rows.extend(["", "### Strict test labels", "", "| Raw label | Positive rows | One-vs-rest negative rows |", "| --- | ---: | ---: |"])
    for item in strict["test_family_counts"]:
        rows.append(f"| {item['family']} | {item['positives']:,} | {item['one_vs_rest_negatives']:,} |")
    rows.extend(["", "### Feature audit", "", "| Feature | Type | Minimum | Maximum | Distinct | Modal share | Constant | Near constant ≥99% |", "| --- | --- | ---: | ---: | ---: | ---: | --- | --- |"])
    for item in audit["features"]:
        rows.append(f"| {item['feature']} | {item['dtype']} | {item['minimum']:.6g} | {item['maximum']:.6g} | {item['distinct']:,} | {item['modal_share']:.2%} | {item['constant']} | {item['near_constant_99pct']} |")
    rows.extend(["", "### Split comparison", "",
        f"Fixed precision target: {detail['strict']['metrics']['fixed_precision_target']:.0%}, chosen from each experiment's validation slice. A blank threshold means validation cannot reach the target; recall is then zero. Test precision may fall below the validation target under distribution shift. Precision@K uses K={detail['strict']['metrics']['k']}.", "",
        "| Experiment | Train + / − | Validation + / − | Test + / − | Address overlap | PR-AUC | Recall at validation precision threshold | Test precision | Precision@K | Trivial PR-AUC |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for label, key in (("Strict year, address-disjoint", "strict"), ("Naive random rows", "random_row"), ("Year, address overlap allowed", "year_with_address_overlap")):
        item = detail[key]
        splits = item["splits"]
        pieces = [f"{splits[name]['positive']:,} / {splits[name]['negative']:,}" for name in ("train", "validation", "test")]
        metric = item["metrics"]
        rows.append(f"| {label} | {' | '.join(pieces)} | {item['address_overlap']['addresses_across_slices']:,} | {_metric(metric['pr_auc'])} | {_metric(metric['recall_at_fixed_precision'])} | {_metric(metric['precision'])} | {_metric(metric['precision_at_k'])} | {_metric(metric['trivial_baseline']['pr_auc'])} |")
    no_cerber = strict["without_cerber"]
    no_cerber_phase4 = strict["phase4_without_cerber"]
    rows.extend(["", f"Strict test without `princetonCerber`: {no_cerber['positive']:,} positives, PR-AUC {_metric(no_cerber['pr_auc'])}, trivial PR-AUC {_metric(no_cerber['trivial_baseline']['pr_auc'])}, recall at fixed precision {_metric(no_cerber['recall_at_fixed_precision'])}, Precision@K {_metric(no_cerber['precision_at_k'])}. At the unchanged Phase 4 F1 threshold, recall without Cerber is {_metric(no_cerber_phase4['recall'])}; with Cerber it is {_metric(strict['phase4_metrics']['recall'])}. Cerber contributes {strict['cerber_only_positive_count']:,} strict test positives.", "",
        f"Phase 4 F1-selected validation threshold: {strict['phase4_f1_threshold']:.6g}; validation positive rate {strict['validation_positive_rate']:.4%}; test positive rate {strict['test_positive_rate']:.4%}. At that unchanged threshold, strict test recall is {_metric(strict['phase4_metrics']['recall'])}. The validation fixed-precision target has threshold {strict['metrics']['threshold_from_validation']}; validation precision {strict['validation_precision_at_fixed_threshold']:.4f}.", "",
        "Test-year support: " + ", ".join(f"{item['year']}: {item['positive']:,} positives / {item['rows']:,} rows" for item in strict["test_years"]) + ". A year with fewer than 30 positives has statistically unreliable year-level recall; this holdout is effectively driven by 2017.", "",
        "### Family one-vs-rest models", "",
        f"Strict-split families with at least {detail['family_alternative_split']['minimum_train_and_validation_positives']} training and validation positives: {detail['family_strict_eligible']}. Test support may still be zero. A separate address-disjoint chronological diagnostic uses {detail['family_alternative_split']['description']}; address overlap is {detail['family_alternative_split']['address_overlap']['addresses_across_slices']}.", "",
        "| Family | Train + | Validation + | Test + | PR-AUC | Recall at fixed precision | Precision@K | Trivial PR-AUC |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for family, item in detail["family_strict_models"].items():
        splits, metric = item["splits"], item["metrics"]
        rows.append(f"| {family} (strict) | {splits['train']['positive']:,} | {splits['validation']['positive']:,} | {splits['test']['positive']:,} | {_metric(metric['pr_auc'])} | {_metric(metric['recall_at_fixed_precision'])} | {_metric(metric['precision'])} | {_metric(metric['precision_at_k'])} | {_metric(metric['trivial_baseline']['pr_auc'])} |")
    for family, item in detail["family_alternative_split"]["models"].items():
        splits, metric = item["splits"], item["metrics"]
        rows.append(f"| {family} (alternative) | {splits['train']['positive']:,} | {splits['validation']['positive']:,} | {splits['test']['positive']:,} | {_metric(metric['pr_auc'])} | {_metric(metric['recall_at_fixed_precision'])} | {_metric(metric['precision'])} | {_metric(metric['precision_at_k'])} | {_metric(metric['trivial_baseline']['pr_auc'])} |")
    tuning = detail["validation_only_tuning"]
    tuned = tuning["test"]
    rows.extend(["", "### Validation-only bounded tuning", "", "| Estimators | Depth | Learning rate | Validation PR-AUC |", "| ---: | ---: | ---: | ---: |"])
    for candidate in tuning["candidates"]:
        params = candidate["parameters"]
        rows.append(f"| {params['n_estimators']} | {params['max_depth']} | {params['learning_rate']} | {_metric(candidate['validation_pr_auc'])} |")
    rows.extend(["", f"Selected on validation only: `{json.dumps(tuning['selected_parameters'], sort_keys=True)}`. Final strict test was evaluated once: PR-AUC {_metric(tuned['pr_auc'])}, recall at fixed precision {_metric(tuned['recall_at_fixed_precision'])}, Precision@K {_metric(tuned['precision_at_k'])}, trivial PR-AUC {_metric(tuned['trivial_baseline']['pr_auc'])}.", "",
        "The large random-row gain is compatible with repeated-address and time leakage, as well as its higher positive prevalence; it does not prove which shortcut dominates. Allowing address overlap within a chronological split changes PR-AUC little. Most strict test positives belong to a family absent from strict training, and the positive rate drops sharply after validation. These observations support a real distribution-shift limitation rather than a demonstrated feature-label mapping bug. Public labels and sampling can be incomplete; none of these scores measures field performance.", ""])
    return rows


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
        write_results_document(docs, results, output / "bitcoinheist_diagnostics.json")
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, default=BACKEND / "data" / "external")
    parser.add_argument("--output-dir", type=Path, default=BACKEND / "data" / "analysis")
    parser.add_argument("--models-dir", type=Path, default=BACKEND / "models" / "realdata")
    parser.add_argument("--no-docs", action="store_true")
    args = parser.parse_args()
    document = None if args.no_docs else BACKEND.parent / "docs" / "real_data_results.md"
    results = run(args.data_root, args.output_dir, args.models_dir, None)
    if results["bitcoinheist"]["status"] == "evaluated":
        run_bitcoinheist_diagnostics(
            args.data_root / "bitcoinheist" / "BitcoinHeistData.csv",
            args.output_dir / "real_eval_bitcoinheist.json",
            args.models_dir / "bitcoinheist",
            args.output_dir / "bitcoinheist_diagnostics.json",
        )
    if document is not None:
        write_results_document(
            document, results, args.output_dir / "bitcoinheist_diagnostics.json"
        )


if __name__ == "__main__":
    main()
