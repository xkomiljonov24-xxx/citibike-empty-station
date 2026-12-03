import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    database_url: str
    collector_id: str
    gbfs_discovery_url: str
    weather_url: str
    slot_minutes: int
    freshness_seconds: int
    request_timeout: float
    user_agent: str
    cohort_only: bool = False


def load_config() -> Config:
    collector_id = os.environ.get("COLLECTOR_ID", "A")
    if collector_id not in ("A", "B"):
        raise ValueError("COLLECTOR_ID must be A or B")
    return Config(
        database_url=os.environ.get(
            "DATABASE_URL", "postgresql://citibike:citibike@localhost:5432/citibike"),
        collector_id=collector_id,
        gbfs_discovery_url=os.environ.get(
            "GBFS_DISCOVERY_URL", "https://gbfs.citibikenyc.com/gbfs/gbfs.json"),
        weather_url=os.environ.get(
            "WEATHER_URL",
            "https://api.open-meteo.com/v1/forecast?latitude=40.7831&longitude=-73.9712"
            "&current=temperature_2m,precipitation,wind_speed_10m&timezone=UTC"),
        slot_minutes=10,
        freshness_seconds=15 * 60,
        request_timeout=float(os.environ.get("REQUEST_TIMEOUT", "20")),
        user_agent=os.environ.get(
            "USER_AGENT", "UDE5014CM-student-project/0.1 (non-commercial coursework)"),
        cohort_only=os.environ.get("STORE_COHORT_ONLY", "0") == "1",
    )
