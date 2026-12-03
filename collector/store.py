"""Persistence of polls, station reports, observations and weather (append-only)."""
from datetime import datetime, timezone

import psycopg
from psycopg.types.json import Jsonb

from . import __version__
from .sources import FetchResult
from .validate import (ValidationError, validate_status_payload, validate_status_record,
                       validate_weather_payload)


def _insert_poll(cur, collector_id, feed, slot, fetch: FetchResult, n_records, n_rejected,
                 feed_last_updated=None, ttl=None, error=None):
    cur.execute(
        """INSERT INTO polls (collector_id, feed, scheduled_slot, request_sent_at,
               response_received_at, http_status, source_url, feed_last_updated,
               feed_ttl_seconds, response_sha256, n_records, n_rejected, error, collector_version)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (collector_id, feed, scheduled_slot) DO NOTHING
           RETURNING poll_id""",
        (collector_id, feed, slot, fetch.request_sent_at, fetch.response_received_at,
         fetch.http_status, fetch.url, feed_last_updated, ttl, fetch.sha256,
         n_records, n_rejected, error or fetch.error, __version__))
    row = cur.fetchone()
    return row[0] if row else None


def save_status_poll(conn: psycopg.Connection, collector_id: str, slot: datetime,
                     fetch: FetchResult, freshness_seconds: int,
                     cohort_only: bool = False) -> int | None:
    """Store one station_status poll in a single transaction. Returns poll_id or None
    if this collector already stored this slot.

    With cohort_only=True and a fixed cohort, only cohort stations are stored (to fit a
    small hosted database); the response hash in polls still covers the full payload."""
    with conn.transaction(), conn.cursor() as cur:
        if fetch.payload is None:
            return _insert_poll(cur, collector_id, "station_status", slot, fetch, 0, 0)
        try:
            stations = validate_status_payload(fetch.payload)
        except ValidationError as exc:
            return _insert_poll(cur, collector_id, "station_status", slot, fetch, 0, 0,
                                error=f"invalid payload: {exc}")

        if cohort_only:
            cur.execute("SELECT station_id FROM cohort_stations")
            cohort = {r[0] for r in cur.fetchall()}
            if cohort:
                stations = [r for r in stations
                            if isinstance(r, dict) and r.get("station_id") in cohort]

        cleaned, rejected = [], []
        for raw in stations:
            try:
                cleaned.append((validate_status_record(raw, fetch.response_received_at), raw))
            except ValidationError as exc:
                rejected.append((raw, str(exc)))

        last_updated = datetime.fromtimestamp(fetch.payload["last_updated"], tz=timezone.utc)
        poll_id = _insert_poll(cur, collector_id, "station_status", slot, fetch,
                               len(cleaned), len(rejected), last_updated, fetch.payload.get("ttl"))
        if poll_id is None:
            return None

        for raw, reason in rejected:
            sid = raw.get("station_id") if isinstance(raw, dict) else None
            cur.execute("INSERT INTO rejected_records (poll_id, station_id, reason, raw_record) "
                        "VALUES (%s,%s,%s,%s)", (poll_id, sid, reason, Jsonb(raw)))

        for rec, _raw in cleaned:
            cur.execute(
                """INSERT INTO source_reports (station_id, last_reported, num_bikes_available,
                       num_ebikes_available, num_docks_available, is_installed, is_renting,
                       is_returning, first_poll_id)
                   VALUES (%(station_id)s, %(last_reported)s, %(num_bikes_available)s,
                       %(num_ebikes_available)s, %(num_docks_available)s, %(is_installed)s,
                       %(is_renting)s, %(is_returning)s, %(poll_id)s)
                   ON CONFLICT (station_id, last_reported) DO NOTHING""",
                {**rec, "poll_id": poll_id})
            cur.execute("SELECT report_id FROM source_reports WHERE station_id=%s AND last_reported=%s",
                        (rec["station_id"], rec["last_reported"]))
            report_id = cur.fetchone()[0]
            age = int((fetch.request_sent_at - rec["last_reported"]).total_seconds())
            cur.execute(
                """INSERT INTO station_observations (poll_id, collector_id, scheduled_slot,
                       station_id, report_id, report_age_seconds, is_fresh)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (poll_id, collector_id, slot, rec["station_id"], report_id, age,
                 age <= freshness_seconds))
        return poll_id


def save_station_information(conn, collector_id, slot, fetch: FetchResult) -> int | None:
    with conn.transaction(), conn.cursor() as cur:
        stations = (fetch.payload or {}).get("data", {}).get("stations") or []
        poll_id = _insert_poll(cur, collector_id, "station_information", slot, fetch,
                               len(stations), 0)
        if poll_id is None:
            return None
        for s in stations:
            cur.execute(
                """INSERT INTO station_info_snapshots (poll_id, station_id, name, lat, lon,
                       capacity, region_id) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (poll_id, s["station_id"], s.get("name", ""), s["lat"], s["lon"],
                 s.get("capacity"), s.get("region_id")))
        return poll_id


def save_weather(conn, collector_id, slot, fetch: FetchResult) -> int | None:
    with conn.transaction(), conn.cursor() as cur:
        try:
            w = validate_weather_payload(fetch.payload) if fetch.payload else None
        except ValidationError as exc:
            return _insert_poll(cur, collector_id, "weather", slot, fetch, 0, 1, error=str(exc))
        poll_id = _insert_poll(cur, collector_id, "weather", slot, fetch, 1 if w else 0, 0)
        if poll_id is None or w is None:
            return poll_id
        cur.execute(
            """INSERT INTO weather_observations (poll_id, valid_time, interval_seconds,
                   temperature, precipitation, wind_speed, units, model_source)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (poll_id, w["valid_time"], w["interval_seconds"], w["temperature"],
             w["precipitation"], w["wind_speed"], Jsonb(w["units"]),
             "open-meteo forecast API, current (model-derived estimate)"))
        return poll_id
