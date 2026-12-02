"""Data-quality report: python -m pipeline.quality_report [--as-of ISO_TIME] [--out reports/quality.md]

Reports raw observations, eligible origins, known and unknown labels with reasons, freshness,
missing slots and collector coverage, all as readable at `as_of`.
"""
import argparse
import os
import pathlib
from datetime import datetime, timezone

import pandas as pd
import psycopg

from .labels import complete_grid, label_origins, load_observations

DEFAULT_URL = "postgresql://citibike:citibike@localhost:5432/citibike"


def build_report(conn, start, end, as_of) -> str:
    obs = load_observations(conn, start, end, as_of)
    with conn.cursor() as cur:
        cur.execute("SELECT station_id FROM cohort_stations")
        stations = [r[0] for r in cur.fetchall()]
        cur.execute("""SELECT collector_id, count(*), count(*) FILTER (WHERE error IS NULL)
                       FROM polls WHERE feed='station_status' AND available_at <= %s
                       GROUP BY 1 ORDER BY 1""", (as_of,))
        polls = cur.fetchall()
    grid = label_origins(complete_grid(obs, stations, start, end))
    eligible = grid[grid["eligible"]]
    counts = grid["status"].value_counts()
    lines = [
        f"# Data-quality report (as of {as_of:%Y-%m-%d %H:%M} UTC)",
        "",
        f"- Period: {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC; cohort stations: {len(stations)}",
        f"- Scheduled station-slots: {len(grid)}; observed: {len(obs)}",
        f"- Slot status: " + ", ".join(f"{k} {v}" for k, v in counts.items()),
        f"- Eligible origins: {len(eligible)}",
        f"- Labels: y=1 {int((eligible['y'] == 1).sum())}, y=0 {int((eligible['y'] == 0).sum())}, "
        f"unknown {int(eligible['y'].isna().sum())}",
    ]
    reasons = eligible["unknown_reason"].value_counts()
    if len(reasons):
        lines.append("- Unknown reasons: " + ", ".join(f"{k} {v}" for k, v in reasons.items()))
    for cid, total, ok in polls:
        lines.append(f"- Collector {cid}: {ok}/{total} successful station_status polls")
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", required=True, help="UTC start, e.g. 2026-12-03T05:00")
    p.add_argument("--end", required=True)
    p.add_argument("--as-of", default=None)
    p.add_argument("--out", default="reports/quality.md")
    a = p.parse_args()
    utc = lambda s: pd.Timestamp(s, tz="UTC")
    as_of = utc(a.as_of) if a.as_of else pd.Timestamp(datetime.now(timezone.utc))
    with psycopg.connect(os.environ.get("DATABASE_URL", DEFAULT_URL)) as conn:
        text = build_report(conn, utc(a.start), utc(a.end), as_of)
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(a.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
