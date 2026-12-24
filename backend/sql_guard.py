"""Read-only SQL AST validation for every user-supplied SELECT (ad-hoc
queries, saved queries, transform definitions). A runtime "read-only
connection" flag is not enough on its own — DuckDB's filesystem/network
table functions (read_csv, read_parquet, httpfs) aren't governed by
that flag — so the parsed AST itself is inspected before anything runs.
"""

from collections.abc import Collection
from typing import Optional

import sqlglot
from sqlglot import exp

BLOCKED_EXPRESSIONS = (
    exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter,
    exp.Copy, exp.Attach, exp.Pragma, exp.Set, exp.Command,
)

BLOCKED_FUNCTIONS = {
    "read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto",
    "read_ndjson", "read_ndjson_auto", "glob", "httpfs", "read_text", "read_blob",
    "query", "query_table",
}


class SqlGuardError(ValueError):
    pass


def validate_read_only_sql(sql: str, allowed_tables: Collection[str]) -> exp.Expression:
    """Raises SqlGuardError unless `sql` is exactly one read-only SELECT
    (or UNION of selects) touching only `allowed_tables`. Returns the
    parsed expression so callers can re-render normalized SQL without
    re-parsing the caller's raw text."""
    if not sql or not sql.strip():
        raise SqlGuardError("SQL text is empty.")

    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except Exception as e:
        raise SqlGuardError(f"Could not parse SQL: {e}") from e

    if len(statements) != 1:
        raise SqlGuardError("Exactly one SQL statement is allowed.")
    root = statements[0]

    if not isinstance(root, (exp.Select, exp.Union)):
        raise SqlGuardError("Only SELECT statements are allowed.")

    blocked = root.find(*BLOCKED_EXPRESSIONS)
    if blocked is not None:
        raise SqlGuardError(f"Statement type not allowed: {type(blocked).__name__}")

    for func in root.find_all(exp.Func):
        # sqlglot reports functions it doesn't model as sql_name() "ANONYMOUS".
        fname = (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).lower()
        if fname in BLOCKED_FUNCTIONS:
            raise SqlGuardError(f"Function not allowed: {fname}")

    # LATERAL table functions (query(), read_text(), duckdb_tables()...) never
    # appear as exp.Table, so the table check below can't see them.
    for lateral in root.find_all(exp.Lateral):
        if not isinstance(lateral.this, (exp.Subquery, exp.Unnest)):
            raise SqlGuardError("Table functions are not allowed after LATERAL.")

    allowed_lower = {t.lower() for t in allowed_tables}
    for table in root.find_all(exp.Table):
        table_name = table.name.lower()
        if table_name not in allowed_lower:
            raise SqlGuardError(f"Table not allowed or does not exist: {table_name}")
        if table.args.get("catalog") or (table.db and table.db.lower() != "main"):
            raise SqlGuardError(f"Schema-qualified tables are not allowed: {table.db}.{table_name}")

    return root


def guarded_sql(sql: str, access: dict[str, Optional[str]]) -> str:
    """Validates `sql` and renders it so it can only see what `access`
    grants: lowercased table name -> None (the whole table) or the
    restricted SELECT that stands in for it (see access.readable_tables)."""
    root = validate_read_only_sql(sql, access)
    ctes = {}
    for table in list(root.find_all(exp.Table)):
        name = table.name.lower()
        if access[name] is None:
            continue
        restricted = exp.to_identifier(f"_restricted_{name}", quoted=True)
        if not table.alias:
            table.set("alias", exp.TableAlias(this=exp.to_identifier(table.name, quoted=True)))
        table.set("this", restricted)
        table.set("db", None)
        ctes[name] = exp.CTE(
            this=sqlglot.parse_one(access[name], read="duckdb"),
            alias=exp.TableAlias(this=restricted.copy()),
        )
    if ctes:
        own = root.args.get("with")
        root.set("with", exp.With(
            expressions=[*ctes.values(), *(own.expressions if own else [])],
            recursive=own.args.get("recursive") if own else None,
        ))
    return root.sql(dialect="duckdb")


def buildable_sql(sql: str, access: dict[str, Optional[str]]) -> str:
    """Like guarded_sql, for SQL whose result is stored as a new table. That
    copy escapes the sources' masks and filters, so restricted sources are
    refused rather than rewritten."""
    root = validate_read_only_sql(sql, access)
    for table in root.find_all(exp.Table):
        if access[table.name.lower()] is not None:
            raise SqlGuardError(f"Your access to {table.name} is masked or filtered, so you can't build tables from it.")
    return root.sql(dialect="duckdb")
