"""One durable merge owner for authenticated issue and ordinary delivery."""

import hashlib
import json
import os
import random
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

from . import downstream, host_github, host_policy, manager, manager_control
from . import host_registry as store
from .downstream_proof import Hold
from .manager_service import location, lock

_ERRORS = (
    Hold,
    ValueError,
    OSError,
    IndexError,
    KeyError,
    TypeError,
    AttributeError,
    OverflowError,
)
_ACTIONS = {
    "none": "No action. Recheck automatically.",
    "owner": "Respect the hold or existing delivery owner.",
    "reviewer": "Resolve conversations or obtain the required current-head review.",
    "author": "Correct failing checks or update the branch and obtain fresh acceptance.",
    "operator": "Check App access, protected controls, proof and grant. Run report-pr.",
}


def attention_key(item):
    return tuple(
        item.get(k) for k in ("code", "owner", "head", "base", "next", "failed_check")
    )


def _record(db, row, n, proof, code, owner="none", action=None):
    now = time.time()
    key = row["registration"]
    if not n and code == "unavailable":
        # A failed read is not an uncertain submission. Keep the latter visible.
        if (
            row["failures"] < 2
            or db.execute(
                "SELECT 1 FROM pr_backoff WHERE registration=? AND until>?", (key, now)
            ).fetchone()
        ):
            return
        action = "Check GitHub availability and repository access. Run report-pr."
    # Store identifiers, never raw HTTP responses, job output or exception text.
    item = dict(proof, pr=n, code=code, owner=owner, next=action or _ACTIONS[owner])
    human = owner in ("operator", "author", "reviewer")
    if human:
        item["reason"] = {
            "unavailable": "repeated_poll_failure",
            "failed": "required_check_failed",
            "uncertain": "unconfirmed_merge",
            "renew": "authorization_changed",
            "reviewer": "review_required",
            "author": "changes_required",
        }.get(code, code)
    data = json.dumps(item, sort_keys=True)
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT scans FROM pr_targets WHERE registration=?", (key,)
        ).fetchone()
        if current is None:
            return
        old = db.execute(
            "SELECT decision FROM pr_queue WHERE registration=? AND number=?", (key, n)
        ).fetchone()
        prev = json.loads(old[0]) if old and old[0] else {}
        # Linked assessments can precede discovery. Admit them after existing
        # revisits using the locked scan count, never the worker's stale row.
        db.execute(
            """INSERT INTO pr_queue(registration,number,decision,observed,turn) VALUES(?,?,?,?,?)
                      ON CONFLICT(registration,number) DO UPDATE SET decision=excluded.decision,observed=excluded.observed,stale=0""",
            (key, n, data, now, 2 * (current[0] + 1)),
        )
        changed = attention_key(prev) != attention_key(item)
        if prev != item:
            # The supervisor relays decision events, not proof-only refreshes.
            event = "observation" if human and not changed else "decision"
            store.history(db, row, event, item)
    if human and changed:
        try:
            print(
                json.dumps(
                    dict(
                        event="pr_attention",
                        target=row["target"],
                        pr=n,
                        code=code,
                        owner=owner,
                    )
                ),
                file=sys.stderr,
                flush=True,
            )
        except (OSError, ValueError):
            pass


def _hold(db, row, n, proof, error):
    code = error.code
    if code in ("ownership", "hold", "source"):
        owner = "owner"
    elif code == "author" or error.outcome == "failed":
        owner = "author"
    elif error.outcome == "human_review" or code in ("review", "reviewer"):
        owner = "reviewer"
    elif error.outcome in ("waiting", "stale"):
        owner = "none"
    else:
        owner = "operator"
    action = {
        "scope": "Review file scope and size against the protected policy.",
        "native_ci": "Verify required check bindings and active native workflows.",
        "controls": "Verify the pinned workflow and protected files. Run report-pr.",
        "acceptance": "Check the independent acceptance profile and cases.",
        "policy": "Verify the protected branch, verifier pin and delivery identity.",
        "mode": "Check the protected policy and repository mode. Run report-pr.",
        "renew": "Inspect changed controls and authorization. Run report-pr.",
        "uncertain": "Freeze writes. Reconcile the attempt and inspect GitHub.",
    }.get(code)
    if owner == "author" and proof.get("failed_check"):
        action = "Fix the check on a new reviewed head: " + proof["failed_check"]
    elif code in ("reviewer", "author") and error.reason in (
        "Resolve outstanding review conversations",
        "Resolve requested changes before merge",
        "Wait for fresh human approvals on the current head",
        "Update branch and rerun acceptance",
        "Resolve merge conflicts",
    ):
        action = error.reason
    _record(db, row, n, proof, code, owner, action)


