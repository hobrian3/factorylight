"""Read a bounded, allowlisted view of one repository's private ledger."""

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from .manager_alerts import intervention
from .metrics import measurements

_LIMIT = 10
_ACTIVE = {"running", "verifying"}
_FAILURES = {"blocked", "failed"}
_STATUSES = _ACTIVE | _FAILURES | {"passed", "queued"}
_PHASES = {
    "planning",
    "queued",
    "verified",
    "published",
    "pending",
    "held",
    "merge_uncertain",
    "merged",
    "failed",
    "needs_clarification",
}


def _jobs(db):
    counts = Counter()
    active, queued, failures, recent, calls = [], [], [], [], []
    for key, status, raw in db.execute(
        "SELECT id,status,report FROM tasks ORDER BY rowid DESC"
    ):
        status = status if status in _STATUSES else "unknown"
        counts[status] += 1
        report = json.loads(raw)
        if not isinstance(report, dict):
            raise ValueError
        for call in report.get("agent_calls") or []:
            if isinstance(call, dict) and isinstance(call.get("usage"), dict):
                calls.append(call)
        job = {
            "run_id": key
            if isinstance(key, str) and re.fullmatch("[a-f0-9]{32}", key)
            else None,
            "status": status,
            "attempts": len(report.get("attempts") or []),
        }
        if status in _ACTIVE:
            active.append(job)
        elif status == "queued":
            queued.append(job)
        elif status in _FAILURES or status == "passed":
            finished = report.get("finished")
            if isinstance(finished, str) and re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{6})?\+00:00",
                finished,
            ):
                job["finished"] = finished
            recent.append(job)
            if status in _FAILURES:
                if report.get("failure_class") in (
                    "operator_required",
                    "terminal",
                    "recoverable",
                ):
                    job["failure_class"] = report["failure_class"]
                failures.append(job)
    for rows in (recent, failures):
        rows.sort(key=lambda row: row.get("finished", ""), reverse=True)
    return {
        "status_counts": dict(counts),
        "active_jobs": active[:_LIMIT],
        "queued_jobs": queued[:_LIMIT],
        "failures": failures[:_LIMIT],
        "recent_outcomes": recent[:_LIMIT],
        **measurements(calls),
    }


