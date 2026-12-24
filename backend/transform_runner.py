"""Executes a validated SELECT (silver/gold transform definition)
against current DuckDB tables and materializes the result as a new
table. Pure-DuckDB, no external I/O — every function here takes an
already-locked `conn` (see db.db_lock) rather than acquiring the lock
itself, so callers control the lock's scope.
"""

from typing import Optional

from db import safe_identifier
from query_runner import run_query
from sql_guard import buildable_sql


def list_available_tables(conn) -> set[str]:
    """Catalog tables (prefixed `_`) are deliberately excluded — a
    transform/query must never be able to read Integration credentials
    or other catalog internals."""
    rows = conn.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'main' AND NOT starts_with(table_name, '_')
    """).fetchall()
    return {r[0] for r in rows}


def run_transform(conn, sql_text: str, target_table: str, access: dict[str, Optional[str]]) -> int:
    target_table = safe_identifier(target_table)
    rendered = buildable_sql(sql_text, access)

    conn.execute(f'CREATE OR REPLACE TABLE "{target_table}" AS {rendered}')
    count_row = conn.execute(f'SELECT COUNT(*) FROM "{target_table}"').fetchone()
    return count_row[0] if count_row else 0


def preview_transform(conn, sql_text: str, access: dict[str, Optional[str]], max_rows: int = 100) -> dict:
    return run_query(conn, sql_text, access, max_rows)
