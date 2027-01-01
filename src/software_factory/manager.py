"""Private local registry. A registration limits a grant, never replaces it."""

import hashlib
import json
import os
import sqlite3
import subprocess
import time
import tomllib
from contextlib import closing, contextmanager
from pathlib import Path

import typer

from . import github, host_registry, issue_delivery, workspace

app = typer.Typer(help="Manage issue and pull request workers on one host.")
host_registry.register(app)


def database():
    return (
        Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state"))
        / "factorylight-manager/registry.sqlite3"
    )


def private(path):
    info = path.stat()
    if (
        path.resolve() != path
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or (path.is_file() and info.st_nlink != 1)
        or any((p / ".git").exists() for p in (path, *path.parents))
    ):
        raise ValueError("Use an absolute private operator-owned path without links")


@contextmanager
def registry():
    from .manager_control import SCHEMA

    path = database()
    if (
        not path.is_absolute()
        or path.resolve() != path
        or any((p / ".git").exists() for p in path.parents)
    ):
        raise ValueError("Keep the manager state outside Git")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(path.parent)
    if not path.exists():
        path.touch(mode=0o600)
    private(path)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(
            """
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, paused INTEGER,
            daily_calls INTEGER, jobs INTEGER, interval INTEGER);
        INSERT OR IGNORE INTO settings VALUES(1,1,0,1,60);
        CREATE TABLE IF NOT EXISTS pr_schedule(id INTEGER PRIMARY KEY, open_pr INTEGER,
            pending_ci INTEGER, idle INTEGER);
        CREATE TABLE IF NOT EXISTS repos(key TEXT PRIMARY KEY, target TEXT UNIQUE,
            checkout TEXT UNIQUE, repo TEXT, state TEXT, policy TEXT, pin TEXT,
            paths TEXT, verification TEXT, grants TEXT, paused INTEGER DEFAULT 1, daily_calls INTEGER,
            jobs INTEGER, timeout INTEGER, token TEXT, slots INTEGER DEFAULT 0,
            due REAL DEFAULT 0, turn REAL DEFAULT 0, waiting INTEGER DEFAULT 0, started REAL, finished REAL,
            failures INTEGER DEFAULT 0, result TEXT DEFAULT 'registered');
        """
            + SCHEMA
            + host_registry.SCHEMA
        )
        yield db


@contextmanager
def command():
    try:
        with registry() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
        raise typer.BadParameter(
            "Check private paths, policy, registration and permissions"
        ) from exc


def lookup(db, target):
    row = db.execute("SELECT * FROM repos WHERE target=?", (target,)).fetchone()
    if row is None:
        raise typer.BadParameter("Unknown repository")
    return row


