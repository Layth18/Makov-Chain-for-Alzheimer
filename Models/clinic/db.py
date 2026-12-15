"""PostgreSQL access (psycopg 3)."""

from __future__ import annotations

import psycopg
from psycopg.rows import dict_row

from .config import CLINIC_DIR, database_url


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or database_url(), row_factory=dict_row)


def init_schema(conn: psycopg.Connection):
    conn.execute((CLINIC_DIR / "schema.sql").read_text(encoding="utf-8"))
    conn.commit()