_held = ContextVar("issue_lease", default=None)
_binding = ContextVar("managed_pr", default=None)
_issue_guard = ContextVar("issue_guard", default=None)


@contextmanager
def _lease(row):
    if _held.get() == row["registration"]:
        yield
        return
    with lock(location("pr:" + str(row["repository_id"])).with_suffix(".lock")):
        yield


@contextmanager
def delivery(target):
    """Acquire before any issue receipt. Leave the phase untouched if busy."""
    if not enrolled(target):
        yield True
        return
    with manager.registry() as db:
        row = _linked(db, target)
    entered = False
    try:
        with _lease(row):
            entered = True
            token = _held.set(row["registration"])
            try:
                yield True
            finally:
                _binding.set(None)
                _issue_guard.set(None)
                _permission.set(None)
                _held.reset(token)
    except BlockingIOError:
        if entered:
            raise
        yield False


class _ChangedPR(ValueError):
    """The final read failed before any submission."""


def _check_body(pr):
    number, head, branch, digest = _binding.get()
    if (number, head, branch, digest) != (
        pr["number"],
        pr["head"]["sha"],
        pr["head"]["ref"],
        hashlib.sha256(pr["body"].encode()).hexdigest(),
    ):
        raise _ChangedPR("Managed PR changed")


def _proof(row, n):
    return dict(repository_id=row["repository_id"], pr=n)


def _finish(db, row, attempt, code, receipt):
    with db:
        changed = db.execute(
            "UPDATE pr_attempts SET outcome=?,receipt=? WHERE attempt=? AND outcome='pending'",
            (code, json.dumps(receipt), attempt),
        )
        if not changed.rowcount:
            raise ValueError("Attempt already resolved")
        store.history(db, row, code, dict(receipt, attempt_id=attempt))
        db.execute(
            "UPDATE pr_queue SET stale=1 WHERE registration=?", (row["registration"],)
        )
        db.execute(
            "UPDATE pr_targets SET etag=NULL,page=1 WHERE registration=?",
            (row["registration"],),
        )
    _record(db, row, receipt["pr"], receipt, code)


def _confirm(db, row, client, attempt, record, reply=None):
    proof = dict(record)
    try:
        downstream.confirm(client, proof["pr"], proof, proof["tree"], reply)
    except _ERRORS as exc:
        client.retry_after = _backoff(db, row, exc)
        _record(
            db,
            row,
            proof["pr"],
            record,
            "uncertain",
            "operator",
            "Freeze writes. Reconcile the attempt and inspect GitHub.",
        )
        return "uncertain"
    _finish(db, row, attempt, "merged", proof)
    return proof["landed"]


def recover(db, row, *, stats=None):
    api = None
    try:
        with _lease(row):
            pending = store.pending(db, row)
            if not pending:
                return "idle"
            record = json.loads(pending["decision"])
            api = _client(db, row)
            pr = api.get(f"pulls/{pending['number']}")
            if (
                pr["number"] == pending["number"]
                and pr["base"]["repo"]["id"] == row["repository_id"]
                and pr["base"]["ref"] == api.context.ref.removeprefix("refs/heads/")
                and pr["head"]["sha"] == record["head"]
                and pr["state"] == "closed"
            ):
                if pr["merged"] is False and pr["merged_at"] is None:
                    _finish(db, row, pending["attempt"], "closed_unmerged", record)
                    return "closed_unmerged"
                if (
                    pr["merged"] is True
                    and not downstream.expected_merger(api.context, pr["merged_by"])
                    and pr["merged_by"]["login"]
                ):
                    landed = downstream.sha(pr["merge_commit_sha"])
                    if downstream._landed(api, pr["base"]["ref"], landed, None):
                        _finish(
                            db,
                            row,
                            pending["attempt"],
                            "external_merge",
                            dict(record, landed=landed),
                        )
                        return "external_merge"
            return _confirm(db, row, api, pending["attempt"], record)
    except _ERRORS as exc:
        retry = _backoff(db, row, exc)
        if stats is not None:
            stats["retry"] = retry or 0
        return "uncertain"
    finally:
        if stats is not None and api is not None:
            stats["calls"] = api.calls
            if getattr(api, "retry_after", None):
                stats["retry"] = api.retry_after


