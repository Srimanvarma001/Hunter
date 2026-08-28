"""Create the database schema. Idempotent — safe to call on every startup."""

from pathlib import Path

from db.connection import get_connection

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def init_db() -> None:
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        schema_sql = f.read()
    conn = get_connection()
    try:
        conn.executescript(schema_sql)
        conn.commit()
    finally:
        conn.close()
