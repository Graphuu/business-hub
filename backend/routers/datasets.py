"""Dataset catalog — browse bronze/silver/gold tables with schema +
row preview."""

from fastapi import APIRouter, Depends, HTTPException

from access import User, current_user, readable_tables, require_write
from db import db_lock
from query_runner import run_query
from schemas import DatasetOut, QueryResult

router = APIRouter(prefix="/api/datasets", tags=["datasets"])

_COLUMNS = "id, name, table_name, layer, row_count, produced_by_type, produced_by_id, updated_at"


def _table_name(conn, user: User, dataset_id: str) -> str:
    """404 whether the dataset is missing or just not the user's to read."""
    row = conn.execute("SELECT table_name FROM _datasets WHERE id = ?", [dataset_id]).fetchone()
    if not row or row[0].lower() not in readable_tables(conn, user):
        raise HTTPException(404, "Dataset not found")
    return row[0]


def _row_to_out(row) -> dict:
    return {
        "id": row[0], "name": row[1], "table_name": row[2], "layer": row[3],
        "row_count": row[4], "produced_by_type": row[5], "produced_by_id": row[6],
        "updated_at": str(row[7]),
    }


@router.get("", response_model=list[DatasetOut])
def list_datasets(user: User = Depends(current_user)):
    with db_lock() as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM _datasets ORDER BY layer, name").fetchall()
        readable = readable_tables(conn, user)
    return [_row_to_out(r) for r in rows if r[2].lower() in readable]


@router.get("/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: str, user: User = Depends(current_user)):
    with db_lock() as conn:
        _table_name(conn, user, dataset_id)
        row = conn.execute(f"SELECT {_COLUMNS} FROM _datasets WHERE id = ?", [dataset_id]).fetchone()
    return _row_to_out(row)


@router.get("/{dataset_id}/schema")
def get_dataset_schema(dataset_id: str, user: User = Depends(current_user)):
    with db_lock() as conn:
        table_name = _table_name(conn, user, dataset_id)
        cols = conn.execute(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
            [table_name],
        ).fetchall()
    return {"columns": [{"name": c[0], "type": c[1], "nullable": c[2] == "YES"} for c in cols]}


@router.get("/{dataset_id}/preview", response_model=QueryResult)
def preview_dataset(dataset_id: str, limit: int = 100, user: User = Depends(current_user)):
    with db_lock() as conn:
        user.audit = _table_name(conn, user, dataset_id)
        return run_query(conn, f'SELECT * FROM "{user.audit}"', readable_tables(conn, user), max_rows=max(0, min(limit, 1000)))


@router.delete("/{dataset_id}")
def delete_dataset(dataset_id: str, user: User = Depends(current_user)):
    with db_lock() as conn:
        table_name = _table_name(conn, user, dataset_id)
        require_write(conn, user, table_name, "bronze")
        conn.execute(f'DROP TABLE IF EXISTS "{table_name}"')
        conn.execute("DELETE FROM _datasets WHERE id = ?", [dataset_id])
    return {"ok": True}
