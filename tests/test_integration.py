"""End-to-end tests on SYNTHETIC data: features, model selection, hypothesis and dashboard."""
import os

import numpy as np
import pandas as pd
import psycopg
import pytest

from pipeline import hypothesis, models
from pipeline.features import FEATURES
from tests.synthetic import insert_synthetic, synthetic_calendar
from scripts.init_db import init_db

TEST_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def conn():
    with psycopg.connect(TEST_URL, autocommit=True) as admin:
        admin.execute("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
    init_db(TEST_URL)
    with psycopg.connect(TEST_URL) as c:
        insert_synthetic(c)
        yield c


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr(models, "CAL", synthetic_calendar())


def test_features_do_not_change_when_later_data_is_added(conn):
    """Leakage check: features for day 3 are identical whether or not later days are loaded."""
    day3 = models.ts("warmup_end") + pd.Timedelta(days=2)
    short = models.load_frame(conn, day3 + pd.Timedelta(days=1), as_of=day3 + pd.Timedelta(days=1))
    long = models.load_frame(conn, models.ts("test_end"), as_of=models.ts("test_end"))
    pick = lambda df: df[(df["slot"] >= day3) & (df["slot"] < day3 + pd.Timedelta(hours=20))] \
        .set_index(["slot", "station_id"])[FEATURES].sort_index()
    pd.testing.assert_frame_equal(pick(short), pick(long))


def test_model_selection_runs_and_reports_alert_metrics(conn, tmp_path):
    best, results, _ = models.select(conn, out_dir=tmp_path)
    assert best in {"baseline", "logistic", "gboost"}
    for name in ("baseline", "logistic", "gboost"):
        assert 0 <= results[name]["pr_auc"] <= 1
        alerts = results[name]["alerts"][5]
        assert alerts["decisions"] == 17  # hourly 06:00-22:00 on the single validation day
        assert 0 <= alerts["unknown_alert_share"] <= 1
        assert alerts["precision_lower"] <= alerts["precision_upper"]


def test_replay_refuses_without_freeze(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(models, "FROZEN", tmp_path / "missing.json")
    with pytest.raises(SystemExit):
        models.replay(conn, out_dir=tmp_path)


def test_hypothesis_uses_calendar_gaps():
    days = pd.date_range("2026-11-19", "2026-12-06").date
    df = pd.DataFrame({"day_et": days})
    df = df[~df["day_et"].isin(hypothesis.EXCLUDED)].reset_index(drop=True)
    df["weekend"] = pd.to_datetime(df["day_et"]).dt.dayofweek.ge(5).astype(int)
    rng = np.random.default_rng(0)
    df["empty_share"] = 0.10 + 0.03 * df["weekend"] + rng.normal(0, 0.01, len(df))
    gls = hypothesis.gls_ar1(df)
    hac = hypothesis.ols_hac(df)
    assert gls["n_days"] == 16 and gls["n_weekend_days"] == 6
    assert gls["ci95"][0] < gls["weekend_effect"] < gls["ci95"][1]
    assert np.isfinite(hac["p_value"])


def test_dashboard_shows_priorities_and_updates_after_new_record(conn, monkeypatch):
    from app import dashboard
    monkeypatch.setattr(dashboard, "DB_URL", TEST_URL)
    end = models.ts("test_end")
    monkeypatch.setattr(dashboard, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: end.to_pydatetime())}))
    client = dashboard.app.test_client()
    page = client.get("/")
    assert page.status_code == 200 and b"Rebalancing priorities" in page.data
    api = client.get("/api/predict/S1").get_json()
    assert api["station_id"] == "S1"
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM live_predictions")
        assert cur.fetchone()[0] > 0
