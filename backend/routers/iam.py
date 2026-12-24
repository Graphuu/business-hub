"""Governance admin: users, roles, dataset rules, AI policy, audit log.
Every endpoint is admin-only."""

import json
from typing import Literal, Optional

import duckdb
import sqlglot
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from access import (
    ADMIN_ROLE, PERMISSIONS, User, access_control_on, deciding_rule, hash_password, load_rules,
    require_admin, restricted_select, utcnow,
)
from ai_guardrails import AIPolicy, load_policy, save_policy
from db import db_lock, new_id, safe_identifier
from routers.auth import clean_username
from sql_guard import SqlGuardError, validate_read_only_sql

router = APIRouter(prefix="/api/iam", tags=["iam"])

LAYERS = ("bronze", "silver", "gold")


class UserCreate(BaseModel):
    username: str
    display_name: str = ""
    role_id: str
    password: str


class UserUpdate(BaseModel):
    display_name: str = ""
    role_id: str
    active: bool = True
    password: Optional[str] = None  # omitted/empty keeps the current one


class RoleBody(BaseModel):
    name: str
    description: str = ""
    permissions: list[str] = Field(default_factory=list)


class RuleBody(BaseModel):
    subject_type: Literal["user", "role"]
    subject_id: str
    scope: str  # a table name, 'layer:<layer>' or '*'
    access: Literal["none", "read", "write"]
    masked_columns: list[str] = Field(default_factory=list)
    row_filter: str = ""


# ─── Users ──────────────────────────────────────────────────────────────

def _role_name(conn, role_id: str) -> str:
    row = conn.execute("SELECT name FROM _roles WHERE id = ?", [role_id]).fetchone()
    if not row:
        raise HTTPException(400, "Choose an existing role.")
    return row[0]


def _get_user(conn, user_id: str) -> tuple:
    row = conn.execute("SELECT username, role_id, active FROM _users WHERE id = ?", [user_id]).fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    return row


def _keep_an_admin(conn, user_id: str) -> None:
    """Without one, nobody could manage access; with no users at all,
    access control would silently turn itself off."""
    others = conn.execute("SELECT 1 FROM _users WHERE role_id = ? AND active AND id <> ? LIMIT 1", [ADMIN_ROLE, user_id]).fetchone()
    if not others:
        raise HTTPException(409, "This is the last active admin. Make someone else an admin first.")


@router.get("/users")
def list_users(admin: User = Depends(require_admin)):
    with db_lock() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.display_name, u.role_id, r.name, u.active, u.last_login_at, u.default_password "
            "FROM _users u JOIN _roles r ON r.id = u.role_id ORDER BY u.username"
        ).fetchall()
    keys = ("id", "username", "display_name", "role_id", "role_name", "active", "last_login_at", "default_password")
    return [dict(zip(keys, r)) for r in rows]


@router.post("/users")
def create_user(body: UserCreate, admin: User = Depends(require_admin)):
    username = clean_username(body.username)
    password_hash = hash_password(body.password)
    with db_lock() as conn:
        if not access_control_on(conn):
            raise HTTPException(409, "Create the first admin to turn access control on.")
        role_name = _role_name(conn, body.role_id)
        if conn.execute("SELECT 1 FROM _users WHERE username = ?", [username]).fetchone():
            raise HTTPException(409, f"There is already a user named {username}.")
        user_id = new_id()
        conn.execute(
            "INSERT INTO _users (id, username, display_name, password_hash, role_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [user_id, username, body.display_name.strip() or username, password_hash, body.role_id, utcnow()],
        )
    admin.audit = f"{username} as {role_name}"
    return {"id": user_id}


@router.put("/users/{user_id}")
def update_user(user_id: str, body: UserUpdate, admin: User = Depends(require_admin)):
    password_hash = hash_password(body.password) if body.password else None
    with db_lock() as conn:
        username, old_role, was_active = _get_user(conn, user_id)
        role_name = _role_name(conn, body.role_id)
        if old_role == ADMIN_ROLE and was_active and (body.role_id != ADMIN_ROLE or not body.active):
            _keep_an_admin(conn, user_id)
        conn.execute(
            "UPDATE _users SET display_name = ?, role_id = ?, active = ? WHERE id = ?",
            [body.display_name.strip() or username, body.role_id, body.active, user_id],
        )
        if password_hash:
            conn.execute("UPDATE _users SET password_hash = ?, default_password = FALSE WHERE id = ?", [password_hash, user_id])
        if password_hash or not body.active:
            conn.execute("DELETE FROM _sessions WHERE user_id = ?", [user_id])
    admin.audit = f"{username}: {role_name}, {'active' if body.active else 'inactive'}{', new password' if password_hash else ''}"
    return {"ok": True}


