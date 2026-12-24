"""Who may do what: users, sessions, roles, dataset rules, audit log.

Access control is off until the first admin is created (POST
/api/auth/setup); until then every request acts as a local owner with
full rights, so a solo install keeps working with no sign-in.

Two independent checks once it is on:
  - **Role permissions** gate features (`require("query.run")`).
  - **Dataset rules** gate data. Each rule gives a user or a role an
    access level on a scope: one table, a layer, or everything. Exactly
    one rule decides, the most specific: table beats layer beats
    everything, and at the same scope the user's own rule beats the
    role's. No matching rule means no access.

`readable_tables` is the only source of the `access` dict that
query_runner and transform_runner need, so no query can skip the rules.
"""

import hashlib
import hmac
import json
import secrets
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator, Optional

import sqlglot
from fastapi import Depends, HTTPException, Request, Response

from db import db_lock, new_id, safe_identifier

PERMISSIONS = {
    "sources.manage": "Manage data sources, including their credentials",
    "pipelines.manage": "Build and run pipelines",
    "transforms.manage": "Build and run transforms",
    "query.run": "Run SQL and save queries",
    "dashboards.manage": "Create and edit dashboards",
    "ai.use": "Use the AI Builder",
}

ADMIN_ROLE = "admin"
_READ_REFINED = [("layer:silver", "read"), ("layer:gold", "read")]
# (id, name, description, permissions, dataset rules). Only Admin is fixed;
# the rest are starting points an admin can edit or delete.
BUILTIN_ROLES = [
    (ADMIN_ROLE, "Admin", "Everything, including users, rules and AI policy.", list(PERMISSIONS), []),
    ("engineer", "Engineer", "Builds sources, pipelines, transforms and dashboards.", list(PERMISSIONS), [("*", "write")]),
    ("analyst", "Analyst", "Queries silver and gold data and builds dashboards.", ["query.run", "dashboards.manage"], _READ_REFINED),
    ("viewer", "Viewer", "Views dashboards over silver and gold data.", [], _READ_REFINED),
]

# (username, name, password, role). Created only on request, for trying things
# out: these passwords are in the public README. Admin comes first.
DEFAULT_USERS = [
    ("admin", "Default admin", "hub-admin", ADMIN_ROLE),
    ("engineer", "Default engineer", "hub-engineer", "engineer"),
    ("analyst", "Default analyst", "hub-analyst", "analyst"),
    ("viewer", "Default viewer", "hub-viewer", "viewer"),
]

SESSION_COOKIE = "bh_session"
SESSION_DAYS = 7
MIN_PASSWORD_LENGTH = 8
SCRYPT = {"n": 2**14, "r": 8, "p": 5}  # OWASP minimum


@dataclass
class User:
    id: str
    username: str
    display_name: str
    role_id: str
    role_name: str
    permissions: list[str]
    # Endpoints put a description of what they did here for the audit log.
    # None: the endpoint wrote its own entry.
    audit: Optional[str] = ""

    @property
    def is_admin(self) -> bool:
        return self.role_id == ADMIN_ROLE


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ─── Passwords and sessions ─────────────────────────────────────────────

def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(400, f"Use a password of at least {MIN_PASSWORD_LENGTH} characters.")
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    """`stored=None` (no such user) costs the same time as a wrong password."""
    salt, _, digest = (stored or f"{'00' * 16}$").partition("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(conn, user_id: str, request: Request, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    now = utcnow()
    conn.execute("DELETE FROM _sessions WHERE expires_at < ?", [now])
    conn.execute("INSERT INTO _sessions VALUES (?, ?, ?)", [_token_hash(token), user_id, now + timedelta(days=SESSION_DAYS)])
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400,
        httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )


def end_session(conn, request: Request, response: Response) -> None:
    conn.execute("DELETE FROM _sessions WHERE token_hash = ?", [_token_hash(request.cookies.get(SESSION_COOKIE, ""))])
    response.delete_cookie(SESSION_COOKIE)


def access_control_on(conn) -> bool:
    return conn.execute("SELECT 1 FROM _users LIMIT 1").fetchone() is not None


