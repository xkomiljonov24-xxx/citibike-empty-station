"""Retrieval of collected records.

Usage:
    python -m collector.queries latest --station <station_id>
    python -m collector.queries health
"""
import argparse

import psycopg

from .config import load_config

LATEST_SQL = """
SELECT c.scheduled_slot, c.station_id, c.num_bikes_available, c.num_docks_available,
       c.is_renting, c.is_fresh, c.last_reported, c.collector_id, p.poll_id,
       p.request_sent_at, p.response_received_at, p.source_url, p.response_sha256,
       c.available_at
FROM canonical_observations c JOIN polls p ON p.poll_id = c.poll_id
WHERE c.station_id = %s
ORDER BY c.scheduled_slot DESC LIMIT 1
"""

HEALTH_SQL = """
SELECT collector_id, count(*) AS polls,
       count(*) FILTER (WHERE http_status = 200 AND error IS NULL) AS ok,
       min(scheduled_slot), max(scheduled_slot)
FROM polls WHERE feed = 'station_status' GROUP BY collector_id ORDER BY collector_id
"""

# Rows as they were readable at a decision time: later arrivals cannot leak in.
AVAILABLE_AT_SQL = """
SELECT DISTINCT ON (o.scheduled_slot, o.station_id) o.*
FROM station_observations o
WHERE o.available_at <= %(decision_time)s
ORDER BY o.scheduled_slot, o.station_id, o.collector_id
"""


def latest(conn, station_id: str):
    with conn.cursor() as cur:
        cur.execute(LATEST_SQL, (station_id,))
        row = cur.fetchone()
        cols = [d.name for d in cur.description]
    return dict(zip(cols, row)) if row else None


def observations_available_at(conn, decision_time):
    with conn.cursor() as cur:
        cur.execute(AVAILABLE_AT_SQL, {"decision_time": decision_time})
        return cur.fetchall()


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_latest = sub.add_parser("latest")
    p_latest.add_argument("--station", required=True)
    sub.add_parser("health")
    args = parser.parse_args()

    with psycopg.connect(load_config().database_url) as conn:
        if args.cmd == "latest":
            row = latest(conn, args.station)
            print(row if row else f"No observation for station {args.station}")
        else:
            with conn.cursor() as cur:
                cur.execute(HEALTH_SQL)
                for r in cur.fetchall():
                    print(f"collector {r[0]}: {r[2]}/{r[1]} successful polls, {r[3]} .. {r[4]}")


if __name__ == "__main__":
    main()
