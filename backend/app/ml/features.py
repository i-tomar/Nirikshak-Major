"""Compute wallet features from normalized Parquet using DuckDB."""

from pathlib import Path

import duckdb
import polars as pl
from app.pipeline.storage import get_parquet_paths

NUMERICAL_FEATURE_NAMES = [
    "transaction_count",
    "input_transaction_count",
    "output_transaction_count",
    "total_input_amount",
    "total_output_amount",
    "average_transaction_amount",
    "transaction_amount_stddev",
    "wallet_degree",
    "unique_counterparty_count",
    "input_output_ratio",
    "activity_duration_seconds",
    "mean_time_gap_seconds",
    "burstiness",
    "amount_fragmentation_score",
    "unique_ip_count",
    "unique_asn_count",
    "unique_country_count",
    "network_observation_count",
    "mean_fee",
    "max_fee",
    "mean_inputs",
    "mean_outputs",
    "script_type_count",
    "night_activity_ratio",
]

ADDITIONAL_FEATURE_NAMES = [
    "distinct_counterparty_count",
    "round_amount_ratio",
    "change_output_ratio",
    "fee_rate_z_score",
    "script_type_entropy",
    "linked_ip_count",
    "shared_asn_neighbor_count",
    "direct_link_count",
    "inferred_link_count",
    "first_seen_hour",
    "entity_cluster_size",
    "entity_cluster_volume",
    "pattern_peeling",
    "pattern_coinjoin",
    "pattern_fanin",
    "pattern_fanout",
    "pattern_multihop",
    "pattern_burst",
]


