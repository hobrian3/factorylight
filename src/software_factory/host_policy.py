"""Assess App-owned delivery or explicitly selected GitHub CLI documentation reports."""

import hashlib
import re
from typing import Literal

from pydantic import Field, field_validator

from . import downstream, downstream_policy
from .downstream import number, require
from .downstream_checks import branch_controls, digest
from .downstream_onboard import (
    _COMPETING,
    POLICY,
    RECONCILE,
    VERIFY,
    _reviewed_workflow,
    profile_error,
    render,
)
from .downstream_policy import Hold, Policy, check_controls


class _HostRules(Policy):
    version: int = Field(ge=2, le=2)
    controller: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    native_workflows: dict[str, str] = Field(default_factory=dict, max_length=16)
    native_checks: dict[str, str] = Field(default_factory=dict, max_length=64)
    sources: list[Literal["ordinary", "managed"]] = Field(min_length=1, max_length=2)
    auto_paths: list[str] = Field(min_length=1, max_length=128)
    actions_app_id: int = Field(default=15368, ge=15368, le=15368)

    @field_validator("native_workflows")
    @classmethod
    def native(cls, values):
        for path, expected in values.items():
            if (
                path.casefold() in (VERIFY, RECONCILE)
                or not re.fullmatch(
                    r"\.github/workflows/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}\.ya?ml",
                    path,
                )
                or not re.fullmatch(r"[0-9a-f]{64}", expected)
            ):
                raise ValueError(
                    "Require exact native workflow paths and SHA-256 digests"
                )
        return values

    @field_validator("sources", "auto_paths")
    @classmethod
    def exact(cls, values):
        if len(set(values)) != len(values) or any("*" in v or "?" in v for v in values):
            raise ValueError("Require unique exact entries")
        return values


class HostPolicy(_HostRules):
    installation_id: int = Field(gt=0)
    app_id: int = Field(gt=0)


class DocumentationReport(_HostRules):
    gh_login: str = Field(pattern="^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")
    gh_user_id: int = Field(gt=0)
    mode: Literal["report", "merge"]
    sources: list[Literal["ordinary"]] = Field(min_length=1, max_length=1)

    @field_validator("auto_paths")
    @classmethod
    def markdown(cls, paths):
        if not all(
            p == "README.md" or (p.startswith("docs/") and p.endswith(".md"))
            for p in paths
        ):
            raise ValueError("Require existing Markdown documentation")
        return paths


def parse_policy(raw: bytes) -> HostPolicy:
    return downstream_policy._parse(raw, HostPolicy)


def scope(policy, paths, lines):
    """Apply the same host scope to a local managed patch and the remote diff."""
    require(
        isinstance(policy, _HostRules)
        and isinstance(paths, (list, tuple, set))
        and all(isinstance(path, str) for path in paths)
        and 0 < len(paths) == len(set(paths)) <= policy.max_files
        and type(lines) is int
        and len(paths) <= lines <= policy.max_changed_lines,
        "Review file and changed line limits",
        "human_review",
        "scope",
    )
    for path in paths:
        downstream_policy._ordinary(policy, path)
        require(
            path in policy.auto_paths
            and path.endswith(
                (
                    ".md",
                    ".py",
                    ".js",
                    ".jsx",
                    ".ts",
                    ".tsx",
                    ".css",
                    ".html",
                    ".go",
                    ".rs",
                    ".java",
                )
            )
            and not re.search(
                r"worker|credential|secret|security|dependenc|password|auth|permission|"
                r"(?:^|[./_-])(?:config|settings|admin|login|billing|payment|middleware|db|database|schema|deploy|release|build|vendor|generated)(?:[./_-]|$)",
                path,
                re.I,
            ),
            "Require explicitly approved low-risk source or documentation",
            "human_review",
            "scope",
        )