def _authenticated(db, row, fn, *args, **kwargs):
    try:
        return fn(store.context(row), *args, **kwargs)
    except host_github.InvalidIdentity:
        _invalidate(db, row, "installation")
        raise


def _backoff(db, row, error):
    # The linked worker and PR scheduler share an installation quota. A
    # pause, revoke or restart may reset due, but not the server deadline.
    delay = getattr(error, "retry_after", None)
    if delay:
        until = time.time() + delay
        with db:
            db.execute(
                "INSERT INTO pr_backoff VALUES(?,?) ON CONFLICT(registration) DO UPDATE SET until=max(until,excluded.until)",
                (row["registration"], until),
            )
            db.execute(
                "UPDATE pr_targets SET due=max(due,?) WHERE registration=?",
                (until, row["registration"]),
            )
    return delay


def _check_quota(db, row):
    limit = db.execute(
        "SELECT until FROM pr_backoff WHERE registration=?", (row["registration"],)
    ).fetchone()
    remaining = limit[0] - time.time() if limit else 0
    if remaining > 0:
        raise host_github.Error("Wait for the installation quota", remaining)


def _client(db, row, **kwargs):
    _check_quota(db, row)
    return _authenticated(db, row, host_github.Client, **kwargs)


def _trusted(db, row, api, proof, *, n=None, managed=False, expected=None):
    """Fence trust drift even if a later PR gate rejects the assessment."""
    previous = json.loads(row["authorized"] or row["commissioned"] or "{}")
    expected = expected or previous.get("controls")
    try:
        if n is None:
            return host_policy.authority(api, proof)
        return host_policy.assess(api, n, proof, managed=managed)
    except Hold as exc:
        if "controls" not in proof or exc.code == "protection_drift":
            _invalidate(db, row, exc.code)
        raise
    finally:
        if expected and "controls" in proof and proof["controls"] != expected:
            _invalidate(db, row, "controls")
            raise Hold("blocked", "Recommission after trust changes", "renew")


def _merge(db, row, api, n, record, *, managed=False):
    source = "managed" if managed else "ordinary"
    revision = dict(pr=n, head=record["head"], base=record["base"])
    grant = store.active(db, row, record["controls"], revision=revision)
    store.verify_scope(grant, source, "merge", record["paths"], record["lines"])
    if record["policy_mode"] != "merge" or record["repository_mode"] != "merge":
        raise Hold("blocked", "Require both remote switches", "disabled")
    opts = dict(exact=(n, record["head"])) if store.context(row).gh_login else {}
    writer = _client(db, row, write=True, **opts)
    fresh = _proof(row, n)
    policy, _, branch = _trusted(
        db, row, writer, fresh, n=n, managed=managed, expected=record["controls"]
    )
    if (
        managed
        and fresh != record
        and fresh == dict(record, test_merge=fresh["test_merge"])
    ):
        raise Hold("waiting", "Wait for refreshed test merge evidence")
    if (
        fresh != record
        or downstream.tip(writer, policy.base) != record["base"]
        or downstream.remote_mode(writer) != "merge"
    ):
        raise Hold("stale", "Reassess changed evidence")
    latest = downstream.open_pr(writer, n, policy, record["base"], {}, managed=managed)
    if managed:
        _check_body(latest)
        if (
            latest["head"]["sha"] == fresh["head"]
            and latest["head"]["ref"] == branch
            and (
                latest["mergeable_state"] in ("blocked", "unknown", "unstable")
                or (
                    latest["mergeable_state"] == "clean"
                    and latest["merge_commit_sha"] != fresh["test_merge"]
                )
            )
        ):
            raise Hold("waiting", "Wait for GitHub mergeability")
    if (
        latest["head"]["sha"] != fresh["head"]
        or latest["head"]["ref"] != branch
        or latest["merge_commit_sha"] != fresh["test_merge"]
        or latest["mergeable_state"] != "clean"
    ):
        raise Hold("stale", "Reassess changed PR")
    if managed:
        _recheck_issue()
        manager_control.check_active()
    attempt = uuid.uuid4().hex
    record.update(grant=grant["id"], generation=grant["generation"], attempt_id=attempt)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if store.active(db, row, record["controls"], revision=revision) != grant:
            raise ValueError("Authorization changed")
        if "revision" in grant:
            db.execute(
                "UPDATE pr_targets SET authorized=NULL,generation=generation+1,commissioned=NULL WHERE registration=?",
                (row["registration"],),
            )
            store.history(db, row, "consumed", dict(grant=grant["id"], attempt=attempt))
        db.execute(
            "INSERT INTO pr_attempts VALUES(?,?,?,?,'pending',?,NULL)",
            (attempt, row["registration"], n, json.dumps(record), time.time()),
        )
        store.history(db, row, "reserved", record)
    # This is the sole submission. Even an interruption on the previous line
    # leaves a durable fence. No exception can make it retry the PUT.
    try:
        try:
            reply = writer.merge(n, record["head"])
        except Hold:
            # GitHub.merge checks the remaining budget before transport.
            _finish(db, row, attempt, "not_submitted", record)
            return "not_submitted"
        except _ERRORS as exc:
            if _backoff(db, row, exc):
                _record(
                    db,
                    row,
                    n,
                    record,
                    "uncertain",
                    "operator",
                    "Reconcile after the GitHub rate limit resets.",
                )
                raise
            reply = None
        return _confirm(db, row, writer, attempt, record, reply)
    finally:
        api.calls += writer.calls
        api.retry_after = getattr(writer, "retry_after", None)


