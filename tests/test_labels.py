"""Label precedence tests on small synthetic grids (test data only)."""
import numpy as np
import pandas as pd

from pipeline.labels import CLOSURE, EMPTY, MISSING, NONEMPTY, label_origins, usable_at

T0 = pd.Timestamp("2026-12-04 14:00", tz="UTC")


def grid(statuses, arrival_delays=None):
    n = len(statuses)
    delays = arrival_delays or [1] * n
    slots = [T0 + pd.Timedelta(minutes=10 * i) for i in range(n)]
    return pd.DataFrame({
        "station_id": "S1", "slot": slots, "status": statuses,
        "available_at": [s + pd.Timedelta(minutes=d) for s, d in zip(slots, delays)],
    })


def first(statuses, **kw):
    return label_origins(grid(statuses, **kw)).iloc[0]


def test_missing_then_empty_is_positive():
    row = first([NONEMPTY, MISSING, EMPTY, NONEMPTY, NONEMPTY, NONEMPTY, NONEMPTY])
    assert row["y"] == 1
    assert row["label_available_at"] == T0 + pd.Timedelta(minutes=21)


def test_closure_before_empty_is_unknown():
    row = first([NONEMPTY, NONEMPTY, CLOSURE, EMPTY, NONEMPTY, NONEMPTY, NONEMPTY])
    assert np.isnan(row["y"]) and row["unknown_reason"] == "closure"


def test_six_valid_nonempty_is_negative_with_latest_arrival():
    # the third follow-up slot arrives very late (backup collector); it sets the label time
    row = first([NONEMPTY] * 7, arrival_delays=[1, 1, 1, 90, 1, 1, 1])
    assert row["y"] == 0
    assert row["label_available_at"] == T0 + pd.Timedelta(minutes=30 + 90)


def test_incomplete_follow_up_without_empty_is_unknown():
    row = first([NONEMPTY, NONEMPTY, MISSING, NONEMPTY, NONEMPTY, NONEMPTY, NONEMPTY])
    assert np.isnan(row["y"]) and row["unknown_reason"] == "incomplete follow-up"


def test_empty_station_is_not_an_origin():
    row = first([EMPTY] + [NONEMPTY] * 6)
    assert not row["eligible"] and np.isnan(row["y"])


def test_training_cutoff_uses_label_arrival_time():
    labelled = label_origins(grid([NONEMPTY] * 7, arrival_delays=[1, 1, 1, 90, 1, 1, 1]))
    assert len(usable_at(labelled, T0 + pd.Timedelta(minutes=70))) == 0
    assert len(usable_at(labelled, T0 + pd.Timedelta(minutes=121))) == 1
