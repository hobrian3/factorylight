"""One guarded update of an existing Factory PR. Never retry a remote write."""

import json
import re
import subprocess
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from . import github, maintenance, observations, replay, workspace
from . import issue_delivery as delivery
from .agents.reviewer import ReviewInput
from .agents.roles import REVIEWERS
from .issue_delivery import Pending, require
from .issue_revalidation import portable, reconstruct
from .review_result import ReviewResult


def protection(p):
    policy = delivery.protection_policy(p)
    required = policy["required_status_checks"]
    bindings = required["checks"]
    names = {item["context"] for item in bindings}
    reviews = policy["required_pull_request_reviews"]
    require(
        len(names) == len(bindings)
        and names == set(required["contexts"])
        and set(p.checks) <= names
        and all(type(b["app_id"]) is int and b["app_id"] > 0 for b in bindings)
        and reviews
        and reviews["dismiss_stale_reviews"] is True
        and type(reviews["required_approving_review_count"]) is int
        and reviews["required_approving_review_count"] > 0
        and isinstance(reviews.get("bypass_pull_request_allowances", {}), dict)
        and not any(reviews.get("bypass_pull_request_allowances", {}).values())
        and policy["required_conversation_resolution"]["enabled"] is True
        and policy["allow_force_pushes"]["enabled"] is False,
        "Refresh requires strict app checks and enforced fresh reviews",
    )
    return policy


def approvals(p, d, pr, policy):
    rows = github.api(
        f"repos/{p.target}/pulls/{d['pr']}/reviews?per_page=100", host=p.host
    )
    require(isinstance(rows, list) and len(rows) < 100, "Incomplete refresh reviews")
    from .manager_control import managed

    if managed():
        require(
            all(
                type(i) is int and i > 0
                for i in [pr["user"]["id"], *(r["user"]["id"] for r in rows)]
            )
            and all(
                r["state"]
                in ("APPROVED", "COMMENTED", "DISMISSED", "CHANGES_REQUESTED")
                for r in rows
            ),
            "Incomplete human review identities or decisions",
        )
    approved = approved_users(rows, d, pr)
    reviews = policy["required_pull_request_reviews"] or {}
    if len(approved) < max(1, reviews.get("required_approving_review_count", 0)):
        raise Pending("Waiting for fresh human approval on current head")


def approved_users(rows, d, pr):
    approved = set()
    for row in rows:  # GitHub lists reviews in chronological order.
        user = row["user"]
        if row["state"] in ("DISMISSED", "CHANGES_REQUESTED", "APPROVED"):
            approved.discard(user["id"])
            if (
                row["state"] == "APPROVED"
                and row["commit_id"] == d["head"]
                and user["type"] == "User"
                and user["id"] != pr["user"]["id"]
                and row["author_association"] in ("OWNER", "MEMBER", "COLLABORATOR")
            ):
                approved.add(user["id"])
    return approved


def refresh_commit(source, tree, previous, base, date=None):
    expected = (
        workspace.git(
            source,
            "-c",
            "user.name=Software Factory",
            "-c",
            "user.email=software-factory@users.noreply.github.com",
            "commit-tree",
            tree,
            "-p",
            previous,
            "-p",
            base,
            "-m",
            "Refresh verified Factory change",
            commit_date=date,
        )
        .decode()
        .strip()
    )
    # The lease pins the old ref. This separate invariant forbids any rewrite.
    require(
        workspace.git(source, "show", "-s", "--format=%T %P", expected).decode().split()
        == [tree, previous, base],
        "Refresh is not the verified fast-forward",
    )
    return expected