def _one(db, row, api, n, report, controls):
    proof = _proof(row, n)
    try:
        pr = api.get(f"pulls/{n}")
        if pr["number"] != n or pr["base"]["repo"]["id"] != row["repository_id"]:
            raise ValueError("Identity mismatch")
        if pr["state"] == "closed":
            with db:
                db.execute(
                    "DELETE FROM pr_queue WHERE registration=? AND number=?",
                    (row["registration"], n),
                )
                store.history(db, row, "closed", proof)
            return
        proof["head"] = downstream.sha(pr["head"]["sha"])
        if pr["draft"] is True:
            return _record(db, row, n, proof, "draft")
        reserved = pr["head"]["ref"].lower().startswith("factory/")
        app_author = pr["user"]["login"] == api.context.app_slug + "[bot]"
        if reserved or app_author:
            # Report remote holds, never infer issue ownership or a write grant.
            if row["managed"] and reserved and app_author:
                _trusted(db, row, api, proof, n=n, managed=True, expected=controls)
                return _record(
                    db,
                    row,
                    n,
                    proof,
                    "issue_worker",
                    "owner",
                    "Check the linked issue evidence.",
                )
            return _record(db, row, n, proof, "ownership", "owner")
        _trusted(db, row, api, proof, n=n, expected=controls)
        revision = json.loads(row["authorized"] or "{}").get("revision")
        if (
            report
            or not row["authorized"]
            or (
                revision
                and revision != dict(pr=n, head=proof["head"], base=proof["base"])
            )
        ):
            return _record(db, row, n, proof, "would_merge")
        try:
            store.verify_scope(
                json.loads(row["authorized"]),
                "ordinary",
                "merge",
                proof["paths"],
                proof["lines"],
            )
        except ValueError:
            return _record(
                db,
                row,
                n,
                proof,
                "private_scope",
                "reviewer",
                "Review manually outside the standing grant.",
            )
        with _lease(row):
            return _merge(db, row, api, n, proof)
    except Hold as error:
        _hold(db, row, n, proof, error)
        if error.outcome == "blocked" and report:
            raise