def authenticate(conn, request: Request) -> Optional[User]:
    if not access_control_on(conn):
        return User("local", "local", "Local owner", ADMIN_ROLE, "Admin", list(PERMISSIONS))
    row = conn.execute(
        "SELECT u.id, u.username, u.display_name, u.role_id, r.name, r.permissions "
        "FROM _sessions s JOIN _users u ON u.id = s.user_id JOIN _roles r ON r.id = u.role_id "
        "WHERE s.token_hash = ? AND s.expires_at > ? AND u.active",
        [_token_hash(request.cookies.get(SESSION_COOKIE, "")), utcnow()],
    ).fetchone()
    if not row:
        return None
    return User(*row[:5], list(PERMISSIONS) if row[3] == ADMIN_ROLE else json.loads(row[5]))


# ─── Request dependencies ───────────────────────────────────────────────

def reject_cross_site(request: Request) -> None:
    """The session cookie is SameSite=Strict, but before setup there is no
    cookie to protect: any web page could post to this local server."""
    if request.method != "GET" and request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site requests are not allowed.")


_NAMED_TARGETS = {
    "integration_id": "_integrations", "pipeline_id": "_pipelines", "transform_id": "_transforms",
    "dataset_id": "_datasets", "query_id": "_saved_queries", "dashboard_id": "_dashboards", "role_id": "_roles",
}


def _target_name(conn, request: Request) -> str:
    """Looked up before the endpoint runs, so deletes are logged by name."""
    for param, table in _NAMED_TARGETS.items():
        if param in request.path_params:
            row = conn.execute(f"SELECT name FROM {table} WHERE id = ?", [request.path_params[param]]).fetchone()
            return row[0] if row else request.path_params[param]
    return ""


def record(conn, username: str, action: str, outcome: str, detail: str) -> None:
    conn.execute("INSERT INTO _audit_log VALUES (?, ?, ?, ?, ?)", [utcnow(), username[:100], action, outcome, detail[:4000]])


def current_user(request: Request) -> Iterator[User]:
    """The signed-in user. Also writes the audit log: every change, every
    denied request, and reads whose endpoint sets `user.audit`."""
    reject_cross_site(request)
    changes = request.method != "GET"
    with db_lock() as conn:
        user = authenticate(conn, request)
        target = _target_name(conn, request) if user and changes else ""
    if not user:
        raise HTTPException(401, "Sign in to continue.")

    outcome, error = "ok", ""
    try:
        yield user
    except HTTPException as e:
        outcome, error = "denied" if e.status_code == 403 else "failed", str(e.detail)
        raise
    except Exception as e:
        outcome, error = "failed", type(e).__name__
        raise
    finally:
        if outcome != "ok" or user.audit or (changes and user.audit is not None):
            route = request.scope["route"]
            with db_lock() as conn:
                record(conn, user.username, f"{route.tags[0]}.{route.name}", outcome, " · ".join(p for p in (target, user.audit, error) if p))


def require(*any_of: str):
    """Dependency: the user, if their role has at least one of these."""
    def check(user: User = Depends(current_user)) -> User:
        if not user.is_admin and not set(any_of) & set(user.permissions):
            raise HTTPException(403, "Your role doesn't allow this.")
        return user
    return check


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Only admins can do this.")
    return user


# ─── Dataset rules ──────────────────────────────────────────────────────

def load_rules(conn, user_id: str, role_id: str) -> dict[tuple[str, str], dict]:
    rows = conn.execute(
        "SELECT subject_type, scope, access, masked_columns, row_filter FROM _dataset_rules "
        "WHERE (subject_type = 'user' AND subject_id = ?) OR (subject_type = 'role' AND subject_id = ?)",
        [user_id, role_id],
    ).fetchall()
    return {
        (r[0], r[1]): {"subject_type": r[0], "scope": r[1], "access": r[2], "masked_columns": json.loads(r[3]), "row_filter": r[4]}
        for r in rows
    }


def deciding_rule(rules: dict, table: str, layer: Optional[str]) -> Optional[dict]:
    for scope in (table, f"layer:{layer}", "*"):
        for subject_type in ("user", "role"):
            if (subject_type, scope) in rules:
                return rules[subject_type, scope]
    return None


