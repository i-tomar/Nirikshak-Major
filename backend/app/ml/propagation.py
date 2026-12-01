"""Bounded risk diffusion across typed wallet links."""

import json
from pathlib import Path

import duckdb
import polars as pl
from app.pipeline.storage import get_parquet_paths

CONFIG = Path(__file__).resolve().parents[2] / "config" / "propagation.json"
SEEDS = Path(__file__).resolve().parents[2] / "config" / "seed_wallets.json"


def propagation_config(path: Path = CONFIG) -> dict[str, float | int]:
    """Load and validate bounded diffusion settings."""
    values = json.loads(path.read_text(encoding="utf-8"))
    keys = {
        "hop_decay",
        "max_hops",
        "confidence_floor",
        "hub_degree_cap",
        "hub_influence_cap",
        "direct_weight",
        "inferred_weight",
        "contextual_weight",
    }
    if set(values) != keys:
        raise ValueError("Invalid propagation settings")
    for name in (
        "hop_decay",
        "confidence_floor",
        "hub_influence_cap",
        "direct_weight",
        "inferred_weight",
        "contextual_weight",
    ):
        if type(values[name]) not in (float, int) or not 0 <= values[name] <= 1:
            raise ValueError(f"Invalid propagation setting: {name}")
    for name in ("max_hops", "hub_degree_cap"):
        if type(values[name]) is not int or not 1 <= values[name] <= 32:
            raise ValueError(f"Invalid propagation setting: {name}")
    if (
        not values["direct_weight"]
        > values["inferred_weight"]
        > values["contextual_weight"]
    ):
        raise ValueError("Propagation edge weights must descend by evidence quality")
    return values


def configured_seeds(path: Path = SEEDS) -> set[str]:
    """Return reviewed watch-list wallets without reading evaluation labels."""
    if not path.is_file():
        return set()
    document = json.loads(path.read_text(encoding="utf-8"))
    if set(document) != {"wallets", "description"} or not isinstance(
        document["wallets"], list
    ):
        raise ValueError("Invalid seed watch list")
    wallets = document["wallets"]
    if any(
        not isinstance(wallet, str) or not wallet or len(wallet) > 256
        for wallet in wallets
    ):
        raise ValueError("Invalid seed wallet")
    return set(wallets)


