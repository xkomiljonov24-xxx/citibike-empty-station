"""Slot status, origin eligibility and 60-minute empty labels (approved rules, Revision 2).

Every function works on data as it was available at a cut-off time `as_of`: rows with
available_at > as_of are never read, so labels and features cannot use later arrivals.
"""
import numpy as np
import pandas as pd

HORIZON_SLOTS = 6          # t+10 ... t+60 minutes
SLOT = pd.Timedelta(minutes=10)

MISSING, CLOSURE, EMPTY, NONEMPTY = "missing", "closure", "empty", "nonempty"

OBS_SQL = """
SELECT DISTINCT ON (o.scheduled_slot, o.station_id)
       o.scheduled_slot AS slot, o.station_id, o.collector_id, o.is_fresh, o.available_at,
       r.num_bikes_available AS bikes, r.num_ebikes_available AS ebikes,
       r.num_docks_available AS docks, r.is_installed, r.is_renting
FROM station_observations o
JOIN source_reports r ON r.report_id = o.report_id
JOIN cohort_stations c ON c.station_id = o.station_id
WHERE o.available_at <= %(as_of)s
  AND o.scheduled_slot >= %(start)s AND o.scheduled_slot < %(end)s
ORDER BY o.scheduled_slot, o.station_id, o.collector_id
"""


def load_observations(conn, start, end, as_of) -> pd.DataFrame:
    """Canonical cohort observations in [start, end) as readable at `as_of`."""
    with conn.cursor() as cur:
        cur.execute(OBS_SQL, {"start": start, "end": end, "as_of": as_of})
        cols = [d.name for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def slot_status(obs: pd.DataFrame) -> pd.Series:
    """Classify each observation. Stale is treated as missing; a fresh report of a station
    that is not installed or not renting is a closure."""
    status = np.where(~obs["is_fresh"], MISSING,
             np.where(~(obs["is_installed"] & obs["is_renting"]), CLOSURE,
             np.where(obs["bikes"] == 0, EMPTY, NONEMPTY)))
    return pd.Series(status, index=obs.index)


def complete_grid(obs: pd.DataFrame, stations, start, end) -> pd.DataFrame:
    """One row per (station, slot) in [start, end); absent observations become 'missing'."""
    slots = pd.date_range(start, end, freq=SLOT, inclusive="left")
    grid = pd.MultiIndex.from_product([list(stations), slots], names=["station_id", "slot"])
    obs = obs.copy()
    obs["slot"] = pd.to_datetime(obs["slot"], utc=True)
    obs["status"] = slot_status(obs)
    out = obs.set_index(["station_id", "slot"]).reindex(grid).reset_index()
    out["status"] = out["status"].fillna(MISSING)
    return out


def label_origins(grid: pd.DataFrame) -> pd.DataFrame:
    """Add eligibility, y (1, 0 or NaN = unknown), unknown_reason and label_available_at.

    Precedence for an eligible origin, walking t+10 ... t+60 in order:
      closure before any valid empty -> unknown ("closure");
      a valid empty slot             -> y = 1 (earlier missing slots do not matter);
      six valid non-empty slots      -> y = 0;
      otherwise                      -> unknown ("incomplete follow-up").
    """
    grid = grid.sort_values(["station_id", "slot"]).reset_index(drop=True)
    grid["eligible"] = (grid["status"] == NONEMPTY)

    n = len(grid)
    y = np.full(n, np.nan)
    reason = np.full(n, None, dtype=object)
    avail = np.full(n, np.datetime64("NaT", "ns"), dtype="datetime64[ns]")
    status = grid["status"].to_numpy()
    station = grid["station_id"].to_numpy()
    available = pd.to_datetime(grid["available_at"], utc=True).dt.tz_localize(None).to_numpy()

    for i in np.flatnonzero(grid["eligible"].to_numpy()):
        window = range(i + 1, i + 1 + HORIZON_SLOTS)
        if window[-1] >= n or station[window[-1]] != station[i]:
            reason[i] = "beyond data"
            continue
        latest = np.datetime64("NaT", "ns")
        decided = False
        all_valid = True
        for j in window:
            s = status[j]
            if s == CLOSURE:
                reason[i] = "closure"
                decided = True
                break
            if s == EMPTY:
                y[i], avail[i] = 1, available[j]
                decided = True
                break
            if s == MISSING:
                all_valid = False
            elif np.isnat(latest) or available[j] > latest:
                latest = available[j]
        if decided:
            continue
        if all_valid:
            y[i], avail[i] = 0, latest
        else:
            reason[i] = "incomplete follow-up"

    grid["y"] = y
    grid["unknown_reason"] = reason
    grid["label_available_at"] = pd.to_datetime(avail).tz_localize("UTC")
    return grid


def usable_at(labelled: pd.DataFrame, cutoff) -> pd.DataFrame:
    """Examples whose label had actually been received by `cutoff` (training rule)."""
    known = labelled[labelled["y"].notna()]
    return known[known["label_available_at"] <= pd.Timestamp(cutoff)]