def restricted_select(conn, table: str, rule: dict) -> Optional[str]:
    """The SELECT a masked or row-filtered user sees instead of `table`;
    None when the rule restricts nothing in it. Masked text reads '***';
    other types become NULL, so sums and charts still run."""
    masked = {c.lower() for c in rule["masked_columns"]}
    columns = conn.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'main' AND table_name = ?", [table]
    ).fetchall()
    replaced = []
    for name, dtype in columns:
        if name.lower() in masked:
            quoted = '"' + name.replace('"', '""') + '"'
            replaced.append(f"'***' AS {quoted}" if dtype == "VARCHAR" else f"CASE WHEN FALSE THEN {quoted} END AS {quoted}")
    if not replaced and not rule["row_filter"]:
        return None
    replace = f" REPLACE ({', '.join(replaced)})" if replaced else ""
    select = sqlglot.parse_one(f'SELECT *{replace} FROM "{table}"', read="duckdb")
    if rule["row_filter"]:
        # DuckDB would otherwise run the user's own predicates on rows this
        # filter removes, where a failing CAST reveals their values. No
        # predicate can move past a LIMIT (it can into a MATERIALIZED CTE).
        select = select.where(rule["row_filter"], dialect="duckdb").limit(2**63 - 1)
    return select.sql(dialect="duckdb")


def readable_tables(conn, user: User) -> dict[str, Optional[str]]:
    """Lowercased name of every table `user` may read -> None for the whole
    table, or the restricted SELECT to run in its place."""
    tables = conn.execute(
        "SELECT t.table_name, d.layer FROM information_schema.tables t "
        "LEFT JOIN _datasets d ON lower(d.table_name) = lower(t.table_name) "
        "WHERE t.table_schema = 'main' AND NOT starts_with(t.table_name, '_')"
    ).fetchall()
    if user.is_admin:
        return {table.lower(): None for table, _ in tables}
    rules = load_rules(conn, user.id, user.role_id)
    access = {}
    for table, layer in tables:
        rule = deciding_rule(rules, table.lower(), layer)
        if rule and rule["access"] != "none":
            access[table.lower()] = restricted_select(conn, table, rule)
    return access


def require_write(conn, user: User, table: str, layer: str) -> None:
    """`layer` is where a table that doesn't exist yet would land."""
    try:
        safe_identifier(table)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if user.is_admin:
        return
    row = conn.execute("SELECT layer FROM _datasets WHERE lower(table_name) = lower(?)", [table]).fetchone()
    rule = deciding_rule(load_rules(conn, user.id, user.role_id), table.lower(), row[0] if row else layer)
    if not rule or rule["access"] != "write":
        raise HTTPException(403, f"You don't have write access to {table}.")


# ─── First users, and the way back in ───────────────────────────────────

def turn_on(conn, users: list[tuple[str, str, str, str]], default_password: bool = False) -> str:
    """Creates the built-in roles and the first users, given as (username,
    name, password hash, role). Returns the id of the first, an admin."""
    ids = [new_id() for _ in users]
    conn.execute("BEGIN TRANSACTION")
    try:
        for role_id, name, description, permissions, rules in BUILTIN_ROLES:
            conn.execute("INSERT INTO _roles VALUES (?, ?, ?, ?)", [role_id, name, description, json.dumps(permissions)])
            for scope, level in rules:
                conn.execute("INSERT INTO _dataset_rules VALUES ('role', ?, ?, ?, '[]', '')", [role_id, scope, level])
        for user_id, user in zip(ids, users):
            conn.execute(
                "INSERT INTO _users (id, username, display_name, password_hash, role_id, default_password, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [user_id, *user, default_password, utcnow()],
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return ids[0]


if __name__ == "__main__":
    # `python run.py reset-password NAME`: for an admin who is locked out.
    import getpass

    name = sys.argv[1].strip().lower()
    with db_lock() as conn:
        if not conn.execute("SELECT 1 FROM _users WHERE username = ?", [name]).fetchone():
            sys.exit(f"No user named {name!r}.")
        password = getpass.getpass(f"New password for {name}: ")
        try:
            new_hash = hash_password(password)
        except HTTPException as e:
            sys.exit(e.detail)
        conn.execute("UPDATE _users SET password_hash = ?, default_password = FALSE, active = TRUE WHERE username = ?", [new_hash, name])
        conn.execute("DELETE FROM _sessions WHERE user_id IN (SELECT id FROM _users WHERE username = ?)", [name])
        record(conn, name, "auth.reset_password_cli", "ok", "")
    print(f"Password changed for {name}.")
