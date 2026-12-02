"""HTTP access to the Citi Bike GBFS feeds and Open-Meteo, with request/receipt timing."""
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import requests


@dataclass
class FetchResult:
    url: str
    request_sent_at: datetime
    response_received_at: datetime | None
    http_status: int | None
    payload: dict | None
    sha256: str | None
    error: str | None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def fetch_json(session: requests.Session, url: str, timeout: float, retries: int = 3) -> FetchResult:
    """GET a JSON document. Retries with back-off; never raises for network errors."""
    sent = utcnow()
    error = None
    for attempt in range(retries):
        sent = utcnow()
        try:
            resp = session.get(url, timeout=timeout)
            received = utcnow()
            body = resp.content
            if resp.status_code != 200:
                error = f"HTTP {resp.status_code}"
                return FetchResult(url, sent, received, resp.status_code, None, None, error)
            return FetchResult(url, sent, received, 200, json.loads(body),
                               hashlib.sha256(body).hexdigest(), None)
        except (requests.RequestException, json.JSONDecodeError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            time.sleep(2 ** attempt)
    return FetchResult(url, sent, None, None, None, None, error)


def discover_feeds(session: requests.Session, discovery_url: str, timeout: float) -> dict:
    """Return {feed_name: url} from the GBFS auto-discovery file (GBFS 1.x/2.x layout)."""
    result = fetch_json(session, discovery_url, timeout)
    if result.payload is None:
        raise RuntimeError(f"GBFS discovery failed: {result.error}")
    data = result.payload.get("data", {})
    feeds = data.get("en", {}).get("feeds") or data.get("feeds") or []
    return {f["name"]: f["url"] for f in feeds}
