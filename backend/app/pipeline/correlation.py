"""Deterministic wallet to network evidence joins over normalized Parquet."""

import json
import logging
import os
from ipaddress import ip_address
from pathlib import Path

import duckdb
from app.pipeline.storage import get_parquet_paths

RULE_VERSION = "1"
FIRST_RELAY_CAVEAT = "First observed relay is not necessarily the transaction origin; NAT, VPNs and relay timing obscure origin."


def correlation_window_seconds() -> int:
    """Return a bounded, configurable maximum observation delay."""
    value = int(os.getenv("NIRIKSHAK_CORRELATION_WINDOW_SECONDS", "600"))
    if not 1 <= value <= 86400:
        raise ValueError("Correlation window must be 1..86400 seconds")
    return value


def _valid_ip(value: str) -> bool:
    try:
        ip_address(value)
    except ValueError:
        return False
    return True


def correlation_limits() -> dict[str, int]:
    """Load positive integer limits and reject misspelled or missing settings."""
    path = Path(__file__).resolve().parents[2] / "config" / "correlation.json"
    limits = json.loads(path.read_text(encoding="utf-8"))
    keys = {"ip_hub_wallets", "asn_hub_wallets", "star_edges", "time_candidates"}
    if not isinstance(limits, dict) or set(limits) != keys:
        raise ValueError("Invalid correlation settings")
    if any(
        type(value) is not int or not 1 <= value <= 1_000_000
        for value in limits.values()
    ):
        raise ValueError("Correlation limits must be integers from 1 to 1000000")
    return limits


