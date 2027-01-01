"""Reserve exact managed issue actions. Never grant from a task."""

import hashlib
import json
import os
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from pydantic import Field, PositiveInt

from . import downstream_policy, github, managed_grants, replay, workspace
from .artifacts import write
from .execution import drafts
from .harness.requirements import unique_object
from .manager_control import check_active, managed
from .models import Model, Text


class Consent(Model):
    request: dict
    issued_at: PositiveInt
    expires_at: PositiveInt


class SoloRule(Model):
    repository_id: PositiveInt
    base: Text
    rule_id: Text


class Policy(Model):
    low_risk_paths: list[Text] = Field(min_length=1)
    max_files: PositiveInt
    max_lines: PositiveInt
    trusted_checks: dict[Text, PositiveInt] = Field(min_length=1)
    documentation_only: bool = Field(False, strict=True)
    solo_rule: SoloRule | None = None
    approval: Consent | None = None


def read_policy():
    from .issue_delivery import Pending
    from .manager import private

    location = os.getenv("FACTORY_MANAGER_POLICY")
    if not location:
        raise Pending("Managed delivery requires private operator policy")
    path = Path(location)
    if path.exists():
        private(path)
    raw = github.read_private(path)
    if not raw:
        raise Pending("Managed delivery requires private operator policy")
    return (
        path,
        raw,
        Policy.model_validate(json.loads(raw, object_pairs_hook=unique_object)),
    )


def documentation_rule(p, base, reviews, owner_type):
    """Bind complete bypass evidence to the registered repository and current base."""
    from . import downstream_checks as proof
    from .issue_delivery import Hold, require

    require(base["ref"] == p.base, "Unexpected branch rule base")
    result = github.api(
        "graphql", proof.branch_rule_request(p.target, p.base), host=p.host
    )
    require("errors" not in result, "Incomplete branch rule evidence")
    try:
        repo = result["data"]["repository"]
        require(
            type(repo["databaseId"]) is int
            and repo["databaseId"] == p.repository_id
            and repo["owner"]["__typename"] == owner_type,
            "Unexpected branch rule owner",
        )
        return proof.exact_rule(repo["ref"], base, reviews)
    except (downstream_policy.Hold, KeyError, TypeError) as exc:
        raise Hold("Missing exact branch protection evidence") from exc


def solo_protection(p, base, policy):
    """Prove the opt-in organization's exact zero-review rule. Never infer missing settings."""
    from .issue_delivery import protection_policy, require

    rule = policy.solo_rule
    require(
        policy.documentation_only
        and rule
        and rule.repository_id == p.repository_id
        and rule.base == p.base == base["ref"],
        "Wrong solo documentation scope",
    )
    protection = protection_policy(p)
    reviews = protection["required_pull_request_reviews"]
    required = protection["required_status_checks"]
    checks = required["checks"]
    require(
        type(reviews["required_approving_review_count"]) is int
        and reviews["required_approving_review_count"] == 0
        and reviews["require_last_push_approval"] is False
        and reviews["require_code_owner_reviews"] is False
        and reviews["dismiss_stale_reviews"] is True
        and (
            "bypass_pull_request_allowances" not in reviews
            or reviews["bypass_pull_request_allowances"]
            == dict(users=[], teams=[], apps=[])
        )
        and protection["allow_deletions"]["enabled"] is False
        and protection["allow_force_pushes"]["enabled"] is False
        and protection["required_conversation_resolution"]["enabled"] is True
        and len(checks) == len(required["contexts"]) == len(policy.trusted_checks)
        and set(required["contexts"]) == set(policy.trusted_checks) == set(p.checks)
        and all(type(c["app_id"]) is int for c in checks)
        and {c["context"]: c["app_id"] for c in checks} == policy.trusted_checks,
        "Incompatible documentation branch protection",
    )
    identity = documentation_rule(p, base, reviews, "Organization")
    require(identity == rule.rule_id, "Branch rule changed")
    return dict(protection, manager_solo_rule=identity)


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def documentation_scope(paths, policy):
    from .issue_delivery import require

    require(
        set(paths) <= set(policy.low_risk_paths)
        and all(
            Path(path).name == "README.md"
            or (path.startswith("docs/") and path.endswith(".md"))
            for path in paths
        ),
        "Documentation policy requires README.md or docs Markdown files on the allowlist",
    )