@contextmanager
def evaluate(out, p, claim, run, base, plan, guard, saved=None):
    from . import host_github, managed_grants

    selection = [p.checkout, p.maintenance_sha256] if p.maintenance_sha256 else None
    manifest, report = portable(run, maintenance_selection=selection)
    task = delivery.Task.load(run.path / "task.toml")
    require(set(task.allowed_paths) <= set(p.allowed_paths), "Refresh scope changed")
    with TemporaryDirectory() as temp:
        snapshot, source, before, patch = reconstruct(
            Path(temp), out, p, claim, base, run, manifest, task
        )
        require(
            workspace.git(
                source,
                "diff",
                "--cached",
                "--binary",
                "--no-ext-diff",
                "--no-textconv",
                "HEAD",
            )
            == patch,
            "Patch changed on refreshed base",
        )
        tree = workspace.git(source, "write-tree").decode().strip()
        ref = "refs/heads/" + plan["branch"]
        linked = managed_grants.enrolled(p.target)
        with host_github.refresh_ref(p.target, ref) if linked else nullcontext():
            delivery.remote_git(source, p, "fetch", "--no-tags", ref, standing=linked)
        previous = claim["head"]
        require(
            workspace.revision(source, "FETCH_HEAD") == previous
            and workspace.git(source, "rev-parse", previous + "^{tree}")
            .decode()
            .strip()
            == plan["tree"],
            "Original Factory ref or tree changed",
        )
        if selection:
            try:
                config = maintenance.approved(source, base, p.maintenance_sha256)
            except ValueError as exc:
                raise delivery.Hold(
                    "Renew refresh maintenance mapping approval"
                ) from exc
        if saved is not None:
            require(
                tree == saved["tree"]
                and snapshot["candidate_sha256"] == saved["candidate"]
                and refresh_commit(source, tree, previous, base, saved["commit_date"])
                == saved["expected"],
                "Verified refresh changed before dispatch",
            )
            yield source, ref, saved
            return
        guard()
        result = replay.verify_snapshot(run, snapshot, run, manifest, replay=True)
        require(
            result["status"] == "passed" and result["exit_code"] == 0,
            "Refreshed acceptance failed",
        )
        summary = dict(status="passed", exit_code=0)
        if selection:
            try:
                evidence = maintenance.candidate(source, base, selection, result)
            except RuntimeError as exc:
                raise delivery.Hold("Refresh maintenance unavailable") from exc
            require(
                result["status"] == "passed"
                and evidence["status"] == "reported"
                and evidence["base"] == base
                and evidence["head"] == tree
                and [evidence["repository"], evidence["policy"]] == selection
                and evidence["required"] == config.enforce
                and evidence["documentation"] in ("updated", "unaffected"),
                "Refresh maintenance failed or incomplete",
            )
            # The runner requires a fresh implementation rationale for these paths.
            require(
                not evidence["architecture"]["affected"],
                "Refresh requires fresh design rationale",
            )
            summary["maintenance"] = dict(
                documentation=evidence["documentation"],
                reason=evidence["reason"],
                guides=[
                    guide
                    for guide in evidence["guides"]
                    if guide in before or guide in task.allowed_paths
                ],
            )
        request = ReviewInput(
            task=task,
            base_commit=base,
            patch_sha256=report["patch_sha256"],
            diff=patch.decode(),
            original=before,
            candidate=workspace.context(source, task),
            verification=summary,
        )
        guard()
        binding = delivery.resolve(p, claim["issue"]).reviewer
        try:
            reviewer = REVIEWERS[binding.agent](binding.model)
            raw = reviewer.review(request, min(300, p.timeout))
        except RuntimeError as exc:
            raise ValueError("Refresh reviewer unavailable") from exc
        require(len(raw) <= 128000, "Oversized refresh review")
        review = ReviewResult.model_validate_json(raw)
        require(
            review.verdict == "passed" and not review.findings,
            "Fresh independent review required",
        )
        expected = refresh_commit(source, tree, previous, base)
        date = workspace.git(source, "show", "-s", "--format=%cI", expected)
        yield (
            source,
            ref,
            dict(
                expected=expected,
                commit_date=date.decode().strip(),
                tree=tree,
                candidate=snapshot["candidate_sha256"],
                verification=result,
                reviewer=binding.model_dump(),
                review=review.model_dump(),
            ),
        )


