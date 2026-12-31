"""Keep managed issue state behind the supervisor, even after removal."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from . import manager, manager_control
from .issue_delivery import Hold


def guard(out, policy, grant, slots):
    """Check ownership under the issue lock, before any non-preview cycle."""
    marker = out / ".manager-only"
    managed = manager_control.managed()
    denied = "Manager-owned issue state. Use manager serve or issues run --dry-run"
    try:
        marker.lstat()
    except FileNotFoundError:
        pass
    else:
        if not managed:
            raise Hold(denied)
        manager.private(marker)
    registry = manager.database()
    try:
        registry.lstat()
    except FileNotFoundError:
        if managed:
            raise Hold("Manager registry missing") from None
        return
    manager.private(registry.parent)
    manager.private(registry)
    key = f"{grant.host}:{grant.repository_id}"
    with closing(sqlite3.connect(registry.as_uri() + "?mode=ro", uri=True)) as db:
        if not managed:
            rows = db.execute("SELECT key,checkout,state FROM repos")
            for identity, checkout, state in rows:
                if identity == key or checkout == grant.checkout or Path(state) == out:
                    raise Hold(denied)
            return
        if (
            slots is None
            or os.getenv("FACTORY_MANAGER_DB") != str(registry)
            or os.getenv("FACTORY_MANAGER_ID") != key
            or not db.execute(
                """SELECT 1 FROM repos WHERE key=? AND checkout=? AND state=?
                   AND policy=? AND grants IS ? AND slots=? AND token=?""",
                (
                    key,
                    grant.checkout,
                    grant.state,
                    str(policy),
                    os.getenv("FACTORY_MANAGER_POLICY"),
                    slots,
                    os.getenv("FACTORY_MANAGER_TOKEN"),
                ),
            ).fetchone()
        ):
            raise Hold("Manager registration does not match this cycle")
    manager_control.check_active()
    if marker.exists():
        return
    marker.touch(mode=0o600, exist_ok=False)
    directory = os.open(out, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