def scope(policy, run, changes, *, standing=False):
    from .issue_delivery import Hold, require

    paths = {c["path"] for c in changes}
    require(
        0 < len(paths) == len(changes) <= policy.max_files
        and paths <= set(policy.low_risk_paths)
        and all(c["mode"] == "100644" and "\x00" not in c["content"] for c in changes),
        "Managed delivery requires low-risk regular files within the file limit",
    )
    # The downstream protected-path floor applies even to explicit allowlist entries.
    controls = SimpleNamespace(auto_paths=policy.low_risk_paths, manual_paths=[])
    for path in paths:
        try:
            downstream_policy._ordinary(controls, path)
        except downstream_policy.Hold:
            raise Hold("Protected path requires manual delivery") from None
        require(
            not re.search(
                r"worker|credential|secret|security|dependenc|password|"
                r"(?:^|/)(?:pubspec|mix|podfile|cartfile|project\.clj|packages|"
                r"nuget|conanfile|vcpkg|meson|rebar|build|flake|paket)(?:[.-]|$)",
                path,
                re.I,
            ),
            "Protected path requires manual delivery",
        )
    if policy.documentation_only:
        documentation_scope(paths, policy)
    patch = replay.read_checked(run.path / "change.patch", run.report["patch_sha256"])
    if policy.documentation_only or standing:
        require(
            not re.search(
                rb"^(new file mode|deleted file mode|old mode|new mode|rename |copy |GIT binary patch|--- /dev/null|\+\+\+ /dev/null)",
                patch,
                re.M,
            ),
            "Documentation policy permits edits to existing files only"
            if policy.documentation_only
            else "Standing permission permits edits to existing files only",
        )
    with TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "change.patch").write_bytes(patch)
        stats = workspace.git(
            root, "apply", "--numstat", "-z", "change.patch", offline=True
        )
    rows = [row.split("\t", 2) for row in stats.decode().split("\0")[:-1]]
    require(
        len(rows) == len(paths)
        and {row[-1] for row in rows} == paths
        and not re.search(rb"^(old mode|rename from|copy from) ", patch, re.M),
        "Managed delivery requires complete text changes without mode changes or moves",
    )
    lines = sum(int(added) + int(deleted) for added, deleted, _ in rows)
    require(0 < lines <= policy.max_lines, "Managed change exceeds line limit")
    return dict(paths=sorted(paths), lines=lines)


def created_here(run, plan, request, *, standing=False, refresh=None):
    """A matching branch name alone does not prove Factory opened this PR."""
    from .issue_delivery import require

    published = json.loads(
        (run.path / "issue-publication.json").read_text(),
        object_pairs_hook=unique_object,
    )
    receipt = managed_grants.Reservation if standing else Consent
    consent = receipt.model_validate(
        json.loads(
            (run.path / "manager-create.json").read_text(),
            object_pairs_hook=unique_object,
        )
    )
    body = json.loads(
        (run.path / "manager-pr-body.json").read_text(), object_pairs_hook=unique_object
    )["body"]
    expected = dict(
        request,
        action="create",
        base=plan["parent"],
        candidate=plan["candidate"],
        tree=plan["tree"],
        head=refresh["previous"] if refresh else request["head"],
        previous=None,
        pr=None,
        protection_sha256=None,
        body_sha256=hashlib.sha256(body.encode()).hexdigest(),
    )
    require(
        published["status"] == "submitted"
        and published.get("creation_confirmed") is True
        and request["body_sha256"] == expected["body_sha256"]
        and published["number"] == request["pr"]
        and published["commit"] == expected["head"]
        and published["plan"] == plan
        and canonical(consent.request) == canonical(expected),
        "Missing matching Factory PR creation evidence",
    )