def _discover(db, row, api):
    page = row["page"]
    rows, tag = api.list_page(
        page, row["etag"] if page == 1 and row["scans"] % 10 else None
    )
    # Even turns admit a page before the preceding scan's odd revisit turn.
    # Only that next page (at most 100 new PRs) can pass a waiting revisit.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if rows is not None:
            for entry in rows:
                n = downstream.number(entry["number"])
                db.execute(
                    "INSERT OR IGNORE INTO pr_queue(registration,number,turn) VALUES(?,?,?)",
                    (row["registration"], n, 2 * row["scans"]),
                )
        more = rows is not None and len(rows) == 100
        db.execute(
            "UPDATE pr_targets SET page=?,etag=?,scans=scans+1 WHERE registration=?",
            (
                page + 1 if more else 1,
                tag if page == 1 and not more else None,
                row["registration"],
            ),
        )
        # Revisit all known PRs even after 304. Only a direct read proves closure.
        entry = db.execute(
            "SELECT number FROM pr_queue WHERE registration=? AND number>0 ORDER BY turn,number LIMIT 1",
            (row["registration"],),
        ).fetchone()
        if entry:
            db.execute(
                "UPDATE pr_queue SET turn=? WHERE registration=? AND number=?",
                (2 * (row["scans"] + 1) + 1, row["registration"], entry[0]),
            )
            return entry[0]


def _invalidate(db, row, reason):
    # A previously trusted configuration must not silently regain authority.
    with db:
        changed = db.execute(
            "UPDATE pr_targets SET authorized=NULL,commissioned=NULL,generation=generation+1 "
            "WHERE registration=? AND generation=? AND (authorized IS NOT NULL OR commissioned IS NOT NULL)",
            (row["registration"], row["generation"]),
        )
        if changed.rowcount:
            store.history(db, row, "recommission", dict(reason=reason))


def cycle(db, row, *, report=False):
    """One discovery page, one decision. A commissioning call cannot reach PUT."""
    api = None
    retry = 0
    recovery = {}
    proof = {}
    result = "complete"
    success = False
    key = row["registration"]
    if (
        row["authorized"]
        and store.context(row).gh_merge
        and time.time() >= json.loads(row["authorized"])["expires"]
    ):
        _invalidate(db, row, "expired_revision")
        report = True
        row = store.get(db, row["target"])
        if row["registration"] != key:
            return
    if report:
        with db:
            db.execute(
                "UPDATE pr_targets SET commissioned=NULL WHERE registration=?", (key,)
            )
    try:
        if store.pending(db, row):
            if recover(db, row, stats=recovery) == "uncertain":
                raise Hold("blocked", "Reconcile the pending attempt", "uncertain")
            result = "reconciled"
        else:
            api = _client(db, row)
            _, policy, setting = _trusted(db, row, api, proof)
            if row["authorized"] and not report:
                grant = json.loads(row["authorized"])
                if (
                    not grant["issued"] <= time.time() < grant["expires"]
                    or setting != "merge"
                    or policy.mode != "merge"
                ):
                    raise Hold("blocked", "Check authorization", "renew")
            n = _discover(db, row, api)
            if n:
                _one(db, row, api, n, report, proof["controls"])
            if report:
                commissioning = dict(
                    controls=proof["controls"],
                    base=proof["base"],
                    merge_enabled=setting == policy.mode == "merge",
                    sources=policy.sources,
                    paths=policy.auto_paths,
                    files=policy.max_files,
                    lines=policy.max_changed_lines,
                    at=time.time(),
                    write_permission="unverified",
                )
                with db:
                    db.execute(
                        "UPDATE pr_targets SET commissioned=? WHERE registration=? AND generation=?",
                        (json.dumps(commissioning), key, row["generation"]),
                    )
        success = True
        with db:
            db.execute("DELETE FROM pr_queue WHERE registration=? AND number=0", (key,))
    except _ERRORS as exc:
        retry = _backoff(db, row, exc) or 0
        result = exc.code if isinstance(exc, Hold) else "unavailable"
        if not retry or row["failures"] >= 2:
            _record(db, row, 0, proof, result, "operator")
    retry = max(retry, recovery.get("retry", 0), getattr(api, "retry_after", None) or 0)
    schedule = manager.pr_schedule(db)
    activity = "idle"
    for (decision,) in db.execute(
        "SELECT decision FROM pr_queue WHERE registration=? AND number>0", (key,)
    ):
        activity = "open_pr"
        if decision and json.loads(decision)["code"] == "pending":
            activity = "pending_ci"
            break
    interval = schedule[activity]
    failures = 0 if success else row["failures"] + 1
    delay = max(retry, interval * (2 ** min(failures, 5))) + random.uniform(
        0, interval * 0.1
    )
    now = time.time()
    with db:
        db.execute(
            "UPDATE pr_targets SET finished=?,result=?,failures=?,due=?,requests=? WHERE registration=?",
            (
                now,
                result,
                failures,
                now + delay,
                api.calls if api else recovery.get("calls", 0),
                key,
            ),
        )