@router.delete("/users/{user_id}")
def delete_user(user_id: str, admin: User = Depends(require_admin)):
    with db_lock() as conn:
        username, role_id, active = _get_user(conn, user_id)
        if role_id == ADMIN_ROLE and active:
            _keep_an_admin(conn, user_id)
        conn.execute("DELETE FROM _sessions WHERE user_id = ?", [user_id])
        conn.execute("DELETE FROM _dataset_rules WHERE subject_type = 'user' AND subject_id = ?", [user_id])
        conn.execute("DELETE FROM _users WHERE id = ?", [user_id])
    admin.audit = username
    return {"ok": True}


# ─── Roles ──────────────────────────────────────────────────────────────

def _check_role(body: RoleBody) -> None:
    if not body.name.strip():
        raise HTTPException(400, "Name the role.")
    if set(body.permissions) - PERMISSIONS.keys():
        raise HTTPException(400, "Unknown permission.")


@router.get("/roles")
def list_roles(admin: User = Depends(require_admin)):
    with db_lock() as conn:
        rows = conn.execute(
            "SELECT r.id, r.name, r.description, r.permissions, (SELECT COUNT(*) FROM _users u WHERE u.role_id = r.id) "
            "FROM _roles r ORDER BY r.id <> ?, r.name", [ADMIN_ROLE],
        ).fetchall()
    return [
        {"id": r[0], "name": r[1], "description": r[2], "permissions": json.loads(r[3]), "user_count": r[4], "is_admin": r[0] == ADMIN_ROLE}
        for r in rows
    ]


@router.post("/roles")
def create_role(body: RoleBody, admin: User = Depends(require_admin)):
    _check_role(body)
    role_id = new_id()
    with db_lock() as conn:
        conn.execute("INSERT INTO _roles VALUES (?, ?, ?, ?)", [role_id, body.name.strip(), body.description, json.dumps(body.permissions)])
    admin.audit = f"{body.name}: {', '.join(body.permissions) or 'no permissions'}"
    return {"id": role_id}


@router.put("/roles/{role_id}")
def update_role(role_id: str, body: RoleBody, admin: User = Depends(require_admin)):
    _check_role(body)
    if role_id == ADMIN_ROLE:
        raise HTTPException(409, "The Admin role can't be changed.")
    with db_lock() as conn:
        _role_name(conn, role_id)
        conn.execute(
            "UPDATE _roles SET name = ?, description = ?, permissions = ? WHERE id = ?",
            [body.name.strip(), body.description, json.dumps(body.permissions), role_id],
        )
    admin.audit = ", ".join(body.permissions) or "no permissions"
    return {"ok": True}


@router.delete("/roles/{role_id}")
def delete_role(role_id: str, admin: User = Depends(require_admin)):
    if role_id == ADMIN_ROLE:
        raise HTTPException(409, "The Admin role can't be deleted.")
    with db_lock() as conn:
        if conn.execute("SELECT 1 FROM _users WHERE role_id = ? LIMIT 1", [role_id]).fetchone():
            raise HTTPException(409, "Users still have this role. Give them another one first.")
        conn.execute("DELETE FROM _dataset_rules WHERE subject_type = 'role' AND subject_id = ?", [role_id])
        conn.execute("DELETE FROM _roles WHERE id = ?", [role_id])
    return {"ok": True}


# ─── Dataset rules ──────────────────────────────────────────────────────

def _subject(conn, subject_type: str, subject_id: str) -> tuple[str, str]:
    """(display name, role id)"""
    if subject_type == "role":
        return _role_name(conn, subject_id), subject_id
    username, role_id, _ = _get_user(conn, subject_id)
    return username, role_id


