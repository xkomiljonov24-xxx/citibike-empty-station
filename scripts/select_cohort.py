"""Fix the Manhattan station cohort once, from the first station_information snapshot.

Usage:
    python scripts/select_cohort.py data/reference/borough_boundaries.geojson

The boundary file is the NYC Department of City Planning "Borough Boundaries (Clipped to
Shoreline)" GeoJSON from NYC Open Data. Commit it unchanged; its SHA-256 is stored with the cohort.
"""
import hashlib
import json
import os
import sys

import psycopg
from shapely.geometry import Point, shape


def manhattan_polygon(path: str):
    with open(path, encoding="utf-8") as f:
        gj = json.load(f)
    for feat in gj["features"]:
        props = {k.lower(): v for k, v in feat["properties"].items()}
        if str(props.get("boroname", "")).lower() == "manhattan" or str(props.get("borocode")) == "1":
            return shape(feat["geometry"])
    raise SystemExit("Manhattan not found in boundary file")


def main(path: str) -> None:
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    polygon = manhattan_polygon(path)
    url = os.environ.get("DATABASE_URL", "postgresql://citibike:citibike@localhost:5432/citibike")
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cohort_stations")
        if cur.fetchone()[0]:
            raise SystemExit("Cohort already fixed; it must not be changed.")
        cur.execute("""SELECT poll_id FROM polls WHERE feed='station_information' AND n_records > 0
                       ORDER BY scheduled_slot LIMIT 1""")
        row = cur.fetchone()
        if not row:
            raise SystemExit("No station_information poll yet; run the collector first.")
        poll_id = row[0]
        cur.execute("SELECT station_id, lat, lon FROM station_info_snapshots WHERE poll_id=%s", (poll_id,))
        chosen = [sid for sid, lat, lon in cur.fetchall() if polygon.contains(Point(lon, lat))]
        for sid in chosen:
            cur.execute("""INSERT INTO cohort_stations (station_id, selected_poll_id, boundary_file,
                           boundary_sha256) VALUES (%s,%s,%s,%s)""",
                        (sid, poll_id, os.path.basename(path), digest))
        conn.commit()
    print(f"Fixed cohort: {len(chosen)} Manhattan stations from poll {poll_id} (boundary sha256 {digest[:12]}...)")


if __name__ == "__main__":
    main(sys.argv[1])