_operation = ContextVar("managed_operation", default=None)
_permission = ContextVar("issue_permission", default=None)


def enrolled(target):
    if not manager.database().is_file():
        return False
    with manager.registry() as db:
        row = store.find(db, target)
        return bool(row and row["managed"])


def _linked(db, target):
    row = store.get(db, target)
    if (
        not row["managed"]
        or os.environ.get("FACTORY_MANAGER_ID") != f"github.com:{row['repository_id']}"
        or os.environ.get("FACTORY_MANAGER_DB") != str(manager.database())
    ):
        raise ValueError("Unlinked issue worker")
    manager_control.check_active()
    return row


@contextmanager
def _linked_requests(db, target):
    row = _linked(db, target)
    try:
        yield row
    except host_github.Error as exc:
        _backoff(db, row, exc)
        raise


def check_push(target):
    try:
        with manager.registry() as db, _linked_requests(db, target) as row:
            if not row["authorized"]:
                return False
            _client(db, row, operation="push")
            return True
    except (host_github.AccessDenied, host_github.InvalidIdentity):
        raise
    except _ERRORS:
        return False


def update_allowed(target, n, head, branch):
    try:
        with manager.registry() as db, _linked_requests(db, target) as row:
            api = _client(db, row)
            base, policy, _ = _trusted(db, row, api, {})
            pr = downstream.open_pr(
                api, n, policy, base, {}, managed=True, refreshing=True
            )
            return pr["head"]["sha"] == head and pr["head"]["ref"] == branch
    except _ERRORS:
        return False


def _recheck_issue():
    # Host assessment can take many network calls after the issue reservation.
    # Recheck the original issue, not just the PR, before dispatch.
    guard = _issue_guard.get()
    if guard is not None:
        try:
            if guard() is not True:
                raise _ChangedPR("Issue authorization changed")
        except ValueError as exc:
            raise _ChangedPR("Issue authorization unavailable") from exc


def permit(target, action, paths, lines, *, base, binding=None, issue_guard=None):
    _permission.set(None)
    _issue_guard.set(issue_guard)
    _binding.set(binding)
    try:
        with manager.registry() as db, _linked_requests(db, target) as row:
            proof = {}
            _, policy, setting = _trusted(db, row, _client(db, row), proof)
            if (
                proof["base"] != base
                or setting != "merge"
                or policy.mode != "merge"
                or "managed" not in policy.sources
            ):
                raise ValueError("Managed writes disabled")
            host_policy.scope(policy, paths, lines)
            grant = store.active(db, row, proof["controls"])
            store.verify_scope(grant, "managed", action, paths, lines)
            _permission.set(
                (
                    target,
                    action,
                    grant["id"],
                    row["epoch"],
                    proof["base"],
                    tuple(sorted(paths)),
                    lines,
                )
            )
            return grant["id"]
    except _ERRORS as exc:
        raise ValueError("Managed authorization unavailable") from exc


@contextmanager
def operation(action):
    token = _operation.set(action)
    try:
        yield
    finally:
        _operation.reset(token)


def _dispatch(db, row, action, api):
    expected = _permission.get()
    _permission.set(None)
    if not expected:
        raise ValueError("Missing issue evidence")
    proof = {}
    base, policy, mode = _trusted(db, row, api, proof)
    grant = store.active(db, row, proof["controls"])
    if (
        expected[:5] != (row["target"], action, grant["id"], row["epoch"], base)
        or mode != "merge"
        or policy.mode != "merge"
    ):
        raise ValueError("Changed standing authority")
    if action == "update":
        pr = downstream.open_pr(
            api, _binding.get()[0], policy, base, {}, managed=True, refreshing=True
        )
        _check_body(pr)
        grant = store.active(db, row, proof["controls"])
    _recheck_issue()
    manager_control.check_active()
    grant = store.active(db, row, proof["controls"])
    if grant["id"] != expected[2]:
        raise ValueError("Changed standing authority")
    store.verify_scope(grant, "managed", action, *expected[5:])
    with db:
        store.history(
            db,
            row,
            "managed_request",
            dict(action=action, grant=grant["id"], base=base),
        )