def authorize(
    repo,
    p,
    d,
    run,
    plan,
    changes,
    action,
    *,
    head=None,
    refresh=None,
    body=None,
    protection=None,
    continuation=False,
):
    """Record an exact request, then reserve before dispatch. Never retry a reservation."""
    from .issue_delivery import Pending, external, ordinary_paths, require

    standing = managed_grants.enrolled(p.target)
    if getattr(p, "autonomous", False):
        require(standing and managed(), "Autonomous delivery requires a linked App")
    if not managed():
        return
    from .manager import private

    check_active()
    path, raw, policy = read_policy()
    external(repo, path)
    if policy.solo_rule:
        require(
            policy.documentation_only
            and policy.solo_rule.repository_id == p.repository_id
            and policy.solo_rule.base == p.base,
            "Invalid solo documentation grant",
        )
    if action == "merge":
        require(
            protection
            and protection.get("manager_solo_rule")
            == (policy.solo_rule.rule_id if policy.solo_rule else None),
            "Review policy changed",
        )
    drafts.verified(run)
    ordinary_paths(p, changes)
    stats = scope(policy, run, changes, standing=standing)
    if action == "merge" and not standing:
        # Filenames cannot identify every language's dependency or policy files.
        require(
            all(path.endswith(".md") for path in stats["paths"]),
            "Only reviewed Markdown paths qualify for managed merging",
        )
    evidence = refresh or plan
    base = refresh["base"] if refresh else d["base"]
    if refresh:
        require(
            refresh["verification"]["status"] == "passed"
            and refresh["verification"]["exit_code"] == 0
            and refresh["review"]["verdict"] == "passed"
            and not refresh["review"]["findings"]
            and refresh["patch_sha256"] == run.report["patch_sha256"]
            and refresh["manifest_sha256"] == run.report["manifest_sha256"]
            and refresh["expected"] == head,
            "Missing independent refreshed acceptance and review",
        )
    require(
        action in {"prepare", "push", "create", "update", "merge"}
        and plan["live"] is True
        and plan["candidate"] == run.report["candidate_sha256"]
        and plan["parent"] == run.report["base_commit"]
        and run.report["run_id"] == d["run"]
        and (action == "prepare" or re.fullmatch("[a-f0-9]{40}", head))
        and (action != "create" or body)
        and (
            action != "update"
            or (refresh and protection and refresh["previous"] == d["head"])
        )
        and (
            action not in ("update", "merge") or (type(d["pr"]) is int and d["pr"] > 0)
        )
        and (
            action != "merge"
            or (
                d["candidate"] == evidence["candidate"]
                and head == d["head"]
                and protection
            )
        ),
        "Missing managed delivery identity",
    )
    if action in ("push", "create"):
        commit = github.api(f"repos/{p.target}/git/commits/{head}", host=p.host)
        require(
            commit["sha"] == head
            and commit["tree"]["sha"] == plan["tree"]
            and [parent["sha"] for parent in commit["parents"]] == [base],
            "Managed publication commit changed",
        )
    if protection:
        bindings = protection["required_status_checks"]["checks"]
        require(
            {c["context"]: c["app_id"] for c in bindings} == policy.trusted_checks,
            "Protected checks must match trusted GitHub Apps",
        )
    request = dict(
        registration=os.environ["FACTORY_MANAGER_ID"],
        action=action,
        host=p.host,
        target=p.target,
        repository_id=p.repository_id,
        base_ref=p.base,
        base=base,
        issue_id=d["issue"],
        issue_number=d["number"],
        revision=d["revision"],
        grant_sha256=d["grant_hash"],
        run=d["run"],
        candidate=evidence["candidate"],
        patch_sha256=run.report["patch_sha256"],
        manifest_sha256=run.report["manifest_sha256"],
        tree=evidence["tree"],
        branch=plan["branch"],
        head=head,
        pr=d["pr"],
        previous=refresh["previous"] if refresh else None,
        body_sha256=hashlib.sha256(body.encode()).hexdigest() if body else None,
        protection_sha256=digest(protection) if protection else None,
        policy_sha256=digest(
            policy.model_dump(exclude={"approval"}, exclude_defaults=True)
        ),
        **stats,
    )
    if policy.documentation_only:
        require(
            not refresh and action != "update",
            "Documentation refresh requires manual review",
        )
    if (policy.documentation_only and action == "merge") or (
        standing and action in ("update", "merge")
    ):
        created_here(run, plan, request, standing=standing, refresh=refresh)
    if action == "create":
        write(run.path / "manager-pr-body.json", dict(body=body))
    write(run.path / "manager-request.json", request)
    approval = policy.approval
    if standing:
        approval = managed_grants.reserve(p, request)
    elif (
        not approval
        or canonical(approval.request) != canonical(request)
        or not approval.issued_at
        <= time.time()
        < approval.expires_at
        <= approval.issued_at + 900
    ):
        raise Pending(
            f"Operator approval required for {action}. Inspect manager-request.json"
        )
    private(path)
    require(github.read_private(path) == raw, "Manager policy changed during dispatch")
    receipt = run.path / f"manager-{action}.json"

    def reserve_receipt():
        with receipt.open("x") as stream:
            stream.write(canonical(approval.model_dump()))
            stream.flush()
            os.fsync(stream.fileno())

    # A standing merge can still be waiting for permission on its second check.
    # Never remove a reservation that could belong to an earlier dispatch.
    defer_receipt = standing and action == "merge"
    if continuation:
        require(
            action == "prepare"
            and receipt.read_text() == canonical(approval.model_dump()),
            "Upload approval changed",
        )
    elif not defer_receipt:
        reserve_receipt()
    check_active()
    require(standing == managed_grants.enrolled(p.target), "Host authority changed")
    if standing:
        require(
            managed_grants.reserve(p, request) == approval, "Standing grant changed"
        )
    if defer_receipt:
        reserve_receipt()
    return standing