def propagate_risk(
    wallets: pl.DataFrame,
    edges: pl.DataFrame,
    seeds: set[str],
    config: dict[str, float | int] | None = None,
) -> pl.DataFrame:
    """Keep each wallet's strongest bounded path from the supplied seeds."""
    settings = propagation_config() if config is None else config
    universe = wallets.select("wallet_address").unique().sort("wallet_address")
    if not seeds or edges.is_empty():
        return universe.with_columns(
            pl.col("wallet_address")
            .is_in(sorted(seeds))
            .cast(pl.Float64)
            .alias("propagated_risk"),
            pl.when(pl.col("wallet_address").is_in(sorted(seeds)))
            .then(0)
            .otherwise(None)
            .cast(pl.Int64)
            .alias("min_hops_to_seed"),
            pl.when(pl.col("wallet_address").is_in(sorted(seeds)))
            .then(pl.concat_list("wallet_address"))
            .otherwise(pl.lit(None, dtype=pl.List(pl.String)))
            .alias("contributing_path"),
        )
    weights = {
        "direct": settings["direct_weight"],
        "inferred": settings["inferred_weight"],
        "contextual": settings["contextual_weight"],
    }
    links = (
        edges.filter(pl.col("confidence") >= settings["confidence_floor"])
        .with_columns(
            pl.col("evidence_type").replace_strict(weights, default=0.0).alias("weight")
        )
        .filter(pl.col("weight") > 0)
    )
    links = (
        pl.concat(
            [
                links.select("source", "target", "confidence", "weight"),
                links.select(
                    pl.col("target").alias("source"),
                    pl.col("source").alias("target"),
                    "confidence",
                    "weight",
                ),
            ]
        )
        .unique()
        .filter(pl.col("source") != pl.col("target"))
    )
    degrees = links.group_by("source").agg(pl.col("target").n_unique().alias("degree"))
    links = links.join(degrees, on="source").with_columns(
        pl.when(pl.col("degree") > settings["hub_degree_cap"])
        .then(
            pl.min_horizontal(pl.col("weight"), pl.lit(settings["hub_influence_cap"]))
        )
        .otherwise(pl.col("weight"))
        .alias("weight")
    )
    frontier = pl.DataFrame(
        {
            "source": sorted(seeds),
            "propagated_risk": [1.0] * len(seeds),
            "contributing_path": [[s] for s in sorted(seeds)],
        }
    )
    results = [
        frontier.rename({"source": "wallet_address"}).with_columns(
            pl.lit(0).alias("min_hops_to_seed")
        )
    ]
    for hop in range(1, int(settings["max_hops"]) + 1):
        frontier = (
            frontier.join(links, on="source")
            .filter(~pl.col("contributing_path").list.contains(pl.col("target")))
            .with_columns(
                (
                    pl.col("propagated_risk")
                    * pl.col("confidence")
                    * pl.col("weight")
                    * settings["hop_decay"]
                ).alias("propagated_risk"),
                pl.concat_list("contributing_path", "target").alias(
                    "contributing_path"
                ),
            )
            .select(
                pl.col("target").alias("source"), "propagated_risk", "contributing_path"
            )
        )
        if frontier.is_empty():
            break
        frontier = frontier.sort(
            ["source", "propagated_risk", "contributing_path"],
            descending=[False, True, False],
        ).unique(subset=["source"], keep="first", maintain_order=True)
        results.append(
            frontier.rename({"source": "wallet_address"}).with_columns(
                pl.lit(hop).alias("min_hops_to_seed")
            )
        )
    strongest = (
        pl.concat(results)
        .sort(
            [
                "wallet_address",
                "propagated_risk",
                "min_hops_to_seed",
                "contributing_path",
            ],
            descending=[False, True, False, False],
        )
        .unique(subset=["wallet_address"], keep="first", maintain_order=True)
    )
    return universe.join(strongest, on="wallet_address", how="left").with_columns(
        pl.col("propagated_risk").fill_null(0.0)
    )


def typed_wallet_edges(storage_dir: Path | None = None) -> pl.DataFrame:
    """Build direct chain edges and representative shared-infrastructure edges."""
    paths = get_parquet_paths(storage_dir)
    with duckdb.connect(":memory:") as db:
        db.read_parquet(str(paths["tx_inputs"])).create_view("inputs")
        db.read_parquet(str(paths["tx_outputs"])).create_view("outputs")
        direct = db.sql("""
            SELECT DISTINCT i.wallet_address AS source,o.wallet_address AS target,
              1.0 AS confidence,'direct' AS evidence_type
            FROM inputs i JOIN outputs o USING(txid)
            WHERE i.wallet_address<>o.wallet_address
        """).pl()
        if not paths["correlations"].exists():
            return direct
        db.read_parquet(str(paths["correlations"])).create_view("correlations")
        context = db.sql("""
            WITH members AS (
              SELECT DISTINCT target_type,target_id,wallet_address,confidence,
                row_number() OVER(PARTITION BY target_type,target_id ORDER BY wallet_address) AS rank
              FROM correlations WHERE rule_name IN ('shared_ip','shared_asn')
            )
            SELECT m.wallet_address AS source,r.wallet_address AS target,
              least(m.confidence,r.confidence) AS confidence,
              CASE WHEN m.target_type='ip' THEN 'inferred' ELSE 'contextual' END AS evidence_type
            FROM members m JOIN members r USING(target_type,target_id)
            WHERE r.rank=1 AND m.rank>1
        """).pl()
    return pl.concat([direct, context])
