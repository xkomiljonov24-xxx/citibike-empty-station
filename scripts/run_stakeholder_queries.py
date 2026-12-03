"""Run db/stakeholder_queries.sql without psql and save the results.

Usage: python scripts/run_stakeholder_queries.py [--out reports/stakeholder_queries.md]
"""
import argparse
import os
import pathlib
import re
from datetime import datetime, timezone

import psycopg

ROOT = pathlib.Path(__file__).resolve().parent.parent
SQL = ROOT / "db" / "stakeholder_queries.sql"


def split_queries(text: str):
    """Yield (title, sql) for each statement; the title is its '-- Qn.' comment."""
    for block in text.split(";"):
        title = next((m.group(1) for m in re.finditer(r"^--\s*(Q\d+\..*)$", block, re.M)), None)
        body = "\n".join(l for l in block.splitlines() if not l.strip().startswith("--")).strip()
        if body:
            yield title or "Query", body


def to_markdown(cols, rows, limit=25) -> str:
    if not rows:
        return "_No rows._\n"
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in rows[:limit]]
    if len(rows) > limit:
        out.append(f"\n_{len(rows) - limit} more rows not shown._")
    return "\n".join(out) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="reports/stakeholder_queries.md")
    a = p.parse_args()
    url = os.environ.get("DATABASE_URL", "postgresql://citibike:citibike@localhost:5432/citibike")
    parts = [f"# Stakeholder queries (run {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)\n"]
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        for title, sql in split_queries(SQL.read_text(encoding="utf-8")):
            cur.execute(sql)
            cols = [d.name for d in cur.description]
            rows = cur.fetchall()
            parts.append(f"## {title}\n\nRows: {len(rows)}\n\n{to_markdown(cols, rows)}")
    out = pathlib.Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), encoding="utf-8")
    print("\n".join(parts))


if __name__ == "__main__":
    main()