def extract_wallet_features(
    storage_dir: Path | None = None,
    entity_assignments: pl.DataFrame | None = None,
    entity_profiles: pl.DataFrame | None = None,
    membership: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """Aggregate one row per wallet, ordering timestamps before computing gaps."""
    paths = get_parquet_paths(storage_dir)
    with duckdb.connect() as conn:
        conn.read_parquet(str(paths["transactions"])).create_view("tx")
        conn.read_parquet(str(paths["wallets"])).create_view("wallets")
        base = conn.sql("""
            WITH sides AS (
                SELECT txid, unnest(input_addresses) AS addr, unnest(input_amounts) AS amount FROM tx
                UNION ALL
                SELECT txid, unnest(output_addresses), unnest(output_amounts) FROM tx
            ), per_tx AS (
                SELECT addr, txid, sum(amount) AS volume FROM sides GROUP BY addr, txid
            ), events AS (
                SELECT p.*, t.* EXCLUDE (txid), epoch(timestamp::TIMESTAMPTZ) AS seconds
                FROM per_tx p JOIN tx t USING (txid)
            ), gaps AS (
                SELECT *, seconds - lag(seconds) OVER (PARTITION BY addr ORDER BY seconds, txid) AS gap
                FROM events
            ), obs AS (
                SELECT addr, count(DISTINCT ip) AS unique_ip_count FROM (
                    SELECT addr, unnest([src_ip, dst_ip]) AS ip FROM events
                ) GROUP BY addr
            ), pairs AS (
                SELECT DISTINCT unnest(input_addresses) AS source, output_addresses AS targets FROM tx
            ), directed AS (
                SELECT source, unnest(targets) AS target FROM pairs
            ), neighbors AS (
                SELECT source AS addr, target AS neighbor FROM directed
                UNION SELECT target, source FROM directed
            ), degree AS (
                SELECT addr, count(*) AS peers FROM neighbors WHERE addr <> neighbor GROUP BY addr
            ), agg AS (
                SELECT addr, avg(volume) AS average_transaction_amount,
                    stddev_pop(volume) AS transaction_amount_stddev,
                    max(seconds)-min(seconds) AS activity_duration_seconds,
                    coalesce(avg(gap),0) AS mean_time_gap_seconds,
                    coalesce((stddev_pop(gap)-avg(gap))/nullif(stddev_pop(gap)+avg(gap),0),0) AS burstiness,
                    avg(1.0 - 1.0 / greatest(output_count,1)) AS amount_fragmentation_score,
                    count(DISTINCT ASN) AS unique_asn_count, count(DISTINCT geo_country) AS unique_country_count,
                    count(*) AS network_observation_count, avg(fee) AS mean_fee, max(fee) AS max_fee,
                    avg(input_count) AS mean_inputs, avg(output_count) AS mean_outputs,
                    count(DISTINCT script_type) AS script_type_count,
                    avg((hour(timezone('UTC', timestamp::TIMESTAMPTZ)) < 6)::INT) AS night_activity_ratio
                FROM gaps GROUP BY addr
            )
            SELECT w.*, agg.* EXCLUDE (addr), obs.unique_ip_count,
                coalesce(degree.peers,0) AS wallet_degree, coalesce(degree.peers,0) AS unique_counterparty_count,
                (w.total_input_amount+0.00000001)/(w.total_output_amount+0.00000001) AS input_output_ratio
            FROM wallets w JOIN agg ON w.wallet_address=agg.addr JOIN obs USING (addr)
            LEFT JOIN degree USING (addr) ORDER BY w.wallet_address
        """).pl()
        extra = (
            conn.sql("""
            WITH events AS (
              SELECT txid,timestamp,fee,script_type,input_addresses,output_addresses,output_amounts,
                unnest(list_distinct(list_concat(input_addresses,output_addresses))) AS addr
              FROM tx
            ), script_counts AS (
              SELECT addr,script_type,count(*) AS n FROM events GROUP BY addr,script_type
            ), script_totals AS (
              SELECT addr,sum(n) AS total FROM script_counts GROUP BY addr
            ), entropy AS (
              SELECT s.addr,-sum((s.n::DOUBLE/t.total)*log2(s.n::DOUBLE/t.total)) AS script_type_entropy
              FROM script_counts s JOIN script_totals t USING (addr) GROUP BY s.addr
            ), raw AS (
              SELECT addr,
                avg(CASE WHEN len(list_filter(output_amounts, lambda x: abs(x-round(x,2))<0.00000001))>0 THEN 1.0 ELSE 0.0 END) AS round_amount_ratio,
                avg(CASE WHEN len(output_addresses)=2 AND list_contains(input_addresses,addr) THEN 1.0 ELSE 0.0 END) AS change_output_ratio,
                avg(fee) AS mean_wallet_fee,
                hour(timezone('UTC',min(timestamp::TIMESTAMPTZ))) AS first_seen_hour
              FROM events GROUP BY addr
            ), global_fee AS (
              SELECT avg(fee) AS mean_fee,stddev_pop(fee) AS fee_std FROM tx
            )
            SELECT raw.addr,(raw.mean_wallet_fee-global_fee.mean_fee)/nullif(global_fee.fee_std,0) AS fee_rate_z_score,
              raw.round_amount_ratio,raw.change_output_ratio,raw.first_seen_hour,entropy.script_type_entropy
            FROM raw CROSS JOIN global_fee LEFT JOIN entropy USING (addr)
        """)
            .pl()
            .rename({"addr": "wallet_address"})
        )
        frame = base.join(extra, on="wallet_address", how="left").with_columns(
            pl.col("unique_counterparty_count").alias("distinct_counterparty_count")
        )
        if paths["correlations"].exists():
            conn.read_parquet(str(paths["correlations"])).create_view("correlations")
            links = conn.sql("""
              SELECT wallet_address,
                count(DISTINCT CASE WHEN target_type='ip' THEN target_id END) AS linked_ip_count,
                count(DISTINCT CASE WHEN rule_name='shared_asn' THEN target_id END) AS shared_asn_neighbor_count,
                count(*) FILTER (WHERE is_direct) AS direct_link_count,
                count(*) FILTER (WHERE NOT is_direct) AS inferred_link_count
              FROM correlations GROUP BY wallet_address
            """).pl()
            frame = frame.join(links, on="wallet_address", how="left")
        else:
            frame = frame.with_columns(
                *[
                    pl.lit(0).alias(name)
                    for name in (
                        "linked_ip_count",
                        "shared_asn_neighbor_count",
                        "direct_link_count",
                        "inferred_link_count",
                    )
                ]
            )
        if entity_assignments is not None and entity_profiles is not None:
            frame = (
                frame.join(entity_assignments, on="wallet_address", how="left")
                .join(
                    entity_profiles.select(
                        "entity_cluster_id", "cluster_size", "cluster_volume"
                    ),
                    on="entity_cluster_id",
                    how="left",
                )
                .rename(
                    {
                        "cluster_size": "entity_cluster_size",
                        "cluster_volume": "entity_cluster_volume",
                    }
                )
            )
        else:
            frame = frame.with_columns(
                pl.lit(1).alias("entity_cluster_size"),
                pl.lit(0.0).alias("entity_cluster_volume"),
            )
        if membership is not None and not membership.is_empty():
            for kind in ("peeling", "coinjoin", "fanin", "fanout", "multihop", "burst"):
                frame = frame.join(
                    membership.filter(pl.col("pattern_type") == kind)
                    .select("wallet_address")
                    .with_columns(pl.lit(1).alias(f"pattern_{kind}")),
                    on="wallet_address",
                    how="left",
                )
        else:
            frame = frame.with_columns(
                *[
                    pl.lit(0).alias(f"pattern_{kind}")
                    for kind in (
                        "peeling",
                        "coinjoin",
                        "fanin",
                        "fanout",
                        "multihop",
                        "burst",
                    )
                ]
            )
        numeric = [name for name, dtype in frame.schema.items() if dtype.is_numeric()]
        return frame.with_columns(
            *[
                pl.when(pl.col(name).cast(pl.Float64).is_finite())
                .then(pl.col(name))
                .otherwise(0)
                .alias(name)
                for name in numeric
            ]
        ).fill_null(0)
