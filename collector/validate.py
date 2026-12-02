"""Validation of GBFS station_status records and Open-Meteo responses."""
from datetime import datetime, timedelta, timezone

REQUIRED_STATUS_FIELDS = (
    "station_id", "num_bikes_available", "num_docks_available",
    "is_installed", "is_renting", "is_returning", "last_reported",
)
EARLIEST_PLAUSIBLE = datetime(2013, 1, 1, tzinfo=timezone.utc)
FUTURE_TOLERANCE = timedelta(minutes=5)


class ValidationError(ValueError):
    pass


def _as_bool(value, field):
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    raise ValidationError(f"{field} must be 0/1 or boolean, got {value!r}")


def _as_count(value, field):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be an integer, got {value!r}")
    if value < 0:
        raise ValidationError(f"{field} must be >= 0, got {value}")
    return value


def validate_status_record(record: dict, received_at: datetime) -> dict:
    """Return a cleaned station_status record or raise ValidationError."""
    if not isinstance(record, dict):
        raise ValidationError("record is not an object")
    missing = [f for f in REQUIRED_STATUS_FIELDS if f not in record]
    if missing:
        raise ValidationError(f"missing fields: {', '.join(missing)}")

    station_id = record["station_id"]
    if not isinstance(station_id, str) or not station_id.strip():
        raise ValidationError("station_id must be a non-empty string")

    ts = record["last_reported"]
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        raise ValidationError(f"last_reported must be epoch seconds, got {ts!r}")
    last_reported = datetime.fromtimestamp(ts, tz=timezone.utc)
    if last_reported < EARLIEST_PLAUSIBLE or last_reported > received_at + FUTURE_TOLERANCE:
        raise ValidationError(f"implausible last_reported {last_reported.isoformat()}")

    ebikes = record.get("num_ebikes_available")
    return {
        "station_id": station_id,
        "last_reported": last_reported,
        "num_bikes_available": _as_count(record["num_bikes_available"], "num_bikes_available"),
        "num_ebikes_available": None if ebikes is None else _as_count(ebikes, "num_ebikes_available"),
        "num_docks_available": _as_count(record["num_docks_available"], "num_docks_available"),
        "is_installed": _as_bool(record["is_installed"], "is_installed"),
        "is_renting": _as_bool(record["is_renting"], "is_renting"),
        "is_returning": _as_bool(record["is_returning"], "is_returning"),
    }


def validate_status_payload(payload: dict) -> list:
    """Check the envelope of a station_status response and return its station list."""
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValidationError("payload has no 'data' object")
    stations = payload["data"].get("stations")
    if not isinstance(stations, list):
        raise ValidationError("payload data has no 'stations' list")
    if "last_updated" not in payload:
        raise ValidationError("payload has no 'last_updated'")
    return stations


def validate_weather_payload(payload: dict) -> dict:
    current = payload.get("current") if isinstance(payload, dict) else None
    units = payload.get("current_units") if isinstance(payload, dict) else None
    if not isinstance(current, dict) or not isinstance(units, dict) or "time" not in current:
        raise ValidationError("weather payload has no 'current' block with time and units")
    valid_time = datetime.fromisoformat(current["time"]).replace(tzinfo=timezone.utc)
    precipitation = current.get("precipitation")
    if precipitation is not None and precipitation < 0:
        raise ValidationError("precipitation must be >= 0")
    return {
        "valid_time": valid_time,
        "interval_seconds": current.get("interval"),
        "temperature": current.get("temperature_2m"),
        "precipitation": precipitation,
        "wind_speed": current.get("wind_speed_10m"),
        "units": units,
    }
