"""Leakage-safe features for each origin.

Decision time for an origin at slot t is t + DECISION_LAG. A value is used only if its row was
available (available_at) by that decision time; otherwise it is treated as missing. This applies
to the origin itself (eligibility), lagged values, weather and the historical empty rate.
"""
import numpy as np
import pandas as pd

from .labels import EMPTY, NONEMPTY

DECISION_LAG = pd.Timedelta(minutes=5)
NY = "America/New_York"
HOLIDAYS_ET = {pd.Timestamp("2026-11-26").date(), pd.Timestamp("2026-11-27").date()}
SHRINK = 6.0  # pseudo-observations for empirical-Bayes smoothing of historical rates

FEATURES = ["bikes", "ebikes", "docks", "fill", "capacity", "d_bikes_1", "d_bikes_3",
            "d_bikes_6", "hour_et", "dow", "weekend", "holiday", "hist_rate",
            "temperature", "precipitation", "wind_speed"]


def add_decision_time(grid: pd.DataFrame) -> pd.DataFrame:
    g = grid.copy()
    g["decision_time"] = g["slot"] + DECISION_LAG
    arrived = pd.to_datetime(g["available_at"], utc=True) <= g["decision_time"]
    # availability governs eligibility: an origin whose own row arrived late is not eligible
    g["eligible"] = g["eligible"] & arrived.fillna(False)
    return g


def lag_features(g: pd.DataFrame) -> pd.DataFrame:
    g = g.sort_values(["station_id", "slot"]).copy()
    by = g.groupby("station_id", sort=False)
    for k in (1, 3, 6):
        prev = by["bikes"].shift(k)
        prev_avail = pd.to_datetime(by["available_at"].shift(k), utc=True)
        prev = prev.where(prev_avail <= g["decision_time"])
        g[f"d_bikes_{k}"] = g["bikes"] - prev
    g["capacity"] = g["bikes"] + g["docks"]
    g["fill"] = g["bikes"] / g["capacity"].replace(0, np.nan)
    local = g["slot"].dt.tz_convert(NY)
    g["hour_et"] = local.dt.hour
    g["dow"] = local.dt.dayofweek
    g["weekend"] = (g["dow"] >= 5).astype(int)
    g["date_et"] = local.dt.date
    g["holiday"] = g["date_et"].isin(HOLIDAYS_ET).astype(int)
    return g


def historical_rate(g: pd.DataFrame) -> pd.Series:
    """Prior-day empty share for the station, NY hour and day type, shrunk towards the
    station's prior-day overall share and the global prior-day share. Only observations
    from earlier days that had arrived before the current day started are counted."""
    obs = g[g["status"].isin([EMPTY, NONEMPTY])].copy()
    obs["is_empty"] = (obs["status"] == EMPTY).astype(float)
    day_start = pd.to_datetime(obs["date_et"]).dt.tz_localize(NY) + pd.Timedelta(days=1)
    obs = obs[pd.to_datetime(obs["available_at"], utc=True) < day_start.dt.tz_convert("UTC")]

    def prior_cum(keys):
        daily = obs.groupby(keys + ["date_et"])["is_empty"].agg(["sum", "count"]).reset_index()
        daily = daily.sort_values("date_et")
        grp = daily.groupby(keys, sort=False) if keys else daily
        daily["e"] = (grp["sum"].cumsum() - daily["sum"]) if keys else daily["sum"].cumsum() - daily["sum"]
        daily["n"] = (grp["count"].cumsum() - daily["count"]) if keys else daily["count"].cumsum() - daily["count"]
        return daily[keys + ["date_et", "e", "n"]]

    glob = prior_cum([])
    glob["p_global"] = (glob["e"] + 1) / (glob["n"] + 20)
    st = prior_cum(["station_id"]).merge(glob[["date_et", "p_global"]], on="date_et", how="left")
    st["p_station"] = (st["e"] + SHRINK * st["p_global"]) / (st["n"] + SHRINK)
    sh = prior_cum(["station_id", "hour_et", "weekend"])

    out = g[["station_id", "hour_et", "weekend", "date_et"]].merge(
        st[["station_id", "date_et", "p_station", "p_global"]], on=["station_id", "date_et"], how="left"
    ).merge(sh, on=["station_id", "hour_et", "weekend", "date_et"], how="left")
    prior = out["p_station"].fillna(out["p_global"]).fillna(0.05)
    rate = (out["e"].fillna(0) + SHRINK * prior) / (out["n"].fillna(0) + SHRINK)
    return pd.Series(rate.to_numpy(), index=g.index)


def attach_weather(g: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Latest weather row collected at or before each decision time (merge_asof on arrival)."""
    if weather is None or weather.empty:
        for c in ("temperature", "precipitation", "wind_speed"):
            g[c] = np.nan
        return g
    w = weather.sort_values("available_at")[["available_at", "temperature", "precipitation", "wind_speed"]]
    w["available_at"] = pd.to_datetime(w["available_at"], utc=True)
    g = g.sort_values("decision_time")
    merged = pd.merge_asof(g, w, left_on="decision_time", right_on="available_at",
                           direction="backward", suffixes=("", "_weather"))
    return merged.drop(columns=["available_at_weather"])


def build_features(labelled: pd.DataFrame, weather: pd.DataFrame | None = None) -> pd.DataFrame:
    g = add_decision_time(labelled)
    g = lag_features(g)
    g["hist_rate"] = historical_rate(g)
    g = attach_weather(g, weather)
    return g.sort_values(["slot", "station_id"]).reset_index(drop=True)


WEATHER_SQL = """
SELECT w.available_at, w.valid_time, w.temperature, w.precipitation, w.wind_speed
FROM weather_observations w JOIN polls p ON p.poll_id = w.poll_id
WHERE p.collector_id = 'A' AND w.available_at <= %(as_of)s
"""


def load_weather(conn, as_of) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(WEATHER_SQL, {"as_of": as_of})
        return pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
