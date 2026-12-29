"""Complete Parquet-backed graph for datasets too large for NetworkX memory."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import networkx as nx  # type: ignore[import-untyped]

from app.pipeline.storage import get_parquet_paths
from app.schemas.graph import GraphSearchResponse, SearchResultItem

LARGE_GRAPH_THRESHOLD = 250_000


def _copy(connection: duckdb.DuckDBPyConnection, query: str,
          destination: Path, params: Sequence[object]) -> None:
    connection.execute(f"COPY ({query}) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)",
                       [*params, str(destination)])


def build_large_graph(storage_dir: str | Path | None, analysis_dir: str | Path | None,
                      graph_dir: str | Path) -> tuple["LargeGraph", dict[str, Any]]:
    """Materialize all graph nodes and deduplicated typed edges with DuckDB spill."""
    paths = get_parquet_paths(storage_dir)
    output = Path(graph_dir)
    output.mkdir(parents=True, exist_ok=True)
    edge_path = output / "graph_edges.parquet"
    node_path = output / "graph_nodes.parquet"
    temp_edges = output / "graph_edges_staged.parquet"
    temp_nodes = output / "graph_nodes_staged.parquet"
    temp_wallets = output / "graph_wallet_nodes_staged.parquet"
    leads = Path(analysis_dir) / "investigative_leads.parquet" if analysis_dir else (
        Path(__file__).resolve().parents[2] / "data" / "analysis" / "investigative_leads.parquet")
    with duckdb.connect() as connection:
        connection.execute("SET memory_limit='4GB'")
        connection.execute("SET temp_directory = ?", [str(output)])
        # Each source is a normalized table. The ranking reproduces the strongest
        # correlation per wallet-target pair in the previous DiGraph builder.
        edge_sql = """
            WITH raw AS (
                SELECT 'wallet:' || wallet_address AS source, 'tx:' || txid AS target,
                    'input' AS type, txid, timestamp, amount,
                    NULL::VARCHAR AS rule_name, 'direct' AS evidence_type,
                    NULL::DOUBLE AS confidence, NULL::BOOLEAN AS is_direct,
                    NULL::VARCHAR AS caveat, 1 AS precedence
                FROM read_parquet(?)
                UNION ALL
                SELECT 'tx:' || txid, 'wallet:' || wallet_address, 'output', txid,
                    timestamp, amount, NULL, 'direct', NULL, NULL, NULL, 2
                FROM read_parquet(?)
                UNION ALL
                SELECT DISTINCT 'wallet:' || i.wallet_address, 'wallet:' || o.wallet_address,
                    'counterparty', i.txid, i.timestamp, NULL::DOUBLE,
                    NULL, 'inferred', NULL, NULL, NULL, 3
                FROM read_parquet(?) i JOIN read_parquet(?) o USING (txid)
                WHERE i.wallet_address <> o.wallet_address
                UNION ALL
                SELECT 'tx:' || txid, 'ip:' || src_ip, 'network_observation', txid,
                    timestamp, NULL, NULL, 'contextual', NULL, NULL, NULL, 4
                FROM read_parquet(?) WHERE src_ip IS NOT NULL
                UNION ALL
                SELECT 'tx:' || txid, 'ip:' || dst_ip, 'network_observation', txid,
                    timestamp, NULL, NULL, 'contextual', NULL, NULL, NULL, 4
                FROM read_parquet(?) WHERE dst_ip IS NOT NULL
                UNION ALL
                SELECT DISTINCT 'ip:' || ip, 'asn:' || asn, 'network_observation',
                    NULL, NULL, NULL, NULL, 'contextual', NULL, NULL, NULL, 4
                FROM read_parquet(?) WHERE asn IS NOT NULL AND asn <> ''
                UNION ALL
                SELECT DISTINCT 'ip:' || ip, 'country:' || country, 'network_observation',
                    NULL, NULL, NULL, NULL, 'contextual', NULL, NULL, NULL, 4
                FROM read_parquet(?) WHERE country IS NOT NULL AND country <> ''
                UNION ALL
                SELECT 'wallet:' || wallet_address, target_type || ':' || target_id,
                    'correlation', txid, observation_timestamp, NULL,
                    rule_name, evidence_type, confidence::DOUBLE, is_direct, caveat, 5
                FROM read_parquet(?)
            ), ranked AS (
                SELECT * EXCLUDE (precedence), row_number() OVER (
                    PARTITION BY source, target
                    ORDER BY precedence DESC, confidence DESC NULLS LAST,
                             rule_name DESC NULLS LAST, txid DESC NULLS LAST
                ) AS preference FROM raw WHERE source <> target
            ) SELECT * EXCLUDE (preference) FROM ranked WHERE preference = 1
        """
        _copy(connection, edge_sql, temp_edges, [
            str(paths["tx_inputs"]), str(paths["tx_outputs"]),
            str(paths["tx_inputs"]), str(paths["tx_outputs"]),
            str(paths["network_observations"]), str(paths["network_observations"]),
            str(paths["ip_enrichment"]), str(paths["ip_enrichment"]),
            str(paths["correlations"]),
        ])
        if leads.is_file():
            wallet_query = """
                SELECT 'wallet:' || w.wallet_address AS id, 'wallet' AS type,
                    w.wallet_address AS label, l.risk_score::DOUBLE AS risk_score,
                    l.risk_level::VARCHAR AS risk_level,
                    l.anomaly_score::DOUBLE AS anomaly_score,
                    l.anomaly_percentile::DOUBLE AS anomaly_percentile,
                    l.is_outlier::BOOLEAN AS is_outlier,
                    l.alert_id::VARCHAR AS alert_id,
                    w.transaction_count::BIGINT AS transaction_count
                FROM read_parquet(?) w LEFT JOIN read_parquet(?) l USING (wallet_address)
            """
            wallet_params = [str(paths["wallets"]), str(leads)]
        else:
            wallet_query = """
                SELECT 'wallet:' || wallet_address AS id, 'wallet' AS type,
                    wallet_address AS label, NULL::DOUBLE AS risk_score,
                    NULL::VARCHAR AS risk_level, NULL::DOUBLE AS anomaly_score,
                    NULL::DOUBLE AS anomaly_percentile, NULL::BOOLEAN AS is_outlier,
                    NULL::VARCHAR AS alert_id, transaction_count::BIGINT AS transaction_count
                FROM read_parquet(?)
            """
            wallet_params = [str(paths["wallets"])]
        _copy(connection, wallet_query, temp_wallets, wallet_params)
        node_sql = """
            SELECT id, type, label, risk_score, risk_level, anomaly_score,
                anomaly_percentile, is_outlier, alert_id, transaction_count
            FROM read_parquet(?)
            UNION ALL SELECT 'tx:' || txid, 'transaction', txid,
                NULL::DOUBLE, NULL::VARCHAR, NULL::DOUBLE, NULL::DOUBLE,
                NULL::BOOLEAN, NULL::VARCHAR, NULL::BIGINT
            FROM read_parquet(?)
            UNION ALL SELECT 'ip:' || ip, 'ip', ip,
                NULL::DOUBLE, NULL::VARCHAR, NULL::DOUBLE, NULL::DOUBLE,
                NULL::BOOLEAN, NULL::VARCHAR, NULL::BIGINT
            FROM read_parquet(?)
            UNION ALL SELECT DISTINCT 'asn:' || asn, 'asn', asn,
                NULL::DOUBLE, NULL::VARCHAR, NULL::DOUBLE, NULL::DOUBLE,
                NULL::BOOLEAN, NULL::VARCHAR, NULL::BIGINT
            FROM read_parquet(?) WHERE asn IS NOT NULL AND asn <> ''
            UNION ALL SELECT DISTINCT 'country:' || country, 'country', country,
                NULL::DOUBLE, NULL::VARCHAR, NULL::DOUBLE, NULL::DOUBLE,
                NULL::BOOLEAN, NULL::VARCHAR, NULL::BIGINT
            FROM read_parquet(?) WHERE country IS NOT NULL AND country <> ''
        """
        _copy(connection, node_sql, temp_nodes, [str(temp_wallets),
            str(paths["transactions"]), str(paths["ip_enrichment"]),
            str(paths["ip_enrichment"]), str(paths["ip_enrichment"])])
        node_counts = dict(connection.execute(
            "SELECT type, count(*) FROM read_parquet(?) GROUP BY type",
            [str(temp_nodes)]).fetchall())
        edge_counts = dict(connection.execute(
            "SELECT type, count(*) FROM read_parquet(?) GROUP BY type",
            [str(temp_edges)]).fetchall())
        total_nodes = sum(node_counts.values())
        total_edges = sum(edge_counts.values())
        count_row = connection.execute(
            "SELECT count(*) FROM read_parquet(?)", [str(paths["transactions"])]).fetchone()
        if count_row is None:
            raise RuntimeError("Graph source row count unavailable")
        source_rows = int(count_row[0])
    temp_nodes.replace(node_path)
    temp_edges.replace(edge_path)
    stats: dict[str, Any] = {
        "status": "SUCCESS", "total_nodes": total_nodes, "total_edges": total_edges,
        "wallet_nodes": node_counts.get("wallet", 0),
        "transaction_nodes": node_counts.get("transaction", 0),
        "ip_nodes": node_counts.get("ip", 0), "asn_nodes": node_counts.get("asn", 0),
        "country_nodes": node_counts.get("country", 0), "entity_nodes": 0,
        "input_edges": edge_counts.get("input", 0),
        "output_edges": edge_counts.get("output", 0),
        "counterparty_edges": edge_counts.get("counterparty", 0),
        "network_observation_edges": edge_counts.get("network_observation", 0),
        "correlation_edges": edge_counts.get("correlation", 0),
        "density": round(total_edges / (total_nodes * (total_nodes - 1)), 6)
        if total_nodes > 1 else 0.0,
        "is_deterministic": True, "built_at": datetime.now(UTC).isoformat(),
        "source_dataset_records": source_rows,
        "graphml_status": "omitted_above_memory_safe_export_bound",
        "storage_mode": "complete_parquet_edge_tables",
    }
    (output / "graph_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    (output / "graph_manifest.json").write_text(json.dumps({
        "mode": "complete_parquet_edge_tables", "nodes": node_path.name,
        "edges": edge_path.name, "source_records": source_rows,
    }, sort_keys=True), encoding="utf-8")
    (output / "bitcoin_graph.json").unlink(missing_ok=True)
    (output / "bitcoin_graph.graphml").unlink(missing_ok=True)
    return LargeGraph(node_path, edge_path), stats


class LargeGraph:
    """Bounded on-demand NetworkX slices over complete Parquet node/edge tables."""

    def __init__(self, nodes: Path, edges: Path) -> None:
        self.node_path = nodes
        self.edge_path = edges
        self._local_cache: dict[tuple[str, int, int], tuple[nx.DiGraph, bool]] = {}

    def node(self, query: str) -> dict[str, Any] | None:
        candidates = [query] if ":" in query else [f"{prefix}:{query}" for prefix in
            ("wallet", "tx", "ip", "asn", "country")]
        with duckdb.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM read_parquet(?) WHERE id = ANY(?) LIMIT 1",
                [str(self.node_path), candidates]).fetchall()
            columns = [item[0] for item in connection.description]
        return dict(zip(columns, rows[0])) if rows else None

    def has_node(self, node_id: str) -> bool:
        return self.node(node_id) is not None

    def degree(self, node_id: str) -> int:
        with duckdb.connect() as connection:
            row = connection.execute(
                "SELECT count(*) FROM read_parquet(?) WHERE source=? OR target=?",
                [str(self.edge_path), node_id, node_id]).fetchone()
        return int(row[0]) if row else 0

    def in_out_degrees(self, node_id: str) -> tuple[int, int]:
        """Count complete directed edges without materializing the neighborhood."""
        with duckdb.connect() as connection:
            incoming = connection.execute(
                "SELECT count(*) FROM read_parquet(?) WHERE target=?",
                [str(self.edge_path), node_id]).fetchone()
            outgoing = connection.execute(
                "SELECT count(*) FROM read_parquet(?) WHERE source=?",
                [str(self.edge_path), node_id]).fetchone()
        return (int(incoming[0]) if incoming else 0,
                int(outgoing[0]) if outgoing else 0)

    def search(self, query: str, limit: int) -> GraphSearchResponse:
        clean = query.strip().lower()
        if not clean:
            return GraphSearchResponse(query=query, total_matches=0, results=[])
        escaped = clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with duckdb.connect() as connection:
            matches = connection.execute("""
                SELECT *, count(*) OVER () AS match_count FROM read_parquet(?)
                WHERE lower(id) LIKE ? ESCAPE '\\' OR lower(label) LIKE ? ESCAPE '\\'
                ORDER BY CASE WHEN lower(id)=? OR lower(label)=? THEN 0
                              WHEN lower(id) LIKE ? ESCAPE '\\' OR lower(label) LIKE ? ESCAPE '\\' THEN 1
                              ELSE 2 END,
                         risk_score DESC NULLS LAST, label
                LIMIT ?
            """, [str(self.node_path), f"%{escaped}%", f"%{escaped}%", clean, clean,
                  f"{escaped}%", f"{escaped}%", limit]).fetchall()
            columns = [item[0] for item in connection.description]
        result = []
        total_matches = int(matches[0][-1]) if matches else 0
        for values in matches:
            row = dict(zip(columns, values))
            label = str(row["label"])
            match = ("exact" if clean in (row["id"].lower(), label.lower())
                     else "prefix" if row["id"].lower().startswith(clean) or label.lower().startswith(clean)
                     else "substring")
            result.append(SearchResultItem(
                id=row["id"], type=row["type"], label=label, match_field=match,
                risk_score=row["risk_score"], risk_level=row["risk_level"],
                metadata={"transaction_count": row["transaction_count"]}
                if row.get("transaction_count") is not None else {},
            ))
        return GraphSearchResponse(query=query, total_matches=total_matches, results=result)

    def local_graph(self, query: str, hops: int, max_nodes: int) -> tuple[nx.DiGraph, bool]:
        """Fetch only a deterministic capped neighborhood from the complete edge table."""
        key = (query, hops, max_nodes)
        if key in self._local_cache:
            return self._local_cache[key]
        center = self.node(query)
        graph = nx.DiGraph()
        if center is None:
            return graph, False
        center_id = str(center["id"])
        visited = {center_id}
        frontier = [center_id]
        truncated = False
        with duckdb.connect() as connection:
            for _ in range(hops):
                if not frontier or len(visited) >= max_nodes:
                    break
                rows = connection.execute("""
                    SELECT source,target,type,txid,timestamp,amount,rule_name,
                           evidence_type,confidence,is_direct,caveat
                    FROM read_parquet(?) WHERE source = ANY(?) OR target = ANY(?)
                    ORDER BY source,target LIMIT ?
                """, [str(self.edge_path), frontier, frontier,
                      max_nodes * 50]).fetchall()
                next_frontier: list[str] = []
                for source, target, *_ in rows:
                    for node_id in (source, target):
                        if node_id not in visited:
                            if len(visited) >= max_nodes:
                                truncated = True
                                break
                            visited.add(node_id)
                            next_frontier.append(node_id)
                    if truncated:
                        break
                frontier = next_frontier
            nodes = connection.execute(
                "SELECT * FROM read_parquet(?) WHERE id = ANY(?)",
                [str(self.node_path), sorted(visited)]).fetchall()
            node_columns = [item[0] for item in connection.description]
            edges = connection.execute("""
                SELECT source,target,type,txid,timestamp,amount,rule_name,
                       evidence_type,confidence,is_direct,caveat
                FROM read_parquet(?) WHERE source = ANY(?) AND target = ANY(?)
            """, [str(self.edge_path), sorted(visited), sorted(visited)]).fetchall()
            edge_columns = [item[0] for item in connection.description]
        for values in nodes:
            row = dict(zip(node_columns, values))
            node_id = row.pop("id")
            graph.add_node(node_id, id=node_id, **{k: v for k, v in row.items() if v is not None})
        for values in edges:
            row = dict(zip(edge_columns, values))
            source = row.pop("source")
            target = row.pop("target")
            if source in graph and target in graph:
                graph.add_edge(source, target, **{k: v for k, v in row.items() if v is not None})
        if len(self._local_cache) >= 32:
            self._local_cache.pop(next(iter(self._local_cache)))
        self._local_cache[key] = (graph, truncated)
        return graph, truncated
