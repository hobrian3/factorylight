"""One supervisor, independent short-lived issue watcher cycles."""

import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from threading import Event

from . import issue_delivery, manager, manager_alerts, manager_control


def location(key):
    return manager.database().parent / hashlib.sha256(key.encode()).hexdigest()


@contextmanager
def lock(path):
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield handle.fileno()


def running():
    path = manager.database().with_suffix(".lock")
    if not path.exists():
        return False
    try:
        with lock(path):
            return False
    except BlockingIOError:
        return True


def child():
    manager_control.check_active()
    with manager.registry() as db:
        row = db.execute(
            "SELECT * FROM repos WHERE key=?", (os.environ["FACTORY_MANAGER_ID"],)
        ).fetchone()
    repo, policy = Path(row["repo"]), Path(row["policy"])
    p, _, pin, verification = manager.inspect_inputs(repo, policy)
    if (
        pin != row["pin"]
        or verification != row["verification"]
        or p.state != row["state"]
        or p.checkout != row["checkout"]
    ):
        raise ValueError("Registration changed")
    try:
        issue_delivery.cycle(
            repo,
            policy,
            watch=True,
            slots=row["slots"],
            installation_lock=int(os.environ["FACTORY_MANAGER_LEASE"]),
        )
    except BlockingIOError:
        raise SystemExit(75) from None


def launch(row, lease, installation):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FACTORY_MANAGER_")}
    env.update(
        FACTORY_HOME=row["state"],
        FACTORY_MANAGER_DB=str(manager.database()),
        FACTORY_MANAGER_ID=row["key"],
        FACTORY_MANAGER_TOKEN=row["token"],
        FACTORY_MANAGER_LEASE=str(lease),
    )
    if installation is not None:
        env["FACTORY_MANAGER_INSTALLATION"] = str(installation)
    if row["grants"]:
        env["FACTORY_MANAGER_POLICY"] = row["grants"]
    return subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            "from software_factory.manager_service import child; child()",
        ],
        env=env,
        pass_fds=(lease,) if installation is None else (lease, installation),
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def reserve(db, now):
    with db:
        db.execute("BEGIN IMMEDIATE")
        settings = db.execute("SELECT * FROM settings").fetchone()
        if settings["paused"]:
            return
        used, count = db.execute(
            "SELECT coalesce(sum(slots),0),count(*) FROM repos WHERE token IS NOT NULL"
        ).fetchone()
        free = max(0, settings["jobs"] - used)
        # Bound simultaneous network polls independently of implementation slots.
        if count >= settings["jobs"] + 4:
            return
        row = db.execute(
            """SELECT * FROM repos WHERE paused=0 AND token IS NULL
            AND (due<=? OR (waiting AND ?>0)) ORDER BY turn,target LIMIT 1""",
            (now, free),
        ).fetchone()
        if not row:
            return
        slots = min(row["jobs"], free)
        db.execute(
            """UPDATE repos SET token=?,slots=?,started=?,turn=?,waiting=0,
            result='running' WHERE key=?""",
            (uuid.uuid4().hex, slots, now, now if slots else row["turn"], row["key"]),
        )
        return manager.lookup(db, row["target"])


def finish(db, row, result, now):
    observed = manager_alerts.issues(row)
    with db:
        failures = 0 if result in ("complete", "polled") else row["failures"] + 1
        interval = db.execute("SELECT interval FROM settings").fetchone()[0]
        due = now + interval * (2 ** min(failures, 5))
        updated = db.execute(
            """UPDATE repos SET token=NULL,slots=0,result=?,finished=?,due=?,failures=?,waiting=?
            WHERE key=? AND token=?""",
            (result, now, due, failures, result == "polled", row["key"], row["token"]),
        )
        if not updated.rowcount:
            return
        changes = manager_alerts.transitions(db, row["key"], result, observed)
    manager_alerts.emit(row["key"], now, changes)
    event = dict(time=now, repository=row["key"], result=result, slots=row["slots"])
    line = json.dumps(event)
    print(line, flush=True)
    try:
        path = location(row["key"]).with_suffix(".jsonl")
        if path.exists() and path.stat().st_size >= 1_000_000:
            path.replace(path.with_suffix(".previous"))
        with path.open("a") as stream:
            print(line, file=stream)
    except OSError:
        print(
            json.dumps(dict(repository=row["key"], result="log_error")), file=sys.stderr
        )


def recover(db, active):
    # A surviving child (including a parallel implementation) retains its lease.
    for row in db.execute("SELECT * FROM repos WHERE token IS NOT NULL").fetchall():
        if row["key"] in active:
            continue
        try:
            with lock(location(row["key"]).with_suffix(".lock")):
                finish(db, row, "interrupted", time.time())
        except BlockingIOError:
            # Retain capacity but revoke any further dispatch by an orphan.
            with db:
                db.execute(
                    "UPDATE repos SET result='stopping' WHERE key=? AND token=?",
                    (row["key"], row["token"]),
                )


def tick(db, active, installation, stopping=None):
    for key, (row, proc, deadline, terminated) in list(active.items()):
        code = proc.poll()
        now = time.monotonic()
        if code is None:
            if now >= deadline or (
                not terminated and stopping is not None and now >= stopping
            ):
                with db:
                    db.execute(
                        "UPDATE repos SET result='stopping' WHERE key=? AND token=?",
                        (key, row["token"]),
                    )
                try:
                    os.killpg(
                        proc.pid, signal.SIGKILL if terminated else signal.SIGTERM
                    )
                except ProcessLookupError:
                    pass
                active[key] = (row, proc, now + 5, True)
            continue
        del active[key]
        result = (
            "timeout"
            if terminated
            else "busy"
            if code == 75
            else "failed"
            if code
            else "complete"
            if row["slots"]
            else "polled"
        )
        try:
            with lock(location(key).with_suffix(".lock")):
                finish(db, row, result, time.time())
        except BlockingIOError:
            pass
    recover(db, active)
    if stopping is not None:
        return
    while row := reserve(db, time.time()):
        key = row["key"]
        try:
            with lock(location(key).with_suffix(".lock")) as lease:
                proc = launch(row, lease, installation)
            active[key] = (row, proc, time.monotonic() + row["timeout"], False)
        except (OSError, ValueError):
            finish(db, row, "launch_failed", time.time())


def supervise(installation=None):
    stop = Event()
    active = {}
    with manager.registry() as db, lock(manager.database().with_suffix(".lock")):
        previous = {
            sig: signal.signal(sig, lambda *_: stop.set())
            for sig in (signal.SIGTERM, signal.SIGINT)
        }
        try:
            while not stop.is_set():
                tick(db, active, installation)
                stop.wait(0.5)
        finally:
            deadline = time.monotonic() + 25
            while active:
                tick(db, active, installation, deadline)
                time.sleep(0.2)
            for sig, handler in previous.items():
                signal.signal(sig, handler)