def _controls(api, base, policy, raw, *, reconcile=None):
    expected = render(api.context.pin, policy.base)[VERIFY]
    require(
        downstream.content(api, VERIFY, base) == expected,
        "Restore the pinned verifier caller",
        code="controls",
    )
    files = {POLICY: raw, VERIFY: expected}
    if reconcile is not None:
        files[RECONCILE] = reconcile
    tree = downstream_policy._tree(api.get, base)
    workflows = {
        path
        for path in tree
        if path.casefold().startswith(".github/workflows/")
        and path.casefold().endswith((".yaml", ".yml"))
    }
    require(
        workflows
        == {
            VERIFY,
            *policy.native_workflows,
            *({RECONCILE} if reconcile is not None else set()),
        },
        "Remove competing or unreviewed workflows",
        code="ownership",
    )
    for path, approved in policy.native_workflows.items():
        data = downstream.content(api, path, base)
        require(
            hashlib.sha256(data).hexdigest() == approved
            and not _COMPETING.search(data)
            and (
                reconcile is None
                or _reviewed_workflow(path, data, policy.native_workflows)
            ),
            "Review native CI bytes and competing merge authority",
            code="ownership",
        )
        files[path] = data

    def acceptance(path):
        files[path] = downstream.content(api, path, base)
        return files[path]

    require(
        profile_error(acceptance) is None,
        "Check independent data profile and cases",
        code="acceptance",
    )
    check_controls(tree, files)
    for path in policy.auto_paths:
        scope(policy, [path], 1)
        require(
            tree.get(path, ())[:2] == ("blob", "100644"),
            "Approve existing regular files only",
            code="scope",
        )
    workflow = api.get("actions/workflows/" + VERIFY.split("/")[-1])
    require(
        workflow["state"] == "active"
        and workflow["path"] == VERIFY
        and number(workflow["id"]) == policy.workflow_id,
        "Check the active verification workflow identity",
        code="controls",
    )
    # A policy grant survives unrelated base edits, not a change to trusted inputs.
    trusted = {
        path: value for path, value in tree.items() if path.startswith(".factory/")
    }
    trusted.update(
        {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
    )
    return trusted


def _native_ids(api, policy, bindings):
    contexts = {
        name
        for name, app in bindings.items()
        if name != policy.check_name and app == policy.actions_app_id
    }
    paths = set(policy.native_checks.values())
    require(
        contexts == policy.native_checks.keys()
        and paths <= policy.native_workflows.keys(),
        "Map every required native Actions context to a reviewed workflow",
        code="native_ci",
    )
    ids = {}
    for path in sorted(paths):
        workflow = api.get("actions/workflows/" + path.split("/")[-1])
        identity = number(workflow["id"])
        require(
            workflow["state"] == "active"
            and workflow["path"] == path
            and identity != policy.workflow_id
            and identity not in ids.values(),
            "Check active native workflow identities",
            code="native_ci",
        )
        ids[path] = identity
    return ids


def authority(api, record):
    """Read the current protected grant, even when no PR exists."""
    try:
        c = api.context
        cli = bool(getattr(c, "gh_login", None))
        branch, base = (
            downstream.repository_identity(api) if cli else downstream.repository(api)
        )
        raw = downstream.content(api, POLICY, base)
        if cli:
            policy = downstream_policy._parse(raw, DocumentationReport)
            identity = (policy.gh_login, policy.gh_user_id) == (
                c.gh_login,
                c.gh_user_id,
            )
            actor = dict(gh_login=c.gh_login, gh_user_id=number(c.gh_user_id))
        else:
            policy = parse_policy(raw)
            identity = (policy.installation_id, policy.app_id) == (
                c.installation_id,
                c.app_id,
            )
            actor = dict(
                app_id=number(c.app_id),
                installation_id=number(c.installation_id),
                app_slug=c.app_slug,
            )
        require(
            policy.base == branch
            and policy.factorylight_sha == c.pin
            and policy.controller == c.controller
            and identity
            and policy.workflow_id > 0
            and policy.ownership_confirmed,
            "Bind the host to the protected branch, verifier and exclusive ownership",
            code="policy",
        )
        trusted = _controls(api, base, policy, raw)
        protection, bindings, _, rule = branch_controls(
            api.get, api.pages, policy, {"ref": branch, "sha": base}, api.branch_rule
        )
        require(len(bindings) > 1, "Require independent native CI", code="native_ci")
        native_ids = _native_ids(api, policy, bindings)
        protection_hash = digest([protection, rule])
        setting = downstream.remote_mode(api)
        require(
            not cli
            or getattr(c, "gh_merge", False)
            or setting == policy.mode == "report",
            "CLI reports require report mode unless explicitly registered for exact approvals",
            code="mode",
        )
        record.update(
            repository_id=number(c.repository_id),
            base=base,
            protection=protection_hash,
            controls=digest([trusted, protection_hash, native_ids]),
            native_workflow_ids=native_ids,
            controller=c.controller,
            **actor,
            pin=c.pin,
            workflow_id=policy.workflow_id,
            policy_mode=policy.mode,
            repository_mode=setting,
        )
        return base, policy, setting
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
    ) as error:
        if hasattr(error, "retry_after"):
            raise
        raise Hold(
            "blocked",
            "Check protected host policy, controls and repository access",
            "authority",
        ) from None


def assess(api, n, record, *, managed=False):
    """The caller must authenticate a managed delivery before passing managed=True."""
    base, policy, setting = authority(api, record)
    source = "managed" if managed else "ordinary"
    require(
        type(managed) is bool and source in policy.sources,
        "PR source is not enabled",
        "human_review",
        "source",
    )
    record.update(pr=number(n), source=source)
    try:
        decision = downstream.assess_pr(
            api, n, record, base, policy, setting, {}, managed=managed, scope=scope
        )
        record.update(
            tree=decision[1], branch=decision[2], run_attempt=record["attempt"]
        )
        return decision
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
    ) as error:
        if hasattr(error, "retry_after"):
            raise
        raise Hold("blocked", "Incomplete PR assessment evidence", "evidence") from None
