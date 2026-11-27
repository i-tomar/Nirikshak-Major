"""Infer behavioral similarity from measured wallet features."""

from pathlib import Path

import numpy as np
import polars as pl
from app.ml.features import NUMERICAL_FEATURE_NAMES
from app.ml.patterns import PatternEvidence
from app.pipeline.storage import get_parquet_paths
from app.schemas.clustering import (
    ClusteringDiagnostics,
    ClusterProfile,
    ClusterProfilesResponse,
    SimilarWallet,
    SimilarWalletsResponse,
    WalletClusterDetailResponse,
)
from sklearn.cluster import KMeans  # type: ignore[import-untyped]  # scikit-learn has no typing marker.
from sklearn.decomposition import PCA  # type: ignore[import-untyped]  # scikit-learn has no typing marker.
from sklearn.metrics import silhouette_score  # type: ignore[import-untyped]  # scikit-learn has no typing marker.
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]  # threadpoolctl has no typing marker.

BASE = Path(__file__).resolve().parents[2] / "data" / "analysis"
EXCLUDED_FEATURE_NAMES = {"wallet_degree", "amount_fragmentation_score"}
CLUSTER_FEATURE_NAMES = [
    f for f in NUMERICAL_FEATURE_NAMES if f not in EXCLUDED_FEATURE_NAMES
]


