"""Guardrails on what the AI may see, where it may run and how often.

An admin sets one policy (stored in `_settings`). It applies on top of
the dataset rules in access.py: the AI Builder only ever gets tables its
user can read in full, minus the ones the policy blocks.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

from access import User, readable_tables, record, utcnow

POLICY_KEY = "ai_policy"
REDACTED = "[redacted]"

# samples: names, types, stats, min/max and sample rows. schema: no values.
Level = Literal["samples", "schema", "blocked"]


class AIPolicyError(RuntimeError):
    """The policy forbids this AI call."""


class AIPolicy(BaseModel):
    enabled: bool = True
    local_only: bool = False
    daily_limit: int = Field(default=0, ge=0)  # generations per user per UTC day; 0 = no limit
    default_level: Level = "samples"
    datasets: dict[str, Level] = Field(default_factory=dict)  # lowercased table name -> level
    # Values of columns whose name contains one of these never leave.
    sensitive_columns: list[str] = Field(default_factory=lambda: [
        "email", "phone", "mobile", "address", "birth", "ssn", "cpf", "passport", "salary",
        "iban", "credit_card", "card_number", "password", "secret", "token", "api_key",
    ])


# Emails, card-length digit runs, US SSNs and Brazilian CPFs, wherever they appear.
_PII_VALUE = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.-]+"
    r"|(?<![\d.])(?:\d[ -]?){13,18}\d(?!\d)"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"
)


def scrub(text: str) -> str:
    return _PII_VALUE.sub(REDACTED, text)


def safe_value(policy: AIPolicy, column: str, value):
    if value is None:
        return None
    if any(s in column.lower() for s in policy.sensitive_columns):
        return REDACTED
    text = str(value)
    cleaned = scrub(text)
    return value if cleaned == text else cleaned


def load_policy(conn) -> AIPolicy:
    row = conn.execute("SELECT value FROM _settings WHERE key = ?", [POLICY_KEY]).fetchone()
    return AIPolicy.model_validate_json(row[0]) if row else AIPolicy()


def save_policy(conn, policy: AIPolicy) -> None:
    policy.datasets = {t.lower(): level for t, level in policy.datasets.items()}
    policy.sensitive_columns = [s for s in (c.strip().lower() for c in policy.sensitive_columns) if s]
    conn.execute(
        "INSERT INTO _settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [POLICY_KEY, policy.model_dump_json()],
    )


def ai_tables(conn, user: User, policy: AIPolicy) -> dict[str, Level]:
    """Tables the AI may use for this user -> how much of each it may see.
    Masked or filtered tables are left out: plans build new tables."""
    levels = {t: policy.datasets.get(t, policy.default_level) for t, restricted in readable_tables(conn, user).items() if restricted is None}
    return {t: level for t, level in levels.items() if level != "blocked"}


def generations_today(conn, user: User) -> int:
    midnight = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return conn.execute(
        "SELECT COUNT(*) FROM _audit_log WHERE action = 'ai.generate' AND username = ? AND at >= ?", [user.username, midnight]
    ).fetchone()[0]


def authorize_generation(conn, user: User, policy: AIPolicy, detail: str) -> None:
    """Checks the policy and logs what is about to be sent. Logged up front,
    under the same lock, so parallel requests count toward the limit."""
    if not policy.enabled:
        raise AIPolicyError("AI is turned off by your administrator.")
    if policy.daily_limit and generations_today(conn, user) >= policy.daily_limit:
        raise AIPolicyError(f"You've used all {policy.daily_limit} AI generations for today.")
    record(conn, user.username, "ai.generate", "ok", detail)
    user.audit = None
