"""Charge managed provider sessions before dispatch, never on completion."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_sessions (
    day TEXT NOT NULL,
    repo TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('planner', 'implementer', 'reviewer')),
    calls INTEGER NOT NULL CHECK (calls > 0),
    PRIMARY KEY (day, repo, role)
);
"""


def managed() -> bool:
    # A partial configuration must not silently disable enforcement.
    return any(
        name in os.environ
        for name in (
            "FACTORY_MANAGER_DB",
            "FACTORY_MANAGER_ID",
            "FACTORY_MANAGER_TOKEN",
        )
    )


def _today():
    return datetime.now(UTC).date().isoformat()


def usage(db, key=None):
    """Return today's UTC totals for all registrations or one registration."""
    day = _today()
    sql = "SELECT role, SUM(calls) FROM provider_sessions WHERE day=?"
    args = [day]
    if key is not None:
        sql += " AND repo=?"
        args.append(key)
    roles = dict(planner=0, implementer=0, reviewer=0)
    for role, calls in db.execute(sql + " GROUP BY role", args):
        roles[role] = calls
    return dict(day=day, total=sum(roles.values()), roles=roles)


def check_active() -> None:
    _authorize(None)


def check_claim(profile, signature):
    _authorize(None, claim=(profile, signature))


class Exhausted(ValueError):
    """A known denial before a provider invocation."""


def available():
    try:
        _authorize("planner", preview=True)
    except Exhausted:
        return False
    return True


def reserve(role: str) -> None:
    _authorize(role)


def _authorize(role, *, preview=False, claim=None):
    if not managed():
        return
    path = Path(os.getenv("FACTORY_MANAGER_DB", ""))
    key = os.getenv("FACTORY_MANAGER_ID", "")
    if not path.is_absolute() or not key.strip():
        raise ValueError("Invalid manager configuration")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
            # Serialize both limit checks and the charge across worker processes.
            db.execute("BEGIN IMMEDIATE" if role is not None else "BEGIN")
            row = db.execute(
                """SELECT s.daily_calls, r.daily_calls FROM settings s JOIN repos r ON r.key=?
                   WHERE s.id=1 AND s.paused=0 AND r.paused=0""",
                (key,),
            ).fetchone()
            if not row:
                raise ValueError("Manager paused or registration inactive")
            token = os.getenv("FACTORY_MANAGER_TOKEN")
            cycle = db.execute(
                """SELECT policy, pin, repo, verification FROM repos
                   WHERE key=? AND token=? AND result='running'""",
                (key, token),
            ).fetchone()
            if not token or not cycle:
                raise ValueError("Manager cycle inactive")
            policy, pin, repo, verification = cycle
            if not isinstance(policy, str) or not Path(policy).is_absolute():
                raise ValueError("Invalid manager policy path")
            if hashlib.sha256(Path(policy).read_bytes()).hexdigest() != pin:
                raise ValueError("Manager policy changed")
            if not isinstance(verification, str) or not isinstance(repo, str):
                raise ValueError("Invalid manager verification registration")
            if claim is not None:
                profile, signature = claim
                pins = json.loads(verification)
                if not isinstance(pins, dict) or pins.get(profile) != signature:
                    raise ValueError("Registration changed")
                return
            from . import manager

            _, _, current_pin, current = manager.inspect_inputs(
                Path(repo), Path(policy)
            )
            if current_pin != pin or current != verification:
                raise ValueError("Registration changed")
            if role is None:
                return
            day = _today()
            total, local = db.execute(
                """SELECT COALESCE(SUM(calls), 0),
                          COALESCE(SUM(calls) FILTER (WHERE repo=?), 0)
                   FROM provider_sessions WHERE day=?""",
                (key, day),
            ).fetchone()
            for scope, limit, used in zip(
                ("global", "repository"), row, (total, local), strict=True
            ):
                if type(limit) is not int or used >= limit:
                    raise Exhausted(f"Manager {scope} daily provider budget exhausted")
            if preview:
                return
            db.execute(
                """INSERT INTO provider_sessions(day, repo, role, calls) VALUES(?,?,?,1)
                   ON CONFLICT(day, repo, role) DO UPDATE SET calls=calls+1""",
                (day, key, role),
            )
            db.commit()
    except (sqlite3.Error, OSError) as exc:
        raise ValueError("Manager database or policy unavailable or invalid") from exc
