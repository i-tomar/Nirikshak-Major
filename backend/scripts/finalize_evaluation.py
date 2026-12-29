"""Combine measured Docker scale records with the synthetic holdout report."""

import json
import sys
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from scripts.evaluate import REPORT, _render


def finalize() -> None:
    report: dict[str, Any] = json.loads(REPORT.read_text(encoding="utf-8"))
    report["methodology"] += (
        " Brier and reliability bins treat ranking scores as probability-like diagnostics; "
        "only supervised probabilities are calibrated on validation."
    )
    runs = {}
    for rows in (100_000, 1_000_000):
        path = ROOT / "docs" / f"phase7_scale_{rows}.json"
        measured = json.loads(path.read_text(encoding="utf-8"))
        if measured.get("rows") != rows or measured.get("data_source") != "synthetic":
            raise ValueError("Invalid scale record")
        if any(item.get("calls") != 200 for item in measured["api_latencies"].values()):
            raise ValueError("API latency sample count is below 200")
        runs[str(rows)] = measured
    one_million_peak = runs["1000000"]["container_peak_mib"]
    effective_limit = min(12 * 1024,
        runs["1000000"].get("effective_memory_limit_mib") or 12 * 1024)
    if one_million_peak is None or one_million_peak * 5 <= effective_limit:
        raise ValueError("5M capacity decision requires a measured 1M peak above the effective Docker bound")
    report["scale"] = {
        "data_source": "synthetic", "runtime": "Docker Linux, network disabled",
        "memory_limit_mib": 12 * 1024, "effective_memory_limit_mib": effective_limit,
        "runs": runs,
        "five_million": {"status": "not_run",
                         "reason": "The measured 1M container peak times five exceeds the effective Docker memory limit; this is a decision bound, not a measured 5M memory value.",
                         "one_million_peak_mib": one_million_peak},
    }
    lines = ["# Phase 7 Docker scale benchmark", "",
             ("Data source: `synthetic`. Network was disabled. The source contains all rows; "
              "fixed hash labels exercise model throughput only and have no classification meaning."), "",
             "Process memory is the measured cumulative peak at the end of each stage; container peak is the high-water mark across the isolated build and API processes.", "",
             f"Configured cgroup limit: 12 GiB. Measured effective Docker memory limit: {effective_limit:.1f} MiB.", "",
             "| Rows | Stage | Seconds | Cumulative process peak MiB |",
             "| ---: | --- | ---: | ---: |"]
    for size, measured in runs.items():
        stages = measured["stages_seconds"]
        for stage, seconds in stages.items():
            process_peak = measured["cumulative_process_peaks_mib"][stage]
            lines.append(f"| {size} | {stage} | {seconds:.3f} | {process_peak:.1f} |")
    lines += ["", "| Rows | Endpoint | Calls | Median ms | p95 ms |",
              "| ---: | --- | ---: | ---: | ---: |"]
    for size, measured in runs.items():
        for endpoint, values in measured["api_latencies"].items():
            lines.append(f"| {size} | {endpoint} | {values['calls']} | "
                         f"{values['median_ms']:.3f} | {values['p95_ms']:.3f} |")
    lines += ["", "| Rows | Source bytes | Normalized bytes | Analysis bytes | Graph bytes | Container peak MiB |",
              "| ---: | ---: | ---: | ---: | ---: | ---: |"]
    for size, measured in runs.items():
        lines.append(f"| {size} | {measured['source_bytes']} | {measured['normalized_bytes']} | "
                     f"{measured['analysis_bytes']} | {measured['graph_bytes']} | "
                     f"{measured['container_peak_mib']:.1f} |")
    lines += ["", "## Bounded expansion and counterfactual work", "",
              "The dense set forces expansion as a stress test even if an operational sufficiency check would skip it.", "",
              "| Rows | Set | Wallets | Skipped | Naive 2-hop nodes | Inspected nodes | Reduction vs naive | Useful items | Removals | Engine seconds per wallet | End-to-end seconds per wallet | Fresh process peak MiB |",
              "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for size, measured in runs.items():
        for kind, item in measured["expansion_efficiency"].items():
            lines.append(f"| {size} | {kind} | {item['wallet_count']} | "
                         f"{item['sufficiency_skipped_wallet_count']} | "
                         f"{item['naive_two_hop_nodes']} | {item['nodes_inspected']} | "
                         f"{item['inspection_reduction_vs_naive']:.2%} | "
                         f"{item['useful_evidence_items_found']} | "
                         f"{item['counterfactual_removals']} | {item['seconds_per_wallet']:.6f} | "
                         f"{item['end_to_end_seconds_per_wallet']:.6f} | "
                         f"{item['fresh_process_peak_mib']:.1f} |")
    lines += ["", "Five million transactions were not run. " +
              report["scale"]["five_million"]["reason"], ""]
    (ROOT / "docs" / "benchmarks.md").write_text("\n".join(lines), encoding="utf-8")
    REPORT.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (ROOT / "docs" / "evaluation.md").write_text(_render(report), encoding="utf-8")
    print("phase7 benchmark finalization complete", flush=True)


if __name__ == "__main__":
    finalize()