def refresh(db, out, repo, path, p, claim, run):
    key = tuple(run.report["intake"])
    row = db.execute(
        "SELECT evidence FROM issue_refreshes WHERE run=?", (claim["run"],)
    ).fetchone()
    if not row and (
        claim["phase"] not in ("published", "pending")
        or delivery.head(p) == claim["base"]
    ):
        return None
    plan, changes = delivery.publication_plan(run, p)
    delivery.ordinary_paths(p, changes)
    receipt = run.path / "issue-publication.json"
    submitted = json.loads(receipt.read_text())
    previous = submitted["commit"]
    require(
        submitted["status"] == "submitted"
        and submitted["number"] == claim["pr"]
        and submitted["plan"] == plan
        and plan["branch"].startswith("factory/")
        and re.fullmatch("[0-9a-f]{40}", previous),
        "Missing Factory publication identity",
    )
    prefix = f"repos/{p.target}"
    endpoint = f"{prefix}/pulls/{claim['pr']}"
    binding = observations.digest(
        json.dumps(
            [submitted, run.report, claim["grant_hash"], claim["revision"]],
            sort_keys=True,
        )
    )
    if row:
        evidence = json.loads(row[0])
        require(
            evidence["binding"] == binding
            and evidence["previous"] == previous
            and evidence.get("tree")
            and evidence["review"]["verdict"] == "passed"
            and evidence["verification"]["status"] == "passed",
            "Interrupted or changed refresh reservation",
        )
        if evidence.get("head"):
            require(
                claim["head"] == evidence["head"] == evidence["expected"]
                and claim["candidate"] == evidence["candidate"],
                "Refreshed identity changed",
            )
            return evidence
        require(
            claim["phase"] == "pending"
            or (
                claim["phase"] == "refresh_uncertain"
                and "dispatch_pending" not in evidence
            ),
            "Refresh held for inspection",
        )
    else:
        base = delivery.head(p)
        require(base != claim["base"], "Refresh base changed")
        evidence = dict(
            binding=binding,
            base=base,
            previous=previous,
            protection=protection(p),
            original_base=claim["base"],
            patch_sha256=run.report["patch_sha256"],
            manifest_sha256=run.report["manifest_sha256"],
            grant_hash=claim["grant_hash"],
        )
    require(
        claim["head"] == previous and claim["candidate"] == plan["candidate"],
        "Factory head changed",
    )

    def guard(*, reconcile=False):
        delivery.validate(
            repo, path, out, p, {**claim, "base": evidence["base"]}, writing=True
        )
        require(protection(p) == evidence["protection"], "Refresh protection changed")
        old = github.api(f"{prefix}/git/commits/{previous}", host=p.host)
        require(
            old["tree"]["sha"] == plan["tree"]
            and [v["sha"] for v in old["parents"]] == [claim["base"]],
            "Original remote candidate changed",
        )
        pr = github.api(endpoint, host=p.host)
        current = pr["head"]["sha"] if reconcile else previous
        delivery.check_pr_identity(p, {**claim, "head": current}, pr, plan)
        require(
            pr["state"] == "open"
            and pr["merged"] is False
            and pr["draft"] is False
            and pr["auto_merge"] is None
            and pr["base"]["sha"] == evidence["base"]
            and not {"hold", "factory-hold"}.intersection(
                v["name"].lower() for v in pr["labels"]
            ),
            "PR held or changed during refresh",
        )
        ref = github.api(f"{prefix}/git/ref/heads/{plan['branch']}", host=p.host)
        require(
            ref["object"]["sha"] == current and re.fullmatch("[a-f0-9]{40}", current),
            "Remote branch changed",
        )
        delivery.drafts.verified(run)
        require(
            delivery.status(db, key) == claim
            and not (run.path / "issue-revalidation.json").exists()
            and json.loads(receipt.read_text()) == submitted
            and delivery.Run.load(out, db, claim["run"]).report == run.report
            and delivery.head(p) == evidence["base"]
            and delivery.same_grant(repo, path, out, p, claim),
            "Refresh authorization changed",
        )
        return current, pr["body"]

    if not row:
        guard()
        with db:
            require(
                db.execute(
                    "INSERT OR IGNORE INTO issue_refreshes VALUES (?,?)",
                    (claim["run"], json.dumps(evidence)),
                ).rowcount,
                "Refresh already reserved",
            )
            delivery.save(
                db, key, "refresh_reserved", "Single refresh reserved. Do not retry"
            )
        claim = delivery.status(db, key)
    # Legacy receipts without a marker may already have dispatched. Only reconcile.
    if not row or evidence.get("dispatch_pending") is True:
        with evaluate(
            out, p, claim, run, evidence["base"], plan, guard, evidence if row else None
        ) as (source, ref, result):
            require(delivery.status(db, key) == claim, "Refresh reservation changed")
            if not row:
                evidence.update(result, dispatch_pending=True)
                with db:
                    db.execute(
                        "UPDATE issue_refreshes SET evidence=? WHERE run=?",
                        (json.dumps(evidence), claim["run"]),
                    )
                    delivery.save(
                        db, key, "pending", "Verified refresh awaiting dispatch"
                    )
                claim = delivery.status(db, key)
            _, body = guard()
            delivery.prerequisite(
                db,
                out,
                repo,
                p,
                {**claim, "base": evidence["base"]},
                "refresh",
                path=path,
                run=run,
                refresh=evidence,
            )
            from . import managed_grants, manager_delivery

            linked = managed_grants.enrolled(p.target)
            standing = manager_delivery.authorize(
                repo,
                p,
                claim,
                run,
                plan,
                changes,
                "update",
                head=evidence["expected"],
                body=body if linked else None,
                refresh=evidence,
                protection=evidence["protection"],
            )
            require(bool(standing) == linked, "Host authority changed")
            pending = json.dumps(evidence)
            del evidence["dispatch_pending"]
            with db:
                require(
                    db.execute(
                        "UPDATE issue_refreshes SET evidence=? "
                        "WHERE run=? AND evidence=?",
                        (json.dumps(evidence), claim["run"], pending),
                    ).rowcount,
                    "Refresh reservation changed",
                )
                delivery.save(
                    db,
                    key,
                    "refresh_uncertain",
                    "Reconcile remote head. Never repeat update",
                )
            claim = delivery.status(db, key)
            try:
                delivery.remote_git(
                    source,
                    p,
                    "push",
                    f"--force-with-lease={ref}:{previous}",
                    f"{evidence['expected']}:{ref}",
                    **({"standing": standing} if standing is not None else {}),
                )
            except (OSError, subprocess.SubprocessError):
                # A lost response and a rejection are indistinguishable. Read only.
                pass
    current, _ = guard(reconcile=True)
    if current == previous:
        raise Pending("Refresh unconfirmed. Inspect remote state. No repeat update")
    require(current == evidence["expected"], "Unexpected remote head after refresh")
    commit = github.api(f"{prefix}/git/commits/{current}", host=p.host)
    require(
        commit["sha"] == current
        and commit["tree"]["sha"] == evidence["tree"]
        and [parent["sha"] for parent in commit["parents"]]
        == [previous, evidence["base"]],
        "Unexpected refresh parents or tree",
    )
    evidence["head"] = current
    with db:
        db.execute(
            "UPDATE issue_refreshes SET evidence=? WHERE run=?",
            (json.dumps(evidence), claim["run"]),
        )
        delivery.save(
            db,
            key,
            "pending",
            "Waiting for refreshed CI and reviews",
            head=current,
            candidate=evidence["candidate"],
        )
    return evidence
