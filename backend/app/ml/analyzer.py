"""Run and publish the offline wallet analysis."""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter

import polars as pl
from app.ml.anomaly import AnomalyModel
from app.ml.clustering import (
    build_entity_clusters,
    inferred_change_links,
    run_behavioral_clustering,
)
from app.ml.detail import compare_snapshots, generate_details
from app.ml.explain import DEFAULT_TOP_K, MAX_TOP_K
from app.ml.features import extract_wallet_features
from app.ml.patterns import detect_patterns, pattern_membership
from app.ml.propagation import configured_seeds, propagate_risk, typed_wallet_edges
from app.ml.risk import rank_leads, score_priority
from app.ml.sparse import build_dna_table
from app.ml.supervised import file_sha256, load_supervised, score_supervised
from app.pipeline.storage import get_parquet_paths
from app.schemas.analysis import AnalysisStatusResponse, AnalysisSummary

ANALYSIS_DIR = Path(__file__).resolve().parents[2] / "data" / "analysis"
ANALYSIS_LOCK = Lock()


def get_analysis_paths(directory: Path = ANALYSIS_DIR) -> dict[str, Path]:
    return {
        name: directory / filename
        for name, filename in {
            "features": "wallet_features.parquet",
            "anomalies": "wallet_anomalies.parquet",
            "leads": "investigative_leads.parquet",
            "summary": "analysis_summary.json",
        }.items()
    }


def has_analysis_data() -> bool:
    return all(path.is_file() for path in get_analysis_paths().values())


def get_analysis_status() -> AnalysisStatusResponse:
    if not has_analysis_data():
        return AnalysisStatusResponse(has_analysis=False)
    summary = AnalysisSummary.model_validate_json(
        get_analysis_paths()["summary"].read_bytes()
    )
    return AnalysisStatusResponse(has_analysis=True, **summary.model_dump())


