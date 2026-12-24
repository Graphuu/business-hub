"""Sign-in: first-admin setup, login, logout, own password."""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from access import (
    ADMIN_ROLE, DEFAULT_USERS, PERMISSIONS, User, access_control_on, authenticate, current_user, end_session,
    hash_password, record, reject_cross_site, start_session, turn_on, utcnow, verify_password,
)
from db import db_lock

# Setup, login and logout run without a user, so they check this themselves.
router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=[Depends(reject_cross_site)])

MAX_FAILED_LOGINS = 10
FAILED_LOGIN_WINDOW = timedelta(minutes=5)


class Credentials(BaseModel):
    username: str
    password: str


class SetupRequest(Credentials):
    display_name: str = ""


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


def clean_username(username: str) -> str:
    username = username.strip().lower()
    if not username or len(username) > 100 or any(c.isspace() for c in username):
        raise HTTPException(400, "Enter a username without spaces.")
    return username


@router.get("/me")
def me(request: Request):
    """`user` is null when access control is on and nobody is signed in."""
    with db_lock() as conn:
        user = authenticate(conn, request)
        enabled = access_control_on(conn)
    return {
        "access_control": enabled,
        "user": user and {
            "id": user.id, "username": user.username, "display_name": user.display_name,
            "role_name": user.role_name, "is_admin": user.is_admin, "permissions": user.permissions,
        },
        "all_permissions": PERMISSIONS,
    }


def _turn_on(users: list[tuple], detail: str, request: Request, response: Response, **options) -> dict:
    """Creates the first users and signs in as the first of them."""
    with db_lock() as conn:
        if access_control_on(conn):
            raise HTTPException(409, "Access control is already on. Ask an admin for an account.")
        start_session(conn, turn_on(conn, users, **options), request, response)
        record(conn, users[0][0], "auth.setup", "ok", detail)
    return {"ok": True}


@router.post("/setup")
def setup(body: SetupRequest, request: Request, response: Response):
    """Creates the first admin, which turns access control on."""
    username = clean_username(body.username)
    admin = (username, body.display_name.strip() or username, hash_password(body.password), ADMIN_ROLE)
    return _turn_on([admin], "access control turned on", request, response)


@router.post("/setup/defaults")
def setup_defaults(request: Request, response: Response):
    """Turns access control on with one ready-made user per built-in role."""
    users = [(username, name, hash_password(password), role) for username, name, password, role in DEFAULT_USERS]
    return _turn_on(users, "access control turned on with the default users", request, response, default_password=True)


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    username = clean_username(body.username)
    with db_lock() as conn:
        failures = conn.execute(
            "SELECT COUNT(*) FROM _audit_log WHERE action = 'auth.login' AND outcome = 'denied' AND username = ? AND at > ?",
            [username, utcnow() - FAILED_LOGIN_WINDOW],
        ).fetchone()[0]
        row = conn.execute("SELECT id, password_hash FROM _users WHERE username = ? AND active", [username]).fetchone()
    if failures >= MAX_FAILED_LOGINS:
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")

    # Outside the lock: hashing is slow on purpose.
    valid = verify_password(body.password, row and row[1])
    with db_lock() as conn:
        record(conn, username, "auth.login", "ok" if valid else "denied", "")
        if valid:
            conn.execute("UPDATE _users SET last_login_at = ? WHERE id = ?", [utcnow(), row[0]])
            start_session(conn, row[0], request, response)
    if not valid:
        raise HTTPException(401, "Wrong username or password.")
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    with db_lock() as conn:
        end_session(conn, request, response)
    return {"ok": True}


@router.post("/password")
def change_password(body: PasswordChange, request: Request, response: Response, user: User = Depends(current_user)):
    """Signs out every other session of this user."""
    new_hash = hash_password(body.new_password)
    with db_lock() as conn:
        row = conn.execute("SELECT password_hash FROM _users WHERE id = ?", [user.id]).fetchone()
    if not row or not verify_password(body.current_password, row[0]):
        raise HTTPException(400, "Current password is wrong.")
    with db_lock() as conn:
        conn.execute("UPDATE _users SET password_hash = ?, default_password = FALSE WHERE id = ?", [new_hash, user.id])
        conn.execute("DELETE FROM _sessions WHERE user_id = ?", [user.id])
        start_session(conn, user.id, request, response)
    return {"ok": True}
