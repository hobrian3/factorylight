"""Private PR registrations, commissioning, revocation and decision history."""

import hashlib
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

import typer

from .downstream_policy import Policy

SCHEMA = """
CREATE TABLE IF NOT EXISTS pr_targets(
 target TEXT PRIMARY KEY COLLATE NOCASE, repository_id INTEGER UNIQUE, identity TEXT,
 registration TEXT UNIQUE, managed INTEGER, paused INTEGER DEFAULT 1,
 generation INTEGER DEFAULT 0, epoch INTEGER DEFAULT 0, commissioned TEXT, authorized TEXT,
 due REAL DEFAULT 0, turn REAL DEFAULT 0, failures INTEGER DEFAULT 0,
 page INTEGER DEFAULT 1, etag TEXT, scans INTEGER DEFAULT 0,
 result TEXT DEFAULT 'registered', finished REAL, requests INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pr_queue(
 registration TEXT, number INTEGER, turn INTEGER DEFAULT 0,
 observed REAL, decision TEXT, stale INTEGER DEFAULT 0, PRIMARY KEY(registration,number));
CREATE INDEX IF NOT EXISTS pr_rotation ON pr_queue(registration,turn,number);
CREATE TABLE IF NOT EXISTS pr_history(
 id INTEGER PRIMARY KEY, registration TEXT, at REAL, event TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS pr_backoff(registration TEXT PRIMARY KEY, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pr_attempts(
 attempt TEXT PRIMARY KEY, registration TEXT, number INTEGER, decision TEXT,
 outcome TEXT, created REAL, receipt TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON pr_attempts(registration)
 WHERE outcome='pending';
"""


@dataclass(frozen=True)
class Context:
    repo: str
    repository_id: int
    ref: str
    pin: str
    app_slug: str
    installation_id: int
    app_id: int
    controller: str
    key: str
    key_sha256: str
    gh_login: str = ""
    gh_user_id: int = 0
    gh_merge: bool = False


def find(db, target):
    return db.execute("SELECT * FROM pr_targets WHERE target=?", (target,)).fetchone()


def cli_target(db, target):
    try:
        return get(db, target)
    except ValueError as exc:
        raise typer.BadParameter("Check exact registration name") from exc


def get(db, target):
    row = find(db, target)
    if not row or row["target"] != target:
        raise ValueError("Check exact registration name")
    return row


def pending(db, row):
    return db.execute(
        "SELECT * FROM pr_attempts WHERE registration=? AND outcome='pending'",
        (row["registration"],),
    ).fetchone()


def history(db, row, event, details):
    db.execute(
        "INSERT INTO pr_history(registration,at,event,details) VALUES(?,?,?,?)",
        (row["registration"], time.time(), event, json.dumps(details, sort_keys=True)),
    )


def context(row):
    return Context(**json.loads(row["identity"]))


def verify_scope(grant, source, action, paths, lines):
    if not (
        source in grant["sources"]
        and action in grant["actions"]
        and paths
        and len(paths) <= grant["files"]
        and set(paths) <= set(grant["paths"])
        and type(lines) is int
        and 0 < lines <= grant["lines"]
    ):
        raise ValueError("Outside private scope")


def active(db, original, controls, *, revision=None):
    row = get(db, original["target"])
    ctx = context(row)
    if (
        row["registration"] != original["registration"]
        or row["generation"] != original["generation"]
        or row["epoch"] != original["epoch"]
        or row["paused"]
        or not row["authorized"]
        or db.execute("SELECT paused FROM settings").fetchone()[0]
        or pending(db, row)
    ):
        raise ValueError("Inactive registration")
    grant = json.loads(row["authorized"])
    if ctx.gh_login and not (
        ctx.gh_merge and revision and grant.get("revision") == revision
    ):
        raise ValueError("Missing exact documentation approval")
    if not (
        grant["issued"] <= time.time() < grant["expires"]
        and grant["controls"] == controls
        and grant["registration"] == row["registration"]
        and grant["generation"] == row["generation"]
    ):
        raise ValueError("Renew authorization")
    return grant


