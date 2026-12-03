"""Persistence, provenance and retrieval tests. Need a PostgreSQL test database:
TEST_DATABASE_URL=postgresql://citibike:citibike@localhost:5432/citibike_test
"""
import json
import os
import pathlib
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from collector.queries import latest, observations_available_at
from collector.sources import FetchResult
from collector.store import save_status_poll
from scripts.init_db import init_db

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "station_status_synthetic.json"
TEST_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL not set")
SLOT = datetime(2025, 12, 6, 5, 40, tzinfo=timezone.utc)


@pytest.fixture
def conn():
    with psycopg.connect(TEST_URL, autocommit=True) as admin:
        admin.execute("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
    init_db(TEST_URL)
    with psycopg.connect(TEST_URL) as c:
        yield c


def fetch(payload=None, error=None):
    received = datetime.fromtimestamp(1765000005, tz=timezone.utc)
    return FetchResult("https://example.test/station_status.json",
                       received - timedelta(seconds=1), None if error else received,
                       None if error else 200, payload, None if error else "abc123", error)


def test_poll_is_saved_with_provenance_and_retrievable(conn):
    payload = json.loads(FIXTURE.read_text())
    poll_id = save_status_poll(conn, "A", SLOT, fetch(payload), 900)
    row = latest(conn, "TEST-1")
    assert row["poll_id"] == poll_id
    assert row["num_bikes_available"] == 5
    assert row["source_url"].endswith("station_status.json")
    assert row["response_sha256"] == "abc123"
    assert row["is_fresh"] is True
    stale = latest(conn, "TEST-2")
    assert stale["is_fresh"] is False  # reported ~33 minutes before the poll


def test_invalid_record_is_rejected_and_logged(conn):
    save_status_poll(conn, "A", SLOT, fetch(json.loads(FIXTURE.read_text())), 900)
    with conn.cursor() as cur:
        cur.execute("SELECT station_id, reason FROM rejected_records")
        rejected = cur.fetchall()
        cur.execute("SELECT count(*) FROM station_observations WHERE station_id='TEST-BAD'")
        assert cur.fetchone()[0] == 0
    assert rejected and rejected[0][0] == "TEST-BAD"


def test_duplicate_poll_and_reports_are_not_double_counted(conn):
    payload = json.loads(FIXTURE.read_text())
    assert save_status_poll(conn, "A", SLOT, fetch(payload), 900) is not None
    assert save_status_poll(conn, "A", SLOT, fetch(payload), 900) is None  # same slot again
    save_status_poll(conn, "B", SLOT, fetch(payload), 900)  # backup collector, same reports
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM source_reports")
        assert cur.fetchone()[0] == 2
        cur.execute("SELECT count(*), max(collector_id) FROM canonical_observations")
        assert cur.fetchone() == (2, "A")


def test_failed_request_is_recorded_as_gap(conn):
    poll_id = save_status_poll(conn, "A", SLOT, fetch(error="ConnectTimeout"), 900)
    with conn.cursor() as cur:
        cur.execute("SELECT error, n_records FROM polls WHERE poll_id=%s", (poll_id,))
        assert cur.fetchone() == ("ConnectTimeout", 0)


def test_tables_are_append_only(conn):
    save_status_poll(conn, "A", SLOT, fetch(json.loads(FIXTURE.read_text())), 900)
    with pytest.raises(psycopg.errors.RaiseException):
        with conn.transaction():
            conn.execute("UPDATE source_reports SET num_bikes_available = 99")


def test_records_arriving_later_are_not_visible_earlier(conn):
    save_status_poll(conn, "A", SLOT, fetch(json.loads(FIXTURE.read_text())), 900)
    before = datetime(2000, 1, 1, tzinfo=timezone.utc)
    assert observations_available_at(conn, before) == []
    assert len(observations_available_at(conn, datetime.now(timezone.utc))) == 2


def test_cohort_only_mode_stores_only_cohort_stations(conn):
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("""INSERT INTO polls (collector_id, feed, scheduled_slot, request_sent_at,
                       response_received_at, http_status, source_url, n_records, n_rejected,
                       collector_version) VALUES ('A','station_information',%s,%s,%s,200,'test',1,0,'test')
                       RETURNING poll_id""", (SLOT, SLOT, SLOT))
        info_poll = cur.fetchone()[0]
        cur.execute("""INSERT INTO cohort_stations (station_id, selected_poll_id, boundary_file,
                       boundary_sha256) VALUES ('TEST-1', %s, 'test', 'test')""", (info_poll,))
    save_status_poll(conn, "A", SLOT, fetch(json.loads(FIXTURE.read_text())), 900, cohort_only=True)
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT station_id FROM station_observations")
        assert [r[0] for r in cur.fetchall()] == ["TEST-1"]
        cur.execute("SELECT count(*) FROM rejected_records")
        assert cur.fetchone()[0] == 0  # TEST-BAD is outside the cohort
