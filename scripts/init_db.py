"""Create or update the database schema: python scripts/init_db.py"""
import os
import pathlib

import psycopg

SCHEMA = pathlib.Path(__file__).resolve().parent.parent / "db" / "schema.sql"


def init_db(database_url: str) -> None:
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(SCHEMA.read_text(encoding="utf-8"))


if __name__ == "__main__":
    init_db(os.environ.get("DATABASE_URL", "postgresql://citibike:citibike@localhost:5432/citibike"))
    print("schema applied")
