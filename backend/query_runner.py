"""Runs a read-only SQL statement (ad-hoc query, saved query, or a
dashboard widget's bound query) through the same sql_guard used by
transforms, capped at a max row count for interactive use. Pure-DuckDB
— callers pass an already-locked `conn`.
"""

from typing import Optional

from sql_guard import SqlGuardError, guarded_sql

MAX_ROWS = 5000


def run_query(conn, sql_text: str, access: dict[str, Optional[str]], max_rows: int = MAX_ROWS) -> dict:
    try:
        rendered = guarded_sql(sql_text, access)
    except SqlGuardError as e:
        return {"error": str(e)}
    limited = f"SELECT * FROM ({rendered}) AS _guarded LIMIT {int(max_rows)}"
    cursor = conn.execute(limited)
    columns = [d[0] for d in cursor.description]
    rows = cursor.fetchall()
    return {"columns": columns, "rows": [list(r) for r in rows], "row_count": len(rows)}