@router.get("/access/{subject_type}/{subject_id}")
def get_access(subject_type: Literal["user", "role"], subject_id: str, admin: User = Depends(require_admin)):
    """Each scope with this subject's own rule, and for each dataset the
    rule that actually decides."""
    with db_lock() as conn:
        _, role_id = _subject(conn, subject_type, subject_id)
        rules = load_rules(conn, subject_id if subject_type == "user" else "", role_id)
        datasets = conn.execute("SELECT id, name, lower(table_name), layer FROM _datasets ORDER BY layer, name").fetchall()
    return {
        "is_admin": role_id == ADMIN_ROLE,
        "scopes": [{"scope": s, "rule": rules.get((subject_type, s))} for s in ("*", *(f"layer:{layer}" for layer in LAYERS))],
        "datasets": [
            {"id": d[0], "name": d[1], "scope": d[2], "layer": d[3], "rule": rules.get((subject_type, d[2])), "effective": deciding_rule(rules, d[2], d[3])}
            for d in datasets
        ],
    }


def _check_row_filter(conn, body: RuleBody) -> None:
    try:
        select = restricted_select(conn, body.scope, {"masked_columns": [], "row_filter": body.row_filter})
        validate_read_only_sql(select, {body.scope})
        conn.execute(f"SELECT * FROM ({select}) LIMIT 0")
    except (SqlGuardError, duckdb.Error, sqlglot.errors.SqlglotError) as e:
        raise HTTPException(400, f"Row filter doesn't work on {body.scope}: {str(e).splitlines()[0]}")


@router.put("/rules")
def put_rule(body: RuleBody, admin: User = Depends(require_admin)):
    body.scope = body.scope.strip().lower()
    body.row_filter = body.row_filter.strip()
    body.masked_columns = [c for c in (c.strip() for c in body.masked_columns) if c]
    is_table = body.scope != "*" and body.scope not in [f"layer:{layer}" for layer in LAYERS]
    if is_table:
        try:
            safe_identifier(body.scope)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if body.access != "read" and (body.masked_columns or body.row_filter):
        raise HTTPException(400, "Masks and row filters only go with read access.")
    if body.row_filter and not is_table:
        raise HTTPException(400, "A row filter needs a single dataset.")
    with db_lock() as conn:
        name, role_id = _subject(conn, body.subject_type, body.subject_id)
        if role_id == ADMIN_ROLE:
            raise HTTPException(409, "Admins always have full access, so rules don't apply to them.")
        if body.row_filter:
            _check_row_filter(conn, body)
        conn.execute(
            "INSERT INTO _dataset_rules VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (subject_type, subject_id, scope) DO UPDATE SET "
            "access = excluded.access, masked_columns = excluded.masked_columns, row_filter = excluded.row_filter",
            [body.subject_type, body.subject_id, body.scope, body.access, json.dumps(body.masked_columns), body.row_filter],
        )
    masks = f", masks {', '.join(body.masked_columns)}" if body.masked_columns else ""
    rows = f", only rows where {body.row_filter}" if body.row_filter else ""
    admin.audit = f"{body.subject_type} {name} on {body.scope}: {body.access}{masks}{rows}"
    return {"ok": True}


@router.delete("/rules/{subject_type}/{subject_id}/{scope}")
def delete_rule(subject_type: Literal["user", "role"], subject_id: str, scope: str, admin: User = Depends(require_admin)):
    with db_lock() as conn:
        name, _ = _subject(conn, subject_type, subject_id)
        conn.execute("DELETE FROM _dataset_rules WHERE subject_type = ? AND subject_id = ? AND scope = ?", [subject_type, subject_id, scope])
    admin.audit = f"{subject_type} {name} on {scope}"
    return {"ok": True}


# ─── AI policy and audit log ────────────────────────────────────────────

@router.get("/ai-policy")
def get_ai_policy(admin: User = Depends(require_admin)):
    with db_lock() as conn:
        return load_policy(conn)


@router.put("/ai-policy")
def put_ai_policy(body: AIPolicy, admin: User = Depends(require_admin)):
    with db_lock() as conn:
        save_policy(conn, body)
    admin.audit = body.model_dump_json()
    return body


@router.get("/audit")
def get_audit(q: str = "", limit: int = 200, admin: User = Depends(require_admin)):
    with db_lock() as conn:
        rows = conn.execute(
            "SELECT at, username, action, outcome, detail FROM _audit_log "
            "WHERE contains(lower(concat_ws(' ', username, action, outcome, detail)), lower(?)) ORDER BY at DESC LIMIT ?",
            [q.strip(), max(1, min(limit, 1000))],
        ).fetchall()
    return [{"at": f"{r[0].isoformat()}Z", "username": r[1], "action": r[2], "outcome": r[3], "detail": r[4]} for r in rows]
