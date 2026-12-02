"""SYNTHETIC data for automated tests only. Never used for EDA, modelling or reported results.

Writes a small fake network straight into the test database with realistic available_at times.
"""
import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

START_ET = pd.Timestamp("2025-10-06 00:00", tz="America/New_York")  # Monday, no DST change


def insert_synthetic(conn, days=6, n_stations=20, seed=1, delay_s=30):
    rng = np.random.default_rng(seed)
    slots = pd.date_range(START_ET.tz_convert("UTC"), periods=days * 144, freq="10min")
    caps = rng.integers(15, 40, n_stations)
    bikes = (caps * rng.uniform(0.2, 0.8, n_stations)).astype(int)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("""INSERT INTO polls (collector_id, feed, scheduled_slot, request_sent_at,
                       response_received_at, http_status, source_url, n_records, n_rejected,
                       collector_version, available_at)
                       VALUES ('A','station_information',%s,%s,%s,200,'synthetic',%s,0,'test',%s)
                       RETURNING poll_id""", (slots[0], slots[0], slots[0], n_stations, slots[0]))
        info_poll = cur.fetchone()[0]
        for s in range(n_stations):
            cur.execute("""INSERT INTO station_info_snapshots VALUES (%s,%s,%s,40.75,-73.98,%s,'71')""",
                        (info_poll, f"S{s}", f"Synthetic {s}", int(caps[s])))
            cur.execute("""INSERT INTO cohort_stations (station_id, selected_poll_id, boundary_file,
                           boundary_sha256) VALUES (%s,%s,'synthetic','synthetic')""", (f"S{s}", info_poll))
        for slot in slots:
            hour = slot.tz_convert("America/New_York").hour
            drain = 2 if 7 <= hour <= 9 else (-1 if 16 <= hour <= 19 else 0)
            bikes = np.clip(bikes - drain + rng.integers(-2, 3, n_stations), 0, caps)
            avail = slot + pd.Timedelta(seconds=delay_s)
            cur.execute("""INSERT INTO polls (collector_id, feed, scheduled_slot, request_sent_at,
                           response_received_at, http_status, source_url, n_records, n_rejected,
                           collector_version, available_at)
                           VALUES ('A','station_status',%s,%s,%s,200,'synthetic',%s,0,'test',%s)
                           RETURNING poll_id""", (slot, slot, slot, n_stations, avail))
            poll_id = cur.fetchone()[0]
            for s in range(n_stations):
                cur.execute("""INSERT INTO source_reports (station_id, last_reported, num_bikes_available,
                               num_ebikes_available, num_docks_available, is_installed, is_renting,
                               is_returning, first_poll_id, available_at)
                               VALUES (%s,%s,%s,0,%s,true,true,true,%s,%s) RETURNING report_id""",
                            (f"S{s}", slot - pd.Timedelta(seconds=20), int(bikes[s]),
                             int(caps[s] - bikes[s]), poll_id, avail))
                rid = cur.fetchone()[0]
                cur.execute("""INSERT INTO station_observations (poll_id, collector_id, scheduled_slot,
                               station_id, report_id, report_age_seconds, is_fresh, available_at)
                               VALUES (%s,'A',%s,%s,%s,20,true,%s)""", (poll_id, slot, f"S{s}", rid, avail))
            cur.execute("""INSERT INTO polls (collector_id, feed, scheduled_slot, request_sent_at,
                           response_received_at, http_status, source_url, n_records, n_rejected,
                           collector_version, available_at)
                           VALUES ('A','weather',%s,%s,%s,200,'synthetic',1,0,'test',%s) RETURNING poll_id""",
                        (slot, slot, slot, avail))
            wp = cur.fetchone()[0]
            cur.execute("""INSERT INTO weather_observations (poll_id, valid_time, interval_seconds,
                           temperature, precipitation, wind_speed, units, model_source, available_at)
                           VALUES (%s,%s,900,12,0,10,%s,'synthetic',%s)""",
                        (wp, slot, Jsonb({"temperature_2m": "°C"}), avail))
    return slots


def synthetic_calendar():
    d = lambda days: (START_ET + pd.Timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")
    return {"collection_start": d(0), "warmup_end": d(1), "train_end": d(4),
            "validation_end": d(5), "test_end": d(6),
            "final_test_origin": (START_ET + pd.Timedelta(days=6, minutes=-70)).strftime("%Y-%m-%dT%H:%M"),
            "outcome_cutoff": d(6.1), "decision_hours_et": [6, 22],
            "dispatch_budgets": [5, 10], "primary_budget": 5}
