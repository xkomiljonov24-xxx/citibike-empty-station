"""Dashboard and API for the rebalancing team: python -m app.dashboard  (http://localhost:5000)

Shows the latest top-K stations at risk of becoming empty within 60 minutes, stations already
empty, and collector health. Live predictions are archived in live_predictions and are an
operational demonstration only; the assessed evaluation is the offline replay (pipeline.models).
"""
import json
import os
import pathlib
import subprocess
from datetime import datetime, timezone

import joblib
import pandas as pd
import psycopg
from flask import Flask, abort, jsonify, render_template_string

from pipeline.features import FEATURES, build_features, load_weather
from pipeline.labels import EMPTY, complete_grid, label_origins, load_observations

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL_FILE = ROOT / "models" / "frozen_model.joblib"
DB_URL = os.environ.get("DATABASE_URL", "postgresql://citibike:citibike@localhost:5432/citibike")
K = int(os.environ.get("DISPATCH_BUDGET", "20"))
HISTORY = pd.Timedelta(days=7)

app = Flask(__name__)


def model_bundle():
    if MODEL_FILE.exists():
        return joblib.load(MODEL_FILE)
    return {"name": "baseline", "model": None}  # before freezing: historical-rate baseline


def model_version() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True).stdout.strip() or "uncommitted"
    except OSError:
        return "uncommitted"


def latest_predictions(conn, now=None):
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    obs = load_observations(conn, now - HISTORY, now, as_of=now)
    if obs.empty:
        return None, pd.DataFrame(), pd.DataFrame()
    with conn.cursor() as cur:
        cur.execute("SELECT station_id FROM cohort_stations")
        stations = [r[0] for r in cur.fetchall()]
    start = pd.to_datetime(obs["slot"], utc=True).min()
    last_slot = pd.to_datetime(obs["slot"], utc=True).max()
    grid = complete_grid(obs, stations, start, last_slot + pd.Timedelta(minutes=10))
    feats = build_features(label_origins(grid), load_weather(conn, now))
    current = feats[feats["slot"] == last_slot]
    empty_now = current[current["status"] == EMPTY][["station_id", "docks"]]
    eligible = current[current["eligible"]].copy()
    bundle = model_bundle()
    if bundle["model"] is None:
        eligible["probability"] = eligible["hist_rate"]
    else:
        eligible["probability"] = bundle["model"].predict_proba(eligible[FEATURES])[:, 1]
    ranked = eligible.sort_values("probability", ascending=False).head(K).reset_index(drop=True)
    ranked["rank"] = ranked.index + 1
    archive(conn, ranked, last_slot, now, bundle["name"])
    return last_slot, ranked, empty_now


def archive(conn, ranked, slot, now, name):
    version = model_version()
    with conn.transaction(), conn.cursor() as cur:
        for r in ranked.itertuples():
            cur.execute(
                """INSERT INTO live_predictions (decision_time, origin_slot, station_id, probability,
                       rank, model_name, model_version, inputs_available_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (origin_slot, station_id, model_version) DO NOTHING""",
                (now, slot, r.station_id, float(r.probability), int(r.rank), name, version,
                 r.available_at))


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Citi Bike rebalancing priorities</title>
<style>body{font-family:system-ui,sans-serif;margin:24px;max-width:960px}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #ddd;padding:6px;text-align:left}h2{margin-top:28px}.muted{color:#666}</style></head>
<body><h1>Rebalancing priorities (Manhattan)</h1>
<p class="muted">Latest slot: {{ slot }} UTC · model: {{ model }} · budget K={{ k }} (assumed dispatch budget)</p>
<h2>Top {{ k }} stations likely to be observed empty within 60 minutes</h2>
<table><tr><th>#</th><th>Station</th><th>Bikes</th><th>Docks</th><th>Probability</th></tr>
{% for r in ranked %}<tr><td>{{ r.rank }}</td><td>{{ r.station_id }}</td><td>{{ r.bikes|int }}</td>
<td>{{ r.docks|int }}</td><td>{{ '%.2f'|format(r.probability) }}</td></tr>{% endfor %}</table>
<h2>Already empty ({{ empty|length }})</h2>
<p>{% for r in empty %}{{ r.station_id }}{% if not loop.last %}, {% endif %}{% endfor %}</p>
<h2>Collector health</h2><ul>{% for h in health %}<li>Collector {{ h[0] }}: {{ h[2] }}/{{ h[1] }} successful polls,
last slot {{ h[3] }}</li>{% endfor %}</ul>
<p class="muted">Live predictions are archived for demonstration only and are not the assessed test.</p>
</body></html>"""


@app.route("/")
def index():
    with psycopg.connect(DB_URL) as conn:
        slot, ranked, empty_now = latest_predictions(conn)
        with conn.cursor() as cur:
            cur.execute("""SELECT collector_id, count(*), count(*) FILTER (WHERE error IS NULL),
                           max(scheduled_slot) FROM polls WHERE feed='station_status'
                           GROUP BY 1 ORDER BY 1""")
            health = cur.fetchall()
    if slot is None:
        return "No observations collected yet. Start the collector first.", 503
    return render_template_string(PAGE, slot=slot, model=model_bundle()["name"], k=K,
                                  ranked=ranked.to_dict("records"),
                                  empty=empty_now.to_dict("records"), health=health)


@app.route("/api/predict/<station_id>")
def api_predict(station_id):
    with psycopg.connect(DB_URL) as conn:
        slot, ranked, empty_now = latest_predictions(conn)
    if slot is None:
        abort(503, "no observations yet")
    if station_id in set(empty_now["station_id"]):
        return jsonify({"station_id": station_id, "slot": str(slot), "status": "already empty"})
    hit = ranked[ranked["station_id"] == station_id]
    if hit.empty:
        return jsonify({"station_id": station_id, "slot": str(slot), "in_top_k": False})
    r = hit.iloc[0]
    return jsonify({"station_id": station_id, "slot": str(slot), "in_top_k": True,
                    "rank": int(r["rank"]), "probability": round(float(r["probability"]), 4)})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")))