def linked_api(endpoint, payload, host, method):
    with manager.registry() as db:
        row = db.execute(
            "SELECT * FROM pr_targets WHERE managed=1 AND 'github.com:'||repository_id=?",
            (os.environ["FACTORY_MANAGER_ID"],),
        ).fetchone()
        if not row:
            return None
        if host != "github.com":
            raise ValueError("Wrong host")
        with _linked_requests(db, row["target"]) as row:
            write = payload is not None and endpoint != "graphql"
            action = _operation.get() if write else "issue-read"
            if write and action not in ("prepare", "push", "create"):
                raise ValueError("Not an authorized issue action")
            api = _client(db, row, operation=action)
            if not write:
                return (api.request(endpoint, payload, method=method),)
            with _lease(row):
                _dispatch(db, row, action, api)
                return (api.request(endpoint, payload, method=method),)


def remote_git(root, p, action, option, refspec):
    with manager.registry() as db, _linked_requests(db, p.target) as row:
        # Git mints its own installation token instead of using _client.
        _check_quota(db, row)
        if action == "fetch":
            return _authenticated(
                db, row, host_github.remote_git, root, p, action, option, refspec
            )
        with _lease(row):
            if _operation.get() != "update":
                raise ValueError("Missing update permission")
            return _authenticated(
                db,
                row,
                host_github.remote_git,
                root,
                p,
                action,
                option,
                refspec,
                before_push=lambda: _dispatch(db, row, "update", _client(db, row)),
            )


def confirmed(target, n, head, base, branch, tree, landed):
    with manager.registry() as db:
        row = _linked(db, target)
        for (receipt,) in db.execute(
            "SELECT receipt FROM pr_attempts WHERE registration=? AND number=? AND outcome='merged'",
            (row["registration"], n),
        ):
            proof = json.loads(receipt)
            if proof.get("source") == "managed" and (
                head,
                base,
                branch,
                tree,
                landed,
            ) == tuple(proof[k] for k in ("head", "base", "branch", "tree", "landed")):
                return True
        return False


def managed_ready(target, n, head, base, branch, tree):
    with manager.registry() as db, _linked_requests(db, target) as row:
        proof = _proof(row, n)
        try:
            _trusted(
                db,
                row,
                _client(db, row),
                proof,
                n=n,
                managed=True,
            )
        except Hold as error:
            _hold(db, row, n, proof, error)
            return False
        return (head, base, branch, tree) == tuple(
            proof[k] for k in ("head", "base", "branch", "tree")
        )


def managed_merge(target, n, head, base, branch, tree):
    try:
        with manager.registry() as db, _linked_requests(db, target) as row:
            with _lease(row):
                proof = _proof(row, n)
                api = _client(db, row)
                permission = _permission.get()
                _permission.set(None)
                try:
                    _trusted(db, row, api, proof, n=n, managed=True)
                    if (head, base, branch, tree) != (
                        proof["head"],
                        proof["base"],
                        proof["branch"],
                        proof["tree"],
                    ):
                        raise ValueError("Managed proof mismatch")
                    grant = store.active(db, row, proof["controls"])
                    if permission != (
                        target,
                        "merge",
                        grant["id"],
                        row["epoch"],
                        base,
                        tuple(proof["paths"]),
                        proof["lines"],
                    ):
                        raise ValueError("Missing matching issue reservation")
                    result = _merge(db, row, api, n, proof, managed=True)
                    if result in ("not_submitted", "uncertain"):
                        return result
                    return downstream.sha(result)
                except Hold as error:
                    # _merge sets attempt_id before reserving or submitting a PUT.
                    if error.outcome != "waiting" or "attempt_id" in proof:
                        raise
                    _hold(db, row, n, proof, error)
                    return "waiting"
                except _ChangedPR:
                    _record(
                        db,
                        row,
                        n,
                        proof,
                        "changed_pr",
                        "operator",
                        "Inspect changed managed PR. Merge not submitted.",
                    )
                    return "not_submitted"
    except (*_ERRORS, sqlite3.Error) as exc:
        raise ValueError(
            "Check managed decision and reconcile before continuing"
        ) from exc