def run_full_analysis(
    stage_timings: dict[str, float] | None = None,
    stage_peaks: dict[str, float] | None = None,
    peak_reader: Callable[[], float] | None = None,
    data_source: str | None = None,
) -> AnalysisSummary:
    """Compute all outputs before replacing any previously published tables."""
    with ANALYSIS_LOCK, TemporaryDirectory(dir=ANALYSIS_DIR.parent) as tmp:
        start = perf_counter()
        staged = get_analysis_paths(Path(tmp))
        patterns = detect_patterns()
        pattern_end = perf_counter()
        if stage_peaks is not None and peak_reader is not None:
            stage_peaks["patterns"] = peak_reader()
        entity_assignments, entity_profiles = build_entity_clusters(patterns=patterns)
        clustering_end = perf_counter()
        if stage_peaks is not None and peak_reader is not None:
            stage_peaks["clustering"] = peak_reader()
        features = extract_wallet_features(
            entity_assignments=entity_assignments,
            entity_profiles=entity_profiles,
            membership=pattern_membership(patterns),
        )
        features_end = perf_counter()
        if stage_peaks is not None and peak_reader is not None:
            stage_peaks["features"] = peak_reader()
        if features.is_empty():
            raise ValueError("The normalized dataset contains no wallets")
        anomalies = AnomalyModel().fit_score(features)
        entity_profiles = entity_profiles.join(
            anomalies.select("wallet_address", "anomaly_score")
            .join(entity_assignments, on="wallet_address")
            .group_by("entity_cluster_id")
            .agg(pl.col("anomaly_score").mean().alias("mean_anomaly_score")),
            on="entity_cluster_id",
            how="left",
        )
        leads = rank_leads(features, anomalies).with_columns(
            pl.coalesce(
                *[
                    pl.when(pl.col(f"pattern_{kind}") > 0)
                    .then(pl.lit(kind))
                    .otherwise(None)
                    for kind in (
                        "peeling",
                        "coinjoin",
                        "fanin",
                        "fanout",
                        "multihop",
                        "burst",
                    )
                ]
            ).alias("pattern_name")
        )
        normalized = get_parquet_paths()
        model_location = os.environ.get("NIRIKSHAK_VERIFIED_MODEL_DIR")
        probabilities = None
        seeds = configured_seeds()
        seed_source = "configured_watch_list"
        if model_location:
            model_dir = Path(model_location)
            probabilities = score_supervised(
                features, model_dir, normalized["transactions"]
            )
            if not seeds:
                loaded = load_supervised(model_dir)
                seeds = set(loaded["training_seeds"])
                seed_source = "high_confidence_training_slice"
        wallet_edges = typed_wallet_edges()
        propagation = propagate_risk(
            features.select("wallet_address"), wallet_edges, seeds
        )
        leads = score_priority(leads, probabilities, propagation)
        scoring_end = perf_counter()
        if stage_peaks is not None and peak_reader is not None:
            stage_peaks["scoring"] = peak_reader()
        edge_table = (wallet_edges
            .join(features.select(pl.col("wallet_address").alias("source"),
                                  pl.col("last_seen").alias("source_last_seen")),
                  on="source", how="left")
            .join(features.select(pl.col("wallet_address").alias("target"),
                                  pl.col("last_seen").alias("target_last_seen")),
                  on="target", how="left")
            .with_columns(pl.max_horizontal("source_last_seen", "target_last_seen")
                          .alias("timestamp"),
                          (pl.col("evidence_type") != "direct")
                          .alias("shared_infrastructure"))
            .sort(["source", "target", "evidence_type", "confidence"],
                  descending=[False, False, False, True])
            .with_row_index("edge_index")
            .with_columns(pl.concat_str(pl.lit("edge:"), pl.col("edge_index").cast(pl.String))
                          .alias("evidence_id"))
            .drop("edge_index", "source_last_seen", "target_last_seen"))
        edge_table.write_parquet(Path(tmp) / "sparse_edges.parquet", compression="zstd")
        dna_table = build_dna_table(normalized["transactions"], normalized["correlations"])
        dna_table.write_parquet(Path(tmp) / "wallet_dna.parquet", compression="zstd")
        dataset_hash = file_sha256(normalized["transactions"])
        data_source = data_source or os.environ.get(
            "NIRIKSHAK_DATA_SOURCE", "unlabelled_upload"
        )
        run_id = dataset_hash[:16]
        leads = leads.with_columns(
            pl.lit(data_source).alias("data_source"),
            pl.lit(dataset_hash).alias("dataset_sha256"),
            pl.lit(seed_source).alias("propagation_seed_source"),
            pl.lit("2b-1").alias("correlation_rule_version"),
            pl.lit(run_id).alias("run_id"),
            pl.struct(
                dataset_sha256=pl.lit(dataset_hash),
                model_version=pl.lit("3b-1"),
                rule_version=pl.lit("2b-1"),
                run_id=pl.lit(run_id),
                data_source=pl.lit(data_source),
            )
            .struct.json_encode()
            .alias("provenance_json"),
        ).sort(["priority_score", "wallet_address"], descending=[True, False])
        median_count = float(str(features["transaction_count"].median() or 0.0))
        leads = (
            leads.with_row_index("rank", offset=1)
            .with_columns(
                pl.concat_str(
                    [
                        pl.lit("ALT-"),
                        pl.col("rank").cast(pl.String).str.pad_start(4, "0"),
                        pl.lit("-"),
                        pl.col("wallet_address").str.slice(0, 8),
                    ]
                ).alias("alert_id"),
                pl.struct(
                    category=pl.lit("activity"),
                    feature=pl.lit("transaction_count"),
                    value=pl.col("transaction_count"),
                    baseline=pl.lit(median_count),
                    explanation=pl.format(
                        "Observed {} transactions. The dataset median is {}.",
                        pl.col("transaction_count"),
                        pl.lit(median_count),
                    ),
                )
                .struct.json_encode()
                .alias("reason"),
            )
            .with_columns(
                pl.concat_str([pl.lit("["), pl.col("reason"), pl.lit("]")]).alias(
                    "reasons_json"
                )
            )
            .drop("reason")
        )
        top_k = int(os.environ.get("NIRIKSHAK_EXPLAIN_TOP_K", str(DEFAULT_TOP_K)))
        if not 1 <= top_k <= MAX_TOP_K:
            raise ValueError("Explanation top-K must be within configured bounds")
        detail_table, importance, snapshot = generate_details(
            leads, features,
            [{"pattern_id": item.pattern_id, "pattern_type": item.pattern_type,
              "member_txids": item.member_txids,
              "member_addresses": item.member_addresses,
              "confidence": item.confidence} for item in patterns],
            normalized, Path(model_location) if model_location else None,
            top_k=top_k, run_at=datetime.now(UTC).isoformat(),
        )
        explanation_end = perf_counter()
        if stage_peaks is not None and peak_reader is not None:
            stage_peaks["explanation_and_evidence_top_k"] = peak_reader()
        detail_table.write_parquet(Path(tmp) / "alert_details.parquet", compression="zstd")
        (Path(tmp) / "feature_importance.json").write_text(
            json.dumps({"model_file_sha256": (
                json.loads((Path(model_location) / "model_card.json").read_text(encoding="utf-8"))
                ["model_file_sha256"] if model_location else None),
                "features": importance}, sort_keys=True), encoding="utf-8"
        )
        previous_path = ANALYSIS_DIR / "alert_snapshot.json"
        previous = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.is_file() else None
        changes = compare_snapshots(previous, snapshot)
        (Path(tmp) / "alert_snapshot.json").write_text(
            json.dumps(snapshot, sort_keys=True), encoding="utf-8"
        )
        (Path(tmp) / "alert_changes.json").write_text(
            json.dumps(changes, sort_keys=True), encoding="utf-8"
        )
        (Path(tmp) / "anomaly_summary.json").write_text(
            json.dumps(
                {
                    "detector_agreement_fraction": float(
                        str(anomalies["detector_agreement"].mean())
                    ),
                    "isolation_outliers": int(anomalies["is_outlier"].sum()),
                    "robust_outliers": int(anomalies["robust_is_outlier"].sum()),
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        for name, table in (
            ("features", features),
            ("anomalies", anomalies),
            ("leads", leads),
        ):
            table.write_parquet(staged[name], compression="zstd")
        pl.DataFrame(
            [
                {
                    "pattern_id": item.pattern_id,
                    "pattern_type": item.pattern_type,
                    "member_txids": item.member_txids,
                    "member_addresses": item.member_addresses,
                    "parameters_json": json.dumps(item.parameters, sort_keys=True),
                    "confidence": item.confidence,
                    "evidence_type": item.evidence_type,
                    "chain_length": item.chain_length,
                    "total_peeled": item.total_peeled,
                }
                for item in patterns
            ],
            schema={
                "pattern_id": pl.String,
                "pattern_type": pl.String,
                "member_txids": pl.List(pl.String),
                "member_addresses": pl.List(pl.String),
                "parameters_json": pl.String,
                "confidence": pl.Float64,
                "evidence_type": pl.String,
                "chain_length": pl.Int64,
                "total_peeled": pl.Float64,
            },
        ).write_parquet(Path(tmp) / "patterns.parquet", compression="zstd")
        entity_assignments.write_parquet(
            Path(tmp) / "entity_assignments.parquet", compression="zstd"
        )
        entity_profiles.write_parquet(
            Path(tmp) / "entity_profiles.parquet", compression="zstd"
        )
        inferred_change_links().write_parquet(
            Path(tmp) / "inferred_change_links.parquet", compression="zstd"
        )
        clustering_start = perf_counter()
        profiles, assignments = run_behavioral_clustering(features, leads=leads)
        clustering_ms = 1000 * (perf_counter() - clustering_start)
        assignments.write_parquet(Path(tmp) / "wallet_clusters.parquet")
        (Path(tmp) / "cluster_profiles.json").write_text(
            profiles.model_dump_json(), encoding="utf-8"
        )
        paths = get_analysis_paths()
        counts = dict(leads.group_by("risk_level").len().iter_rows())
        summary = AnalysisSummary(
            status="SUCCESS",
            analyzed_at=datetime.now(UTC).isoformat(),
            wallets_analyzed=len(features),
            anomalies_detected=int(anomalies["is_outlier"].sum()),
            critical_risk_leads=counts.get("CRITICAL", 0),
            high_risk_leads=counts.get("HIGH", 0),
            medium_risk_leads=counts.get("MEDIUM", 0),
            low_risk_leads=counts.get("LOW", 0),
            analysis_duration_seconds=perf_counter() - start,
            output_files={k: str(v) for k, v in paths.items()},
            clustering_enabled=True,
            cluster_count=profiles.total_clusters,
            clustered_wallets=len(features),
            clustering_runtime_ms=clustering_ms,
            silhouette_score_k6=profiles.diagnostics.selected_k_silhouette,
        )
        staged["summary"].write_text(summary.model_dump_json(), encoding="utf-8")
        ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
        for filename in (
            "wallet_clusters.parquet",
            "cluster_profiles.json",
            "patterns.parquet",
            "entity_assignments.parquet",
            "entity_profiles.parquet",
            "inferred_change_links.parquet",
            "anomaly_summary.json",
            "alert_details.parquet",
            "feature_importance.json",
            "alert_snapshot.json",
            "alert_changes.json",
            "sparse_edges.parquet",
            "wallet_dna.parquet",
        ):
            (Path(tmp) / filename).replace(ANALYSIS_DIR / filename)
        for key, path in staged.items():
            path.replace(paths[key])
        if stage_timings is not None:
            stage_timings.update({
                "patterns": pattern_end - start,
                "clustering": clustering_end - pattern_end,
                "features": features_end - clustering_end,
                "scoring": scoring_end - features_end,
                "explanation_and_evidence_top_k": explanation_end - scoring_end,
                "publication_and_behavioral_groups": perf_counter() - explanation_end,
            })
        if stage_peaks is not None and peak_reader is not None:
            stage_peaks["publication_and_behavioral_groups"] = peak_reader()
        return summary