def remove(db, row):
    if not row["paused"] or pending(db, row):
        raise typer.BadParameter("Pause and reconcile outstanding merges first")
    history(db, row, "removed", {})
    db.execute("DELETE FROM pr_targets WHERE registration=?", (row["registration"],))


def snapshot(db, row):
    grant = json.loads(row["authorized"] or "null")
    attempt = pending(db, row)
    return dict(
        target=row["target"],
        repository_id=row["repository_id"],
        paused=bool(row["paused"]),
        managed=bool(row["managed"]),
        result=row["result"],
        due=row["due"],
        finished=row["finished"],
        failures=row["failures"],
        requests=row["requests"],
        mode="authorized" if grant and grant["expires"] > time.time() else "report",
        grant=grant,
        commissioning=json.loads(row["commissioned"] or "null"),
        pending=attempt["attempt"] if attempt else None,
        queue=db.execute(
            "SELECT count(*) FROM pr_queue WHERE registration=? AND number>0",
            (row["registration"],),
        ).fetchone()[0],
    )


def register(app):
    from . import manager

    @app.command("register-pr")
    def register_pr(
        target: str,
        repository_id: int = typer.Option(..., min=1),
        base: str = typer.Option(...),
        app_id: int | None = typer.Option(None, min=1),
        installation_id: int | None = typer.Option(None, min=1),
        app_slug: str | None = typer.Option(None),
        controller: str = typer.Option(...),
        pin: str = typer.Option(...),
        key: Path | None = typer.Option(None),
        managed: bool = False,
        gh_login: str | None = typer.Option(
            None, help="Explicit GitHub CLI login for documentation."
        ),
        gh_user_id: int | None = typer.Option(None, min=1),
        gh_merge: bool = typer.Option(
            False,
            "--gh-merge",
            help="Permit one-use documentation approvals, never standing grants.",
        ),
    ):
        """Pin a GitHub.com App or gh account. Start paused in report mode."""
        with manager.command() as db:
            if (
                not re.fullmatch(r"[\w-]+/[\w.-]+", target, re.ASCII)
                or target.split("/")[1] in (".", "..")
                or not re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", controller)
            ):
                raise ValueError("Invalid registration")
            if gh_login is not None or gh_user_id is not None or gh_merge:
                if (
                    not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", gh_login or "")
                    or not gh_user_id
                    or managed
                    or any(
                        v is not None for v in (app_id, installation_id, app_slug, key)
                    )
                ):
                    raise typer.BadParameter(
                        "Use both gh identity flags without App credentials or --managed"
                    )
            else:
                if managed and target != target.lower():
                    raise typer.BadParameter(
                        "Mixed-case repository names are unsupported with --managed. "
                        "Do not lowercase the GitHub name to bypass this check."
                    )
                if (
                    not key
                    or not app_id
                    or not installation_id
                    or not re.fullmatch("[a-z0-9][a-z0-9-]{0,62}", app_slug or "")
                ):
                    raise typer.BadParameter(
                        "Supply complete App credentials or an explicit gh report identity"
                    )
                manager.private(key)
                if (
                    not key.is_file()
                    or key.stat().st_size > 65536
                    or key.is_relative_to(manager.database().parent)
                ):
                    raise ValueError("Use an external App key")
            ctx = Context(
                target,
                repository_id,
                "refs/heads/" + Policy.branch(base),
                Policy.pin(pin),
                app_slug or "",
                installation_id or 0,
                app_id or 0,
                controller,
                str(key) if key else "",
                hashlib.sha256(key.read_bytes()).hexdigest() if key else "",
                gh_login or "",
                gh_user_id or 0,
                gh_merge,
            )
            for existing in db.execute("SELECT * FROM pr_targets"):
                if key and (
                    context(existing).key_sha256 == ctx.key_sha256
                    or context(existing).app_id == app_id
                ):
                    raise ValueError("Use a dedicated App per target")
            issue = None
            for candidate in db.execute("SELECT * FROM repos"):
                if key and any(
                    manager.overlaps(key, Path(path))
                    for path in json.loads(candidate["paths"])
                ):
                    raise ValueError("Keep App keys separate")
                if (
                    candidate["key"] == f"github.com:{repository_id}"
                    or candidate["target"].lower() == target.lower()
                ):
                    issue = candidate
            if managed != bool(issue) or (
                issue
                and (
                    not issue["paused"]
                    or issue["token"]
                    or issue["target"] != target
                    or issue["key"] != f"github.com:{repository_id}"
                )
            ):
                raise typer.BadParameter(
                    "Link only an exact paused idle issue registration with --managed"
                )
            db.execute(
                "INSERT INTO pr_targets(target,repository_id,identity,registration,managed) VALUES(?,?,?,?,?)",
                (
                    target,
                    repository_id,
                    json.dumps(asdict(ctx)),
                    uuid.uuid4().hex,
                    managed,
                ),
            )
            history(
                db,
                get(db, target),
                "registered",
                dict(target=target, identity=repository_id, controller=controller),
            )
        typer.echo(f"{target}: paused, report only")

    @app.command("authorize")
    def authorize(
        target: str,
        controls: str = typer.Option(...),
        source: list[str] = typer.Option(...),
        action: list[str] = typer.Option(...),
        path: list[str] = typer.Option(...),
        files: int = typer.Option(..., min=1, max=300),
        lines: int = typer.Option(..., min=1, max=10000),
        hours: int = typer.Option(..., min=1, max=720),
    ):
        """Replace the complete standing grant after an explicit read-only preflight."""
        with manager.command() as db:
            row = get(db, target)
            if context(row).gh_login:
                raise typer.BadParameter(
                    "GitHub CLI registrations cannot use standing grants"
                )
            proof = json.loads(row["commissioned"] or "{}")
            now = time.time()
            if (
                pending(db, row)
                or not re.fullmatch("[a-f0-9]{64}", controls)
                or controls != proof.get("controls")
                or not 0 <= now - proof["at"] <= 3600
                or not set(source) <= set(proof["sources"])
                or ("managed" in source and not row["managed"])
                or not set(action) <= {"merge", "prepare", "push", "create", "update"}
                or ("managed" not in source and set(action) != {"merge"})
                or not set(path) <= set(proof["paths"])
                or files > proof["files"]
                or lines > proof["lines"]
            ):
                raise typer.BadParameter(
                    "Run a fresh report and check the scope, owner and attempts"
                )
            grant = dict(
                registration=row["registration"],
                generation=row["generation"] + 1,
                id=uuid.uuid4().hex,
                issued=now,
                expires=now + hours * 3600,
                controls=controls,
                sources=source,
                actions=action,
                paths=path,
                files=files,
                lines=lines,
            )
            db.execute(
                "UPDATE pr_targets SET authorized=?,generation=generation+1,commissioned=NULL,due=0 WHERE target=?",
                (json.dumps(grant), target),
            )
            history(db, row, "authorized", grant)
            typer.echo(grant["id"])

    @app.command("approve-pr")
    def approve_pr(
        target: str,
        pr: int = typer.Option(..., min=1),
        head: str = typer.Option(...),
        base: str = typer.Option(...),
        controls: str = typer.Option(...),
    ):
        """Approve one reviewed gh documentation revision for fifteen minutes."""
        with manager.command() as db:
            row = get(db, target)
            report = json.loads(row["commissioned"] or "{}")
            now = time.time()
            entry = db.execute(
                "SELECT decision FROM pr_queue WHERE registration=? AND number=? AND stale=0 AND observed BETWEEN ? AND ?",
                (row["registration"], pr, now - 900, now),
            ).fetchone()
            seen = json.loads(entry[0]) if entry and entry[0] else {}
            if (
                not context(row).gh_merge
                or seen.get("source") != "ordinary"
                or seen.get("head") != head
                or seen.get("base") != base
                or seen.get("controls") != controls
                or not context(row).gh_login
                or row["managed"]
                or pending(db, row)
                or row["authorized"]
                or not re.fullmatch("[a-f0-9]{64}", controls)
                or report.get("controls") != controls
                or report.get("base") != base
                or report.get("merge_enabled") is not True
                or not 0 <= now - report["at"] <= 900
                or head == base
                or not all(re.fullmatch("[a-f0-9]{40}", v) for v in (head, base))
            ):
                raise typer.BadParameter(
                    "Check gh opt-in, fresh merge-mode report and exact revisions. Revoke any prior grant."
                )
            grant = dict(
                registration=row["registration"],
                generation=row["generation"] + 1,
                id=uuid.uuid4().hex,
                issued=now,
                expires=now + 900,
                controls=controls,
                sources=["ordinary"],
                actions=["merge"],
                revision=dict(pr=pr, head=head, base=base),
                **{k: report[k] for k in ("paths", "files", "lines")},
            )
            db.execute(
                "UPDATE pr_targets SET authorized=?,generation=generation+1,commissioned=NULL,due=0 WHERE target=?",
                (json.dumps(grant), target),
            )
            history(db, row, "approved_revision", grant)
            typer.echo(grant["id"])

    @app.command("revoke")
    def revoke(target: str):
        """Return to report mode. Never clear an outstanding merge."""
        with manager.command() as db:
            row = get(db, target)
            db.execute(
                "UPDATE pr_targets SET authorized=NULL,commissioned=NULL,generation=generation+1,due=0 WHERE target=?",
                (target,),
            )
            history(db, row, "revoked", dict(generation=row["generation"] + 1))

    @app.command("report-pr")
    def report_pr(target: str):
        """Run one read-only commissioning cycle, including while paused."""
        from .host_pr import _lease, cycle
        from .manager_service import location, lock

        with manager.registry() as db:
            row = cli_target(db, target)
            try:
                with (
                    lock(location("poll:" + row["registration"]).with_suffix(".lock")),
                    _lease(row),
                ):
                    row = cli_target(db, target)
                    if pending(db, row):
                        raise typer.BadParameter(
                            "Reconcile the previous merge before commissioning"
                        )
                    cycle(db, row, report=True)
                    status = snapshot(db, cli_target(db, target))
            except BlockingIOError as exc:
                raise typer.BadParameter(
                    "Wait for the active poll or delivery"
                ) from exc
            typer.echo(json.dumps(status))
            if not status["commissioning"]:
                raise typer.Exit(1)

    @app.command("reconcile")
    def reconcile(target: str):
        """Read back a pending attempt. Never send a merge request."""
        from .host_pr import recover

        with manager.registry() as db:
            row = cli_target(db, target)
            attempt = pending(db, row)
            result = recover(db, row)
            with db:
                history(
                    db,
                    row,
                    "reconcile",
                    dict(
                        attempt=attempt["attempt"] if attempt else None, result=result
                    ),
                )
            typer.echo(result)
            if result == "uncertain":
                raise typer.Exit(1)

    @app.command("review")
    def review(
        owner: str = "reviewer",
        target: str | None = None,
        as_json: bool = typer.Option(False, "--json"),
    ):
        """Show current reviewer, author, operator, or all PR decisions."""
        if owner not in ("reviewer", "author", "operator", "all"):
            raise typer.BadParameter("Select reviewer, author, operator or all")
        items = []
        with manager.registry() as db:
            if target is not None:
                cli_target(db, target)
            for row in db.execute(
                "SELECT q.*,t.target,t.failures FROM pr_queue q JOIN pr_targets t USING(registration) WHERE decision IS NOT NULL ORDER BY target,number"
            ):
                item = json.loads(row["decision"])
                if (target and target != row["target"]) or (
                    owner != "all" and owner != item["owner"]
                ):
                    continue
                age = max(0, int(time.time() - row["observed"]))
                item.update(
                    target=row["target"],
                    age=age,
                    stale=bool(row["stale"] or row["failures"] or age > 300),
                    url="https://github.com/"
                    + row["target"]
                    + (f"/pull/{row['number']}" if row["number"] else ""),
                )
                items.append(item)
        if as_json:
            typer.echo(json.dumps(items))
        else:
            for item in items:
                typer.echo(
                    f"{item['url']} {item.get('head', '-')} {item['age']}s {'stale ' if item['stale'] else ''}{item['code']}: {item['next']}"
                )