def build_correlations(
    storage_dir: str | Path | None = None, window_seconds: int | None = None
) -> int:
    """Build typed links without a Python object per observation or wallet."""
    window = correlation_window_seconds() if window_seconds is None else window_seconds
    if not 1 <= window <= 86400:
        raise ValueError("Correlation window must be 1..86400 seconds")
    limits = correlation_limits()
    paths = get_parquet_paths(storage_dir)
    for name in ("transactions", "network_observations", "tx_inputs", "tx_outputs"):
        if not paths[name].exists():
            raise FileNotFoundError("Required normalized table is missing")
    connection = duckdb.connect(":memory:")
    connection.execute("SET threads=2")
    connection.execute("SET TimeZone='UTC'")
    for name in ("transactions", "network_observations", "tx_inputs", "tx_outputs"):
        connection.read_parquet(str(paths[name])).create_view(name)
    if paths["ip_enrichment"].exists():
        connection.read_parquet(str(paths["ip_enrichment"])).create_view(
            "ip_enrichment"
        )
    else:
        connection.execute("CREATE TEMP TABLE ip_enrichment(ip VARCHAR, asn VARCHAR)")
    connection.execute("""
        CREATE TEMP TABLE wallet_events AS
        SELECT DISTINCT txid, wallet_address, try_cast(timestamp AS TIMESTAMPTZ) AS event_time
        FROM (
          SELECT txid, wallet_address, timestamp FROM tx_inputs
          UNION ALL SELECT txid, wallet_address, timestamp FROM tx_outputs
        )
    """)
    connection.execute(
        "CREATE TEMP VIEW transaction_events AS SELECT DISTINCT txid, event_time FROM wallet_events"
    )
    # Older normalized fixtures omit ports. Validate supplied values on either side.
    network = connection.table("network_observations")
    for column in ("src_port", "dst_port"):
        if column not in network.columns:
            network = network.project(
                "*, NULL::VARCHAR AS src_port"
                if column == "src_port"
                else "*, NULL::VARCHAR AS dst_port"
            )
    network.create_view("network_with_ports")
    connection.create_function("valid_ip", _valid_ip)
    connection.execute("""
        CREATE TEMP TABLE valid_ips AS
        SELECT ip FROM (SELECT src_ip AS ip FROM network_with_ports
                        UNION SELECT dst_ip FROM network_with_ports) WHERE valid_ip(ip)
    """)
    connection.execute("""
        CREATE TEMP TABLE observations AS
        SELECT row_number() OVER (ORDER BY timestamp, coalesce(txid,''), src_ip, dst_ip, ASN) AS observation_id,
          txid AS observation_txid, try_cast(timestamp AS TIMESTAMPTZ) AS observed_at,
          src_ip, dst_ip, ASN
        FROM (SELECT DISTINCT txid,timestamp,
            CASE WHEN src_ip IN (SELECT ip FROM valid_ips) AND
              (src_port IS NULL OR try_cast(src_port AS BIGINT) BETWEEN 1 AND 65535)
              THEN src_ip END AS src_ip,
            CASE WHEN dst_ip IN (SELECT ip FROM valid_ips) AND
              (dst_port IS NULL OR try_cast(dst_port AS BIGINT) BETWEEN 1 AND 65535)
              THEN dst_ip END AS dst_ip, ASN FROM network_with_ports)
        WHERE try_cast(timestamp AS TIMESTAMPTZ) IS NOT NULL
    """)
    connection.execute("""
        CREATE TEMP TABLE ordered_events AS
        SELECT *,row_number() OVER (ORDER BY event_time,txid) AS pos
        FROM transaction_events WHERE event_time IS NOT NULL
    """)
    connection.execute(
        """
        CREATE TEMP TABLE time_ranges AS
        WITH moments AS (
          SELECT event_time,max(pos) AS last_pos FROM ordered_events GROUP BY event_time
        ), missing_ids AS (
          SELECT observation_id,observed_at,observed_at - ? * INTERVAL '1 second' AS earliest
          FROM observations WHERE observation_txid IS NULL OR observation_txid=''
        )
        SELECT o.observation_id,hi.last_pos,hi.last_pos-coalesce(lo.last_pos,0) AS candidates
        FROM missing_ids o ASOF JOIN moments hi ON o.observed_at >= hi.event_time
        ASOF LEFT JOIN moments lo ON o.earliest > lo.event_time
    """,
        [window],
    )
    connection.execute(
        """
        CREATE TEMP TABLE matched AS
        SELECT w.wallet_address, w.txid, o.observation_txid, o.observation_id,
          o.observed_at, o.src_ip, o.dst_ip, o.ASN,
          'txid_join' AS match_rule, 0 AS window_seconds, 0.95 AS confidence, true AS is_direct
        FROM observations o JOIN wallet_events w ON o.observation_txid = w.txid
        UNION ALL
        SELECT w.wallet_address, w.txid, o.observation_txid, o.observation_id,
          o.observed_at, o.src_ip, o.dst_ip, o.ASN,
          'asof_window' AS match_rule, ? AS window_seconds, 0.55 AS confidence, false AS is_direct
        FROM time_ranges r
        CROSS JOIN LATERAL range(r.last_pos-least(r.candidates,?)+1,r.last_pos+1) positions(pos)
        JOIN ordered_events e USING(pos)
        JOIN observations o ON o.observation_id=r.observation_id
        JOIN wallet_events w ON e.txid = w.txid
    """,
        [window, limits["time_candidates"]],
    )
    connection.execute("""
        CREATE TEMP TABLE links AS
        SELECT DISTINCT wallet_address, txid, observation_txid, observation_id, observed_at,
          src_ip AS target_id, 'ip' AS target_type, match_rule, window_seconds, confidence, is_direct, true AS is_src
        FROM matched WHERE src_ip IS NOT NULL AND src_ip <> ''
        UNION
        SELECT DISTINCT wallet_address, txid, observation_txid, observation_id, observed_at,
          dst_ip, 'ip', match_rule, window_seconds, confidence, is_direct, false
        FROM matched WHERE dst_ip IS NOT NULL AND dst_ip <> ''
        UNION
        SELECT DISTINCT m.wallet_address, m.txid, m.observation_txid, m.observation_id, m.observed_at,
          coalesce(e.asn, m.ASN), 'asn', m.match_rule, m.window_seconds, m.confidence * 0.8, false, false
        FROM matched m LEFT JOIN ip_enrichment e ON m.src_ip=e.ip
        WHERE m.src_ip IS NOT NULL AND coalesce(e.asn, m.ASN) IS NOT NULL AND coalesce(e.asn, m.ASN) <> ''
        UNION
        SELECT DISTINCT m.wallet_address, m.txid, m.observation_txid, m.observation_id, m.observed_at,
          e.asn, 'asn', m.match_rule, m.window_seconds, m.confidence * 0.8, false, false
        FROM matched m JOIN ip_enrichment e ON m.dst_ip=e.ip
        WHERE e.asn IS NOT NULL AND e.asn <> ''
    """)
    connection.execute("""
        CREATE TEMP VIEW annotated AS
        SELECT l.*,coalesce(r.candidates,0) AS candidates,
          dense_rank() OVER (PARTITION BY txid,match_rule ORDER BY is_src DESC,observed_at,l.observation_id) AS relay_order
        FROM links l LEFT JOIN time_ranges r USING(observation_id)
    """)
    connection.execute("""
        CREATE TEMP TABLE representatives AS
        WITH recent AS (
          SELECT *,count(*) OVER (PARTITION BY target_type,target_id,wallet_address) AS evidence_rows
          FROM links QUALIFY row_number() OVER (
            PARTITION BY target_type,target_id,wallet_address
            ORDER BY observed_at DESC,txid,observation_id,is_src DESC
          )=1
        )
        SELECT *,count(*) OVER group_window AS wallets,
          row_number() OVER (group_window ORDER BY observed_at DESC,wallet_address) AS spoke
        FROM recent WINDOW group_window AS (PARTITION BY target_type,target_id)
    """)
    connection.execute(
        """
        CREATE TEMP TABLE shared AS
        SELECT * FROM representatives WHERE wallets>1 AND spoke<=?
        AND wallets<=CASE WHEN target_type='ip' THEN ? ELSE ? END
    """,
        [limits["star_edges"], limits["ip_hub_wallets"], limits["asn_hub_wallets"]],
    )
    connection.execute("SET threads=1")
    connection.execute(
        """
        COPY (
          SELECT wallet_address, target_type, target_id, txid, observation_txid,
            strftime(observed_at, '%Y-%m-%dT%H:%M:%S.%fZ') AS observation_timestamp,
            match_rule AS rule_name, ? AS rule_version, window_seconds,
            CASE WHEN target_type='asn' THEN 'contextual' WHEN is_direct THEN 'direct' ELSE 'inferred' END AS evidence_type,
            CASE WHEN hub.target_id IS NOT NULL THEN confidence * 0.5 ELSE confidence END AS confidence,
            is_direct, CASE WHEN candidates > ? THEN 'MANY_CANDIDATES'
              WHEN hub.target_id IS NOT NULL
              THEN 'COMMON_INFRASTRUCTURE' ELSE 'Observed network infrastructure is not proof of wallet control.' END AS caveat,
            'unlabelled_upload' AS data_source
          FROM annotated LEFT JOIN (
            SELECT DISTINCT target_type,target_id FROM representatives
            WHERE wallets>CASE WHEN target_type='ip' THEN ? ELSE ? END
          ) hub USING(target_type,target_id)
          UNION ALL
          SELECT wallet_address, target_type, target_id, txid, observation_txid,
            strftime(observed_at, '%Y-%m-%dT%H:%M:%S.%fZ'),
            CASE WHEN target_type='ip' THEN 'shared_ip' ELSE 'shared_asn' END,
            ?, window_seconds, 'inferred', least(confidence, 0.45), false,
            'Shared infrastructure may serve unrelated users.', 'unlabelled_upload'
          FROM shared
          UNION ALL
          SELECT wallet_address, target_type, target_id, txid, observation_txid,
            strftime(observed_at, '%Y-%m-%dT%H:%M:%S.%fZ'),
            'first_seen_relay', ?, window_seconds, 'contextual', least(confidence, 0.30), false,
            ?, 'unlabelled_upload'
          FROM annotated WHERE target_type='ip' AND is_src AND relay_order=1 AND match_rule='txid_join'
          ORDER BY wallet_address, target_type, target_id, txid, rule_name, observation_timestamp, observation_txid, caveat, confidence, is_direct
        ) TO ? (FORMAT PARQUET, COMPRESSION ZSTD)
    """,
        [
            RULE_VERSION,
            limits["time_candidates"],
            limits["ip_hub_wallets"],
            limits["asn_hub_wallets"],
            RULE_VERSION,
            RULE_VERSION,
            FIRST_RELAY_CAVEAT,
            str(paths["correlations"]),
        ],
    )
    count = connection.execute(
        "SELECT count(*) FROM read_parquet(?)", [str(paths["correlations"])]
    ).fetchone()
    suppressed = {"shared_ip": 0, "shared_asn": 0}
    for kind, n in connection.execute("""
        SELECT target_type,sum(evidence_rows) - (SELECT count(*) FROM shared s
          WHERE s.target_type=r.target_type)
        FROM representatives r WHERE wallets>1 GROUP BY target_type
    """).fetchall():
        suppressed["shared_" + kind] = int(n)
    overflow = connection.execute(
        "SELECT coalesce(sum(greatest(candidates-?,0)),0) FROM time_ranges",
        [limits["time_candidates"]],
    ).fetchone()
    omitted_candidates = int(overflow[0]) if overflow else 0
    suppressed["asof_window"] = 0
    if omitted_candidates:
        # Prefix sums count omitted wallet links without expanding omitted pairs.
        omitted = connection.execute(
            """
            WITH sizes AS (
              SELECT txid,count(*) AS wallets FROM wallet_events GROUP BY txid
            ), prefix AS (
              SELECT pos,sum(wallets) OVER (ORDER BY pos) AS wallets
              FROM ordered_events JOIN sizes USING(txid)
            ), omitted_ranges AS (
              SELECT observation_id,last_pos-candidates AS start_pos,last_pos-? AS end_pos
              FROM time_ranges WHERE candidates>?
            ), targets AS (
              SELECT o.observation_id,o.src_ip,o.dst_ip,
                CASE WHEN o.src_ip IS NOT NULL THEN nullif(coalesce(src.asn,o.ASN),'') END AS src_asn,
                nullif(dst.asn,'') AS dst_asn
              FROM observations o JOIN omitted_ranges USING(observation_id)
              LEFT JOIN ip_enrichment src ON src.ip=o.src_ip
              LEFT JOIN ip_enrichment dst ON dst.ip=o.dst_ip
            )
            SELECT sum((hi.wallets-coalesce(lo.wallets,0)) *
              (cast(src_ip IS NOT NULL AS INT)+cast(dst_ip IS NOT NULL AS INT)
               +cast(src_asn IS NOT NULL AS INT)
               +cast(dst_asn IS NOT NULL AND dst_asn IS DISTINCT FROM src_asn AS INT)))
            FROM omitted_ranges r JOIN targets USING(observation_id)
            JOIN prefix hi ON hi.pos=r.end_pos LEFT JOIN prefix lo ON lo.pos=r.start_pos
        """,
            [limits["time_candidates"], limits["time_candidates"]],
        ).fetchone()
        suppressed["asof_window"] = int(omitted[0]) if omitted and omitted[0] else 0
    suppressed.update(txid_join=0, first_seen_relay=0)
    logging.getLogger(__name__).info(
        "Correlation run summary %s",
        {
            "suppressed_links_per_rule": suppressed,
            "suppressed_transaction_candidates": omitted_candidates,
        },
    )
    connection.close()
    return int(count[0]) if count else 0