def build_entity_clusters(
    storage_dir: Path | None = None,
    patterns: list[PatternEvidence] | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Union common inputs, excluding every CoinJoin-like transaction."""
    import duckdb

    paths = get_parquet_paths(storage_dir)
    excluded = {
        txid
        for item in (patterns or [])
        if item.pattern_type == "coinjoin"
        for txid in item.member_txids
    }
    parent: dict[str, str] = {}

    def root(address: str) -> str:
        parent.setdefault(address, address)
        while parent[address] != address:
            parent[address] = parent[parent[address]]
            address = parent[address]
        return address

    with duckdb.connect(":memory:") as db:
        db.read_parquet(str(paths["tx_inputs"])).create_view("tx_inputs")
        groups = db.execute("""SELECT txid,list(DISTINCT wallet_address ORDER BY wallet_address)
          FROM tx_inputs GROUP BY txid HAVING count(DISTINCT wallet_address)>1""").fetchall()
    for txid, addresses in groups:
        if txid in excluded:
            continue
        first = root(addresses[0])
        for address in addresses[1:]:
            other = root(address)
            if first != other:
                keep, drop = sorted((first, other))
                parent[drop] = keep
                first = keep
    members = pl.DataFrame(
        {
            "wallet_address": sorted(parent),
            "entity_root": [root(address) for address in sorted(parent)],
        },
        schema={"wallet_address": pl.String, "entity_root": pl.String},
    )
    wallets = (
        pl.scan_parquet(paths["wallets"])
        .select(
            "wallet_address",
            "total_input_amount",
            "total_output_amount",
            "first_seen",
            "last_seen",
        )
        .collect()
    )
    assignments = (
        wallets.join(members, on="wallet_address", how="left")
        .with_columns(pl.coalesce("entity_root", "wallet_address").alias("entity_root"))
        .with_columns(
            pl.concat_str(
                [pl.lit("ec-"), pl.col("entity_root").hash(seed=42).cast(pl.String)]
            ).alias("entity_cluster_id")
        )
    )
    profiles = (
        assignments.group_by("entity_cluster_id")
        .agg(
            pl.len().alias("cluster_size"),
            (
                pl.col("total_input_amount").sum() + pl.col("total_output_amount").sum()
            ).alias("cluster_volume"),
            pl.col("first_seen").min().alias("first_seen"),
            pl.col("last_seen").max().alias("last_seen"),
        )
        .sort("entity_cluster_id")
    )
    with duckdb.connect(":memory:") as db:
        db.register(
            "assignments", assignments.select("wallet_address", "entity_cluster_id")
        )
        db.read_parquet(str(paths["network_observations"])).create_view(
            "network_observations"
        )
        db.read_parquet(str(paths["tx_inputs"])).create_view("tx_inputs")
        db.read_parquet(str(paths["tx_outputs"])).create_view("tx_outputs")
        context = db.sql("""
            SELECT a.entity_cluster_id,mode(n.ASN) AS dominant_asn,
              mode(n.geo_country) AS dominant_country
            FROM assignments a JOIN (
              SELECT txid,wallet_address FROM tx_inputs
              UNION SELECT txid,wallet_address FROM tx_outputs
            ) w USING (wallet_address)
            JOIN network_observations n USING (txid)
            GROUP BY a.entity_cluster_id
        """).pl()
    profiles = profiles.join(context, on="entity_cluster_id", how="left").with_columns(
        (
            pl.col("last_seen").str.to_datetime(strict=False).dt.epoch("s")
            - pl.col("first_seen").str.to_datetime(strict=False).dt.epoch("s")
        )
        .fill_null(0)
        .alias("time_span_seconds")
    )
    return assignments.select("wallet_address", "entity_cluster_id"), profiles


def inferred_change_links(storage_dir: Path | None = None) -> pl.DataFrame:
    """Return possible change outputs separately from common-input clusters."""
    import duckdb

    path = get_parquet_paths(storage_dir)["transactions"]
    with duckdb.connect(":memory:") as db:
        db.read_parquet(str(path)).create_view("tx")
        return db.sql("""
            SELECT txid,input_addresses[1] AS source_wallet,
              CASE WHEN output_amounts[1]>=output_amounts[2] THEN output_addresses[1] ELSE output_addresses[2] END AS candidate_change_wallet,
              0.35 AS confidence,'inferred' AS evidence_type
            FROM tx WHERE input_count=1 AND output_count=2
              AND greatest(output_amounts[1],output_amounts[2])/nullif(total_output_amount,0)>=0.7
        """).pl()


def similar_entity_suggestions(
    cluster_id: str,
    assignments: pl.DataFrame,
    storage_dir: Path | None = None,
    top_n: int = 5,
    seed: int = 42,
) -> list[dict[str, str | float]]:
    """Embed the full directed cluster graph with two seeded random-walk steps."""
    import duckdb
    from scipy.sparse import csr_matrix  # type: ignore[import-untyped]  # SciPy has no bundled marker.

    if top_n < 1 or top_n > 50:
        raise ValueError("top_n out of bounds")
    paths = get_parquet_paths(storage_dir)
    with duckdb.connect(":memory:") as db:
        db.register("assignments", assignments)
        db.read_parquet(str(paths["tx_inputs"])).create_view("tx_inputs")
        db.read_parquet(str(paths["tx_outputs"])).create_view("tx_outputs")
        edges = db.sql("""
            SELECT DISTINCT a.entity_cluster_id AS source_cluster,
              b.entity_cluster_id AS target_cluster
            FROM tx_inputs i JOIN tx_outputs o USING (txid)
            JOIN assignments a ON a.wallet_address=i.wallet_address
            JOIN assignments b ON b.wallet_address=o.wallet_address
            WHERE a.entity_cluster_id<>b.entity_cluster_id
        """).fetchall()
    nodes = sorted(assignments["entity_cluster_id"].unique().to_list())
    if cluster_id not in nodes or not edges:
        return []
    ids = {name: index for index, name in enumerate(nodes)}
    row = np.fromiter((ids[source] for source, _ in edges), dtype=np.int64)
    col = np.fromiter((ids[target] for _, target in edges), dtype=np.int64)
    adjacency = csr_matrix(
        (np.ones(len(edges)), (row, col)), shape=(len(nodes), len(nodes))
    )
    degree = np.asarray(adjacency.sum(axis=1)).ravel()
    degree[degree == 0] = 1
    transition = adjacency.multiply(1.0 / degree[:, None]).tocsr()
    rng = np.random.default_rng(seed)
    projection = rng.standard_normal((len(nodes), 12))
    embedding = transition @ (transition @ projection)
    target = ids[cluster_id]
    norms = np.linalg.norm(embedding, axis=1)
    target_norm = norms[target]
    if target_norm == 0:
        return []
    similarity = (embedding @ embedding[target]) / np.maximum(
        norms * target_norm, 1e-12
    )
    reachable = set(row[row == target].tolist())
    reachable.update(col[row == target].tolist())
    neighbors = adjacency.getrow(target).indices
    for neighbor in neighbors:
        reachable.update(adjacency.getrow(int(neighbor)).indices.tolist())
    reachable.discard(target)
    order = sorted(reachable, key=lambda index: (-similarity[index], nodes[index]))[
        :top_n
    ]
    return [
        {
            "entity_cluster_id": nodes[index],
            "similarity": float(similarity[index]),
            "evidence_type": "inferred",
        }
        for index in order
    ]


def prepare_clustering_matrix(
    features: pl.DataFrame,
) -> tuple[list[str], np.ndarray, list[str]]:
    names = CLUSTER_FEATURE_NAMES
    matrix = features.select(names).to_numpy().astype(float)
    if not np.isfinite(matrix).all():
        raise ValueError("Non-finite clustering feature")
    for i, name in enumerate(names):
        if name == "input_output_ratio":
            matrix[:, i] = np.clip(np.log10(np.maximum(matrix[:, i], 1e-8)), -3, 3)
        elif name not in {"burstiness", "night_activity_ratio"}:
            matrix[:, i] = np.log1p(matrix[:, i])
    return features["wallet_address"].to_list(), matrix, names


def run_behavioral_clustering(
    features: pl.DataFrame, random_state: int = 42, leads: pl.DataFrame | None = None
) -> tuple[ClusterProfilesResponse, pl.DataFrame]:
    """Fit up to six groups and measure separation on a deterministic sample."""
    addresses, matrix, names = prepare_clustering_matrix(features)
    k = min(6, len(np.unique(matrix, axis=0)))
    if not k:
        raise ValueError("No wallets available for clustering")
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=k, n_init=10, random_state=random_state).fit(matrix)
        labels = model.labels_
        distances = np.linalg.norm(matrix - model.cluster_centers_[labels], axis=1)
        coords = np.zeros((len(matrix), 2))
        if len(matrix) > 1:
            coords[:] = PCA(n_components=2, svd_solver="full").fit_transform(matrix)
        silhouette = None
        if 1 < k < len(matrix):
            silhouette = float(
                silhouette_score(
                    matrix,
                    labels,
                    sample_size=min(len(matrix), 2000),
                    random_state=random_state,
                )
            )
    profiles = []
    for group, center in enumerate(model.cluster_centers_):
        mask = labels == group
        changes = (center - matrix.mean(axis=0)) / np.maximum(matrix.std(axis=0), 1e-9)
        traits = [names[i] for i in np.argsort(-np.abs(changes), kind="stable")[:3]]
        members = features.filter(pl.Series(mask))
        measurements = (
            leads
            if leads is not None
            else pl.read_parquet(BASE / "investigative_leads.parquet")
        )
        matched = measurements.join(
            members.select("wallet_address"), on="wallet_address", how="semi"
        )
        profiles.append(
            ClusterProfile(
                cluster_id=group,
                label=f"Behavioral group {group + 1}",
                description=f"Inferred group differentiated by {', '.join(traits)}.",
                wallet_count=len(members),
                average_risk_score=float(str(matched["risk_score"].mean() or 0.0)),
                anomaly_rate=float(str(matched["is_outlier"].mean() or 0.0)),
                centroid_distance_mean=distances[mask].mean(),
                centroid_distance_median=np.median(distances[mask]),
                top_differentiating_features=traits,
                centroid_summary=dict(zip(names, center.tolist(), strict=True)),
            )
        )
    assignments = pl.DataFrame(
        {
            "wallet_address": addresses,
            "cluster_id": labels,
            "cluster_label": [profiles[i].label for i in labels],
            "distance_to_centroid": distances,
            "pca_x": coords[:, 0],
            "pca_y": coords[:, 1],
        }
    )
    return ClusterProfilesResponse(
        total_clusters=k,
        total_wallets=len(matrix),
        clustering_algorithm="KMeans",
        clusters=profiles,
        diagnostics=ClusteringDiagnostics(
            k_values=[k],
            inertias={str(k): model.inertia_},
            selected_k=k,
            silhouette_scores={str(k): silhouette} if silhouette is not None else {},
            selected_k_silhouette=silhouette,
        ),
    ), assignments


def load_cluster_assignments() -> pl.DataFrame:
    return pl.read_parquet(BASE / "wallet_clusters.parquet")


def load_cluster_profiles() -> ClusterProfilesResponse:
    return ClusterProfilesResponse.model_validate_json(
        (BASE / "cluster_profiles.json").read_bytes()
    )


def get_wallet_cluster(wallet: str) -> WalletClusterDetailResponse | None:
    rows = load_cluster_assignments().filter(pl.col("wallet_address") == wallet)
    if rows.is_empty():
        return None
    row = rows.row(0, named=True)
    profile = load_cluster_profiles().clusters[row["cluster_id"]]
    return WalletClusterDetailResponse(**row, cluster_profile=profile)


def find_similar_wallets(wallet: str, top_n: int = 5) -> SimilarWalletsResponse:
    target = get_wallet_cluster(wallet)
    if target is None:
        raise KeyError(wallet)
    addresses, matrix, names = prepare_clustering_matrix(
        pl.read_parquet(BASE / "wallet_features.parquet")
    )
    delta = np.abs(matrix - matrix[addresses.index(wallet)])
    distances = np.linalg.norm(delta, axis=1)
    order = np.lexsort((addresses, distances))
    assignments = {
        r["wallet_address"]: r for r in load_cluster_assignments().iter_rows(named=True)
    }
    candidates = [i for i in order if addresses[i] != wallet][:top_n]
    results = []
    for i in candidates:
        similarity = 1.0 / (1.0 + distances[i])
        results.append(
            SimilarWallet(
                **assignments[addresses[i]],
                similarity_score=similarity,
                similarity_percent=100 * similarity,
                shared_behavioral_traits=[
                    names[j] for j in np.argsort(delta[i], kind="stable")[:3]
                ],
            )
        )
    return SimilarWalletsResponse(
        target_wallet=wallet,
        target_cluster_id=target.cluster_id,
        target_cluster_label=target.cluster_label,
        total_candidates=len(matrix) - 1,
        returned_count=len(results),
        similar_wallets=results,
    )