def overlaps(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def inspect_inputs(repo, policy):
    private(policy)
    raw = github.read_private(policy)
    if not raw:
        raise ValueError("Missing policy")
    state = Path(tomllib.loads(raw)["state"])
    private(state)
    if (
        not state.is_dir()
        or not (repo / ".git").is_dir()
        or workspace.git(repo, "rev-parse", "--show-toplevel").decode().strip()
        != str(repo)
    ):
        raise ValueError("Dedicated checkout and state required")
    p, signature, *_ = issue_delivery.load(repo, policy, state)
    signatures = {"default": signature}
    paths = [repo, state, policy]
    if p.maintenance_review:
        review = Path(p.maintenance_review)
        private(review)
        issue_delivery.external(repo, review)
        if not github.read_private(review):
            raise ValueError("Missing maintenance review grant")
        paths.append(review)
        signatures["maintenance_review"] = hashlib.sha256(
            review.read_bytes()
        ).hexdigest()
    for issue, profile in [(None, p.default_profile()), *p.profile_paths().items()]:
        if issue is not None:
            if not issue.isdecimal() or str(int(issue)) != issue or int(issue) < 1:
                raise ValueError("Invalid issue profile ID")
            current, signatures[issue], *_ = issue_delivery.load_inputs(
                repo, policy, state, int(issue)
            )
            if current != p:
                raise ValueError("Policy changed")
        path = Path(profile)
        private(path)
        paths.append(path)
        spec = issue_delivery.parse(path.read_bytes())
        for name in issue_delivery.verification_paths(spec):
            source = path.parent / name
            private(source)
            paths.append(source)
    if github.read_private(policy) != raw:
        raise ValueError("Policy changed")
    return (
        p,
        paths,
        hashlib.sha256(policy.read_bytes()).hexdigest(),
        json.dumps(signatures, sort_keys=True),
    )


@app.command()
def onboard(
    repo: Path = typer.Option(...),
    policy: Path = typer.Option(...),
    daily_calls: int = typer.Option(0, min=0),
    timeout: int = typer.Option(3600, min=30, max=86400),
    grants: Path | None = None,
):
    """Register a dedicated checkout paused. Do not contact GitHub."""
    repo, policy = repo.resolve(), policy.absolute()
    try:
        p, paths, pin, verification = inspect_inputs(repo, policy)
        if grants is not None:
            grants = grants.absolute()
            private(grants)
            issue_delivery.external(repo, grants)
            if grants in paths or not github.read_private(grants):
                raise ValueError("Missing grants")
            paths.append(grants)
        for path in paths:
            if path.resolve() != path or overlaps(path, database().parent):
                raise ValueError("Unsafe path")
        if any(overlaps(paths[1], path) for path in [repo, *paths[2:]]):
            raise ValueError("Separate state required")
    except (
        KeyError,
        TypeError,
        ValueError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        raise typer.BadParameter(
            "Check the dedicated checkout, private state, policy and verification inputs"
        ) from exc
    key = f"{p.host}:{p.repository_id}"
    with command() as db:
        for pr in db.execute("SELECT * FROM pr_targets"):
            ctx = host_registry.context(pr)
            if (
                ctx.repo.lower() == p.target.lower()
                or ctx.repository_id == p.repository_id
                or (ctx.key and any(overlaps(Path(ctx.key), path) for path in paths))
            ):
                raise typer.BadParameter(
                    "Register issues first, then explicitly link PR ownership"
                )
        for row in db.execute("SELECT paths FROM repos"):
            if any(
                overlaps(Path(old), path)
                for old in json.loads(row["paths"])
                for path in paths
            ):
                raise typer.BadParameter("Registration paths overlap")
        db.execute(
            """INSERT INTO repos(key,target,checkout,repo,state,policy,pin,paths,verification,grants,daily_calls,jobs,timeout)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                p.target,
                p.checkout,
                str(repo),
                p.state,
                str(policy),
                pin,
                json.dumps(list(map(str, paths))),
                verification,
                str(grants) if grants else None,
                daily_calls,
                p.jobs,
                timeout,
            ),
        )
    typer.echo(f"{p.target}: registered paused")


@app.command()
def remove(target: str):
    """Unregister a paused idle target without deleting evidence."""
    with command() as db:
        pr = host_registry.find(db, target)
        if pr:
            host_registry.remove(db, host_registry.get(db, target))
            if not pr["managed"]:
                return
        row = lookup(db, target)
        if not row["paused"] or row["token"]:
            raise typer.BadParameter("Pause and wait for the cycle to exit first")
        db.execute("DELETE FROM repos WHERE target=?", (target,))


def switch(target, paused):
    with command() as db:
        if target is not None:
            pr = host_registry.find(db, target)
            if pr:
                host_registry.get(db, target)
                db.execute(
                    "UPDATE pr_targets SET paused=?,epoch=epoch+1,due=0 WHERE target=?",
                    (paused, target),
                )
                if not pr["managed"]:
                    return
            lookup(db, target)
            db.execute(
                "UPDATE repos SET paused=?, due=0 WHERE target=?", (paused, target)
            )
        else:
            db.execute("UPDATE settings SET paused=?", (paused,))
            db.execute("UPDATE pr_targets SET epoch=epoch+1")


@app.command()
def pause(target: str | None = None):
    """Block new dispatches. Omit --target for an emergency global pause."""
    switch(target, True)


@app.command()
def resume(target: str | None = None):
    """Clear only the selected pause. Global resume preserves individual pauses."""
    switch(target, False)


@app.command()
def configure(
    jobs: int = typer.Option(..., min=1, max=32),
    daily_calls: int = typer.Option(..., min=0),
    interval: int = typer.Option(60, min=1, max=86400),
):
    """Set capacity, daily calls and base poll seconds. Reset PR overrides."""
    with command() as db:
        db.execute(
            "UPDATE settings SET jobs=?,daily_calls=?,interval=?",
            (jobs, daily_calls, interval),
        )
        db.execute("DELETE FROM pr_schedule")


@app.command()
def schedule(
    issues: int = typer.Option(..., min=1, max=86400),
    open_pr: int = typer.Option(..., min=1, max=86400),
    pending_ci: int = typer.Option(..., min=1, max=86400),
    idle: int = typer.Option(..., min=1, max=86400),
):
    """Set polling seconds without changing budgets, grants or existing deadlines."""
    with command() as db:
        db.execute("UPDATE settings SET interval=?", (issues,))
        db.execute(
            "INSERT OR REPLACE INTO pr_schedule VALUES(1,?,?,?)",
            (open_pr, pending_ci, idle),
        )


def pr_schedule(db):
    row = db.execute("SELECT open_pr,pending_ci,idle FROM pr_schedule").fetchone()
    if row:
        return dict(row)
    return dict.fromkeys(
        ("open_pr", "pending_ci", "idle"),
        db.execute("SELECT interval FROM settings").fetchone()[0],
    )


@app.command()
def poll_now(target: str, issues: bool = False):
    """Request one normal PR cycle, or an authorized issue cycle with --issues."""
    from .manager_service import location, lock

    with command() as db:
        row = lookup(db, target) if issues else host_registry.cli_target(db, target)
        if row["paused"] or db.execute("SELECT paused FROM settings").fetchone()[0]:
            raise typer.BadParameter("Polling is paused")
        if (
            row["failures"]
            or db.execute(
                "SELECT 1 FROM pr_targets JOIN pr_backoff USING(registration) WHERE target=? AND until>?",
                (target, time.time()),
            ).fetchone()
        ):
            raise typer.BadParameter("Respect the scheduled recovery cycle")
        if issues:
            if row["token"]:
                raise typer.BadParameter("Issue cycle already running")
            db.execute("UPDATE repos SET due=0 WHERE target=?", (target,))
        else:
            if host_registry.pending(db, row):
                raise typer.BadParameter("Reconcile the outstanding attempt first")
            try:
                with lock(location("poll:" + row["registration"]).with_suffix(".lock")):
                    db.execute(
                        "UPDATE pr_targets SET due=0 WHERE registration=?",
                        (row["registration"],),
                    )
            except BlockingIOError as exc:
                raise typer.BadParameter("PR cycle already running") from exc
    typer.echo("Due on the next supervisor tick. Check manager status for completion.")


def switches(row):
    try:
        path = Path(row["policy"])
        private(path)
        raw = github.read_private(path)
        if not raw or hashlib.sha256(path.read_bytes()).hexdigest() != row["pin"]:
            return {"status": "changed"}
        grant = issue_delivery.Grant.model_validate(tomllib.loads(raw))
        return dict(
            status="pinned",
            execute=grant.execute,
            publish=grant.publish,
            merge=grant.merge,
            action_file=bool(row["grants"]),
        )
    except (OSError, ValueError, TypeError):
        return {"status": "unavailable"}


def report(target, details, as_json):
    from .manager_control import usage
    from .manager_status import snapshot

    with registry() as db:
        settings = dict(db.execute("SELECT * FROM settings").fetchone())
        settings["calls"] = usage(db)
        if db.execute("SELECT 1 FROM pr_schedule").fetchone():
            settings["pr_schedule"] = pr_schedule(db)
        from .manager_service import running

        settings["running"] = running()
        prs = [
            host_registry.snapshot(db, r)
            for r in db.execute("SELECT * FROM pr_targets ORDER BY target")
            if target is None or r["target"] == target
        ]
        rows = db.execute(
            "SELECT * FROM repos WHERE ? IS NULL OR target=? ORDER BY target",
            (target, target),
        ).fetchall()
        if target is not None and not prs and not rows:
            raise typer.BadParameter("Unknown repository")
        repos = []
        for row in rows:
            item = {
                k: row[k]
                for k in (
                    "key",
                    "target",
                    "paused",
                    "jobs",
                    "daily_calls",
                    "timeout",
                    "slots",
                    "started",
                    "finished",
                    "failures",
                    "result",
                    "due",
                )
            }
            item["active"] = bool(row["token"])
            item["calls"] = usage(db, row["key"])
            if details:
                item["policy"] = switches(row)
                try:
                    private(Path(row["state"]))
                    item["worker"] = snapshot(Path(row["state"]))
                except (sqlite3.Error, OSError, ValueError):
                    item["worker"] = {"status": "unavailable"}
            repos.append(item)
    if as_json:
        typer.echo(
            json.dumps(dict(settings=settings, repositories=repos, pull_requests=prs))
        )
    else:
        typer.echo(
            f"Global: {'paused' if settings['paused'] else 'ready'} | running={settings['running']} | jobs={settings['jobs']} | interval={settings['interval']}s | calls={settings['calls']['total']}/{settings['daily_calls']}"
        )
        for pr in prs:
            typer.echo(
                f"{pr['target']}: PR {pr['mode']} | paused={pr['paused']} | {pr['result']} | queued={pr['queue']}"
            )
            if details:
                typer.echo(json.dumps(pr, sort_keys=True))
        for item in repos:
            typer.echo(
                f"{item['target']}: {'paused' if item['paused'] else 'ready'} | {item['result']} | slots={item['slots']}/{item['jobs']} | calls={item['calls']['total']}/{item['daily_calls']} | failures={item['failures']}"
            )
            if details:
                for key in ("policy", "calls", "worker"):
                    typer.echo(f"  {key}: " + json.dumps(item[key], sort_keys=True))


@app.command("list")
def list_targets(as_json: bool = typer.Option(False, "--json")):
    """List registrations without contacting their workers."""
    report(None, False, as_json)


@app.command()
def inspect(target: str, as_json: bool = typer.Option(False, "--json")):
    """Inspect one registration and its local worker state."""
    report(target, True, as_json)


@app.command()
def status(target: str | None = None, as_json: bool = typer.Option(False, "--json")):
    """Report global or selected worker status without GitHub reads."""
    report(target, True, as_json)


@app.command()
def serve(ctx: typer.Context):
    """Run the foreground supervisor until SIGTERM or SIGINT."""
    from .manager_service import supervise

    try:
        supervise(ctx.meta.get("installation_lock"))
    except BlockingIOError as exc:
        raise typer.BadParameter("Manager already running") from exc