def _revalidation(state, run, base, grant):
    # Later polls replace the delivery reason with a generic reservation hold.
    from .evidence_rules import strict_json
    from .evidence_source import read

    try:
        record = strict_json(read(state / run / "issue-revalidation.json"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return {"next_action": "inspect_revalidation"}
    details = {"next_action": "inspect_revalidation"}
    if (
        record.get("version") == 1
        and record.get("run") == run
        and record.get("original_base") == base
        and record.get("grant_hash") == grant
        and record.get("publication_authorized") is False
        and record.get("review_inherited") is False
        and record.get("status") in ("reserved", "passed", "failed", "blocked")
    ):
        details["revalidation"] = record["status"]
    return details


def _issues(db, tables, state=None):
    counts = Counter()
    issues = []

    def add(number, phase, **details):
        phase = phase if phase in _PHASES or phase == "eligible" else "unknown"
        counts[phase] += 1
        if (
            phase != "merged"
            and type(number) is int
            and number > 0
            and len(issues) < _LIMIT
        ):
            issues.append({"number": number, "phase": phase, **details})

    if "issue_deliveries" in tables:
        for number, phase, pr, head, run, reason, base, grant in db.execute(
            "SELECT number,phase,pr,head,run,reason,base,grant_hash "
            "FROM issue_deliveries ORDER BY rowid DESC"
        ):
            details = {}
            if (
                type(pr) is int
                and pr > 0
                and type(number) is int
                and number > 0
                and len(issues) < _LIMIT
            ):
                details["pr"] = pr
                if isinstance(run, str) and re.fullmatch("[a-f0-9]{32}", run):
                    details["run_id"] = run
                if phase == "pending" and reason == "Manual merge required":
                    details["next_action"] = "manual_merge"
                if phase == "pending" and reason == (
                    "Operator approval required for merge. Inspect manager-request.json"
                ):
                    details["next_action"] = "inspect_merge_request"
                if "issue_monitor" in tables:
                    row = db.execute(
                        "SELECT ci,review,observed FROM issue_monitor WHERE run=? AND pr=? AND head=?",
                        (run, pr, head),
                    ).fetchone()
                    if row:
                        ci, review, observed = row
                        if ci in (
                            "passed",
                            "blocked",
                            "pending",
                            "closed",
                            "stale",
                            "unavailable",
                        ):
                            details["ci"] = ci
                        if review in (
                            "none",
                            "approved",
                            "changes_requested",
                            "required",
                            "unresolved",
                            "closed",
                            "stale",
                            "unavailable",
                        ):
                            details["review"] = review
                        if type(observed) is int:
                            details["observed"] = observed
                if phase in ("pending", "held") and details.get("ci") == "stale":
                    details["next_action"] = "manual_revalidation"
                if phase == "held":
                    if reason in (
                        "Base advanced. Human revalidation required",
                        "Baseline-bound evidence requires human revalidation",
                    ):
                        details["next_action"] = "manual_revalidation"
                    elif reason in (
                        "Automatic revalidation reserved. Human review required",
                        "Revalidation reserved. Fresh human review required. PR unchanged",
                        "Revalidation interrupted or blocked. Inspect private evidence",
                        "Refreshed-base checks passed. Fresh human review required. PR unchanged",
                        "Refreshed-base checks failed. Fresh human review required. PR unchanged",
                    ):
                        details["next_action"] = "inspect_revalidation"
                    if state is not None and "run_id" in details:
                        details.update(_revalidation(state, run, base, grant))
            attention = intervention(phase, reason, pr)
            if attention and "next_action" not in details:
                # A pending review needs a reviewer, not a manager command.
                field = "reviewer_action" if phase == "pending" else "next_action"
                details["owner"], details["reason"], details[field] = attention
            add(number, phase, **details)
    if "intake_requests" in tables:
        query = "SELECT number FROM intake_requests i WHERE eligible=1"
        if "issue_deliveries" in tables:
            query += """ AND NOT EXISTS (SELECT 1 FROM issue_deliveries d
                WHERE d.host=i.host AND d.repository=i.repository_id AND d.issue=i.issue_id)"""
        for (number,) in db.execute(query + " ORDER BY number"):
            add(number, "eligible")
    return {"issue_counts": dict(counts), "issues": issues}


def _maintenance(db, tables):
    result = {}
    for table, key, condition in (
        ("cleanup_findings", "open_findings", "status='observed'"),
        (
            "cleanup_requests",
            "active_requests",
            "status NOT IN ('revoked','resolved','dismissed')",
        ),
        ("maintenance_merges", "pending_merges", "covered=0"),
        ("maintenance_reports", "reports", "1"),
    ):
        if table in tables:
            result[key] = db.execute(
                f"SELECT count(*) FROM {table} WHERE {condition}"
            ).fetchone()[0]
    if "maintenance_schedule" in tables:
        last = db.execute("SELECT max(last_scan) FROM maintenance_schedule").fetchone()[
            0
        ]
        result["last_scan"] = last if type(last) is int and last >= 0 else None
    return result


def snapshot(state: Path) -> dict:
    """Read one transaction without creating state, migrating tables or publishing reports."""
    path = state / "tasks.sqlite3"
    try:
        if path.is_symlink():
            return {"status": "unavailable"}
        if not path.exists():
            return {"status": "missing"}
        if not path.is_file():
            return {"status": "unavailable"}
        # SQLite can create shared-memory sidecars even in mode=ro for WAL files.
        # Factory uses rollback journals. Do not ignore locks with immutable=1.
        with path.open("rb") as stream:
            if stream.read(20)[18:20] != b"\x01\x01":
                return {"status": "unavailable"}
        uri = path.absolute().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            tables = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table'"
                )
            }
            if "tasks" not in tables:
                return {"status": "unavailable"}
            return {
                "status": "ok",
                **_jobs(db),
                **_issues(db, tables, state),
                "maintenance": _maintenance(db, tables),
            }
    except (OSError, sqlite3.Error, ValueError, TypeError, RecursionError):
        return {"status": "unavailable"}
