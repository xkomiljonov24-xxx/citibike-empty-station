# Citi Bike empty-station prediction (UDE5014CM Assessment 2)

Student ID 50000325. Approved project: *Short-Term Empty-Station Prediction for Citi Bike
Rebalancing Using Live GBFS Data*. Approval: Module Leader email of 12 November 2026.
Any change to the collection calendar must be approved in writing (see `docs/decisions.md`).

## What runs now (Checkpoint 1)
- `collector/` polls the public Citi Bike GBFS `station_status` feed and Open-Meteo current weather
  every 10 minutes, on a fixed grid (:00, :10, … :50 UTC). It refreshes `station_information` once a day.
- Every record is validated. Invalid records go to `rejected_records` with the reason.
- Stored with provenance: request and receipt times, HTTP status, source URL, response SHA-256,
  feed `last_updated` and the database `available_at` time.
- Tables are append-only, enforced by triggers, so earlier decision times can be reconstructed.
- No API key or account is needed.

## Setup (Docker, recommended)
```bash
cp .env.example .env
docker compose up -d --build      # starts PostgreSQL and the collector (restarts automatically)
docker compose logs -f collector  # a line should appear every 10 minutes
```
Keep the computer on and Docker running for the whole collection period. If you run a backup
collector on a second machine, set `COLLECTOR_ID=B` there and point it at the same database.

## Setup without Docker for the collector
```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
docker compose up -d db
python scripts/init_db.py
python -m collector.run           # or: python -m collector.run --once
```

## Retrieve a new record
```bash
python -m collector.queries health
python -m collector.queries latest --station <station_id>
```
Inside Docker, prefix these commands with `docker compose exec collector`.

## Fix the Manhattan cohort (once, on the first collection day)
1. Download the NYC Department of City Planning "Borough Boundaries (Clipped to Shoreline)" GeoJSON
   from NYC Open Data and save it as `data/reference/borough_boundaries.geojson`. Commit it unchanged.
2. Run `python scripts/select_cohort.py data/reference/borough_boundaries.geojson`.

## Tests
```bash
docker compose up -d db
docker compose exec db psql -U citibike -c "CREATE DATABASE citibike_test"
TEST_DATABASE_URL=postgresql://citibike:citibike@localhost:5432/citibike_test pytest -q
```
The 27 tests cover valid input, invalid input, missing fields, persistence and provenance, rejected-record
logging, duplicate polls and reports, failed requests, append-only tables and availability-time
filtering, label precedence, leakage of later data into features, model selection, the replay
guard, the hypothesis test and the dashboard. `tests/fixtures/` and `tests/synthetic.py` contain synthetic data for tests only. They are never used for analysis.

## Pipeline, models and dashboard (Checkpoints 2–4)
```bash
python scripts/run_stakeholder_queries.py                    # stakeholder queries (no psql needed)
python -m pipeline.quality_report --start 2026-12-03T05:00 --end 2026-12-05T05:00
python -m pipeline.models select    # baseline vs logistic regression vs gradient boosting (validation only)
python -m pipeline.models freeze    # writes config/frozen.json + models/frozen_model.joblib
git add config/frozen.json models/ && git commit -m "Freeze model before test" && git tag test-freeze
python -m pipeline.models replay    # offline chronological replay of the sealed test, run once
python -m app.dashboard             # http://localhost:5000 and /api/predict/<station_id>
```
- `pipeline/labels.py`: slot status, origin eligibility and the approved label precedence.
- `pipeline/features.py`: features use only rows available by each decision time.
- `pipeline/evaluate.py`: PR-AUC, ROC-AUC, Brier, hourly top-K precision and recall, unknown-alert
  share and precision bounds, and day-block bootstrap intervals.
- `pipeline/hypothesis.py`: weekday/weekend test with AR(1) GLS on calendar-day distances, plus HAC.
- `config/calendar.json`: the collection and evaluation calendar (must match the approved one).

## Data and licence
Data comes from the Citi Bike GBFS feed (operated by Lyft) under the NYC Bike Share Data License
Agreement, and from Open-Meteo (model-derived estimates, CC BY 4.0). The collected snapshot is
included only as supporting material for this non-commercial coursework study and is not offered
as a stand-alone dataset.

## Running the collector on Windows without Docker
Double-click `scripts/run_collector.bat` (or run it from a terminal). It starts collector A and restarts
it after 30 seconds if it ever exits. Keep its window open and do not run it from an IDE terminal.

## Cloud collection (used for the assessed data)
The assessed collection runs in GitHub Actions (`.github/workflows/collector.yml`) against a hosted
PostgreSQL database whose connection string is the repository secret `DATABASE_URL`. To analyse the
data locally, set `DATABASE_URL` to the same connection string. Daily backups are in the `backup`
workflow's artifacts. Everything also runs with a local PostgreSQL as described above.
