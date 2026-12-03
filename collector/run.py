"""Scheduled collector: polls GBFS station_status and weather on a fixed 10-minute grid.

Usage:
    python -m collector.run            # run forever
    python -m collector.run --once     # one poll for the current slot, then exit
    python -m collector.run --max-minutes 350   # stop cleanly after 350 minutes (cloud runner)
"""
import argparse
import logging
import time
from datetime import datetime, timedelta, timezone

import psycopg
import requests

from .config import load_config
from .sources import discover_feeds, fetch_json, utcnow
from .store import save_station_information, save_status_poll, save_weather

log = logging.getLogger("collector")


def floor_slot(ts: datetime, minutes: int = 10) -> datetime:
    ts = ts.astimezone(timezone.utc)
    return ts.replace(minute=ts.minute - ts.minute % minutes, second=0, microsecond=0)


def next_slot(ts: datetime, minutes: int = 10) -> datetime:
    return floor_slot(ts, minutes) + timedelta(minutes=minutes)


def collect_slot(conn, session, cfg, feeds: dict, slot: datetime, need_info: bool) -> None:
    status = fetch_json(session, feeds["station_status"], cfg.request_timeout)
    poll_id = save_status_poll(conn, cfg.collector_id, slot, status, cfg.freshness_seconds,
                               cfg.cohort_only)
    log.info("slot %s status poll_id=%s http=%s error=%s", slot.isoformat(), poll_id,
             status.http_status, status.error)

    weather = fetch_json(session, cfg.weather_url, cfg.request_timeout)
    save_weather(conn, cfg.collector_id, slot, weather)

    if need_info:
        info = fetch_json(session, feeds["station_information"], cfg.request_timeout)
        save_station_information(conn, cfg.collector_id, slot, info)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--max-minutes", type=float, default=None,
                        help="exit after this many minutes (lets a scheduled cloud job end cleanly)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    cfg = load_config()
    session = requests.Session()
    session.headers["User-Agent"] = cfg.user_agent
    feeds = discover_feeds(session, cfg.gbfs_discovery_url, cfg.request_timeout)
    last_info_day = None
    stop_at = utcnow() + timedelta(minutes=args.max_minutes) if args.max_minutes else None

    while True:
        slot = floor_slot(utcnow(), cfg.slot_minutes) if args.once else next_slot(utcnow(), cfg.slot_minutes)
        if stop_at and slot > stop_at:
            log.info("max-minutes reached; stopping before slot %s", slot.isoformat())
            break
        if not args.once:
            time.sleep(max(0.0, (slot - utcnow()).total_seconds()))
        need_info = slot.date() != last_info_day
        try:
            with psycopg.connect(cfg.database_url) as conn:
                collect_slot(conn, session, cfg, feeds, slot, need_info)
            last_info_day = slot.date()
        except Exception:  # keep the collector alive; the gap is visible in polls
            log.exception("slot %s failed", slot.isoformat())
        if args.once:
            break


if __name__ == "__main__":
    main()
