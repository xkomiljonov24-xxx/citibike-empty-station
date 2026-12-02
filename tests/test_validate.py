from datetime import datetime, timezone

import pytest

from collector.run import floor_slot, next_slot
from collector.validate import ValidationError, validate_status_record, validate_weather_payload

RECEIVED = datetime(2026, 12, 6, 5, 33, 20, tzinfo=timezone.utc)


def record(**overrides):
    base = {"station_id": "S1", "num_bikes_available": 3, "num_ebikes_available": 1,
            "num_docks_available": 12, "is_installed": 1, "is_renting": 1,
            "is_returning": 1, "last_reported": int(RECEIVED.timestamp()) - 120}
    base.update(overrides)
    return base


def test_valid_record_is_cleaned():
    out = validate_status_record(record(), RECEIVED)
    assert out["num_bikes_available"] == 3
    assert out["is_renting"] is True
    assert out["last_reported"].tzinfo is not None


@pytest.mark.parametrize("field,value", [
    ("num_bikes_available", -1),
    ("num_docks_available", "7"),
    ("is_renting", 2),
    ("last_reported", "yesterday"),
    ("station_id", ""),
])
def test_invalid_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        validate_status_record(record(**{field: value}), RECEIVED)


def test_missing_field_is_rejected():
    bad = record()
    del bad["num_docks_available"]
    with pytest.raises(ValidationError, match="missing fields"):
        validate_status_record(bad, RECEIVED)


def test_report_from_the_future_is_rejected():
    with pytest.raises(ValidationError, match="implausible"):
        validate_status_record(record(last_reported=int(RECEIVED.timestamp()) + 3600), RECEIVED)


def test_slots_follow_ten_minute_grid():
    ts = datetime(2026, 12, 3, 14, 37, 59, tzinfo=timezone.utc)
    assert floor_slot(ts) == datetime(2026, 12, 3, 14, 30, tzinfo=timezone.utc)
    assert next_slot(ts) == datetime(2026, 12, 3, 14, 40, tzinfo=timezone.utc)


def test_weather_payload_keeps_valid_time_and_units():
    payload = {"current": {"time": "2026-12-03T14:30", "interval": 900, "temperature_2m": 4.1,
                           "precipitation": 0.0, "wind_speed_10m": 12.5},
               "current_units": {"temperature_2m": "°C", "precipitation": "mm",
                                 "wind_speed_10m": "km/h"}}
    w = validate_weather_payload(payload)
    assert w["valid_time"] == datetime(2026, 12, 3, 14, 30, tzinfo=timezone.utc)
    assert w["units"]["precipitation"] == "mm"
