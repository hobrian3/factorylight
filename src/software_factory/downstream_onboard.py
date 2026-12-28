"""Offline downstream GitHub Actions callers. Never authorize a remote change."""

import json
import os
import re
import stat
import tomllib
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .workspace import git, revision

VERIFY = ".github/workflows/factorylight-pr.yml"
RECONCILE = ".github/workflows/factorylight-reconcile.yml"
POLICY = ".factory/merge.toml"

_PR = """name: FactoryLight PR
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review, edited]
permissions:
  contents: read
jobs:
  verify:
    uses: hobrian3/factorylight/.github/workflows/verify-downstream.yml@PIN
"""

_CONTROLLER = """name: FactoryLight reconciliation
on:
  workflow_run:
    workflows: [FactoryLight PR]
    types: [completed]
  schedule:
    - cron: '17,47 * * * *'
  workflow_dispatch:
permissions: {}
concurrency:
  group: factorylight-reconcile-${{ github.repository_id }}
  cancel-in-progress: false
jobs:
  reconcile:
    if: >-
      github.ref == format('refs/heads/{0}', github.event.repository.default_branch) &&
      (vars.FACTORYLIGHT_MODE == 'report' || vars.FACTORYLIGHT_MODE == 'merge')
    environment: factorylight-merge
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - id: app
        uses: actions/create-github-app-token@acaece7d8da19e4b5d04e168913c70a76932682e # v3.5.0
        with:
          client-id: ${{ vars.FACTORYLIGHT_APP_CLIENT_ID }}
          private-key: ${{ secrets.FACTORYLIGHT_APP_PRIVATE_KEY }}
          owner: ${{ github.repository_owner }}
          repositories: ${{ github.event.repository.name }}
          permission-actions: read
          permission-administration: read
          permission-checks: read
          permission-contents: ${{ vars.FACTORYLIGHT_MODE == 'merge' && 'write' || 'read' }}
          permission-environments: read
          permission-metadata: read
          permission-pull-requests: read
          permission-statuses: read
          permission-variables: read
      - id: reconcile
        uses: hobrian3/factorylight/.github/actions/reconcile@PIN
        with:
          pin: 'PIN'
          mode: ${{ vars.FACTORYLIGHT_MODE }}
        env:
          GH_TOKEN: ${{ steps.app.outputs.token }}
"""


def render(pin: str, base: str) -> dict[str, bytes]:
    if not re.fullmatch(r"[0-9a-f]{40}", pin) or pin == "0" * 40:
        raise ValueError("Expected a full lowercase --factorylight-sha commit pin")
    return _templates(pin, base)


def _templates(pin: str, base: str) -> dict[str, bytes]:
    if (
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,254}", base)
        or ".." in base
        or base.endswith(".")
        or any(
            not part or part.startswith(".") or part.endswith(".lock")
            for part in base.split("/")
        )
    ):
        raise ValueError("Expected a safe --base branch name")
    policy = f'''version = 1
mode = "report"
base = {json.dumps(base)}
factorylight_sha = "{pin}"
workflow_id = 0
ownership_confirmed = false
reserved_prs = []
auto_paths = ["docs/guides/**/*.md"]
manual_paths = [
    ".github/**", ".factory/**", "scripts/**", "tests/**", "auth/**",
    "security/**", "infra/**", "migrations/**", "docs/architecture/**",
]
hold_labels = ["hold", "factory-hold"]
max_files = 4
max_changed_lines = 120
'''
    return {
        VERIFY: _PR.replace("PIN", pin).encode(),
        RECONCILE: _CONTROLLER.replace("PIN", pin).encode(),
        POLICY: policy.encode(),
    }


@contextmanager
def _directory(repo, parent, *, create=False):
    """Anchor each component at its opened parent, including during creation."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        fd = os.open(repo, flags)
        stack.callback(os.close, fd)
        for part in parent.parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def _read(repo, path, *, acceptance=False):
    try:
        with _directory(repo, path.parent) as directory:
            entry = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(entry.st_mode):
                raise ValueError(f"Expected a regular file without symlinks: {path}")
            if acceptance and (entry.st_mode & 0o111 or entry.st_size > 4_000_000):
                raise ValueError(
                    f"Expected a non-executable acceptance file up to 4 MB: {path}"
                )
            fd = os.open(
                path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            with os.fdopen(fd, "rb") as stream:
                return stream.read(4_000_001 if acceptance else 1_048_577)
    except FileNotFoundError:
        return None


def _create(repo, path, data):
    with _directory(repo, path.parent, create=True) as directory:
        fd = os.open(
            path.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o644,
            dir_fd=directory,
        )
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)


def _other_workflows(repo):
    parent = Path(VERIFY).parent
    try:
        with _directory(repo, parent) as directory:
            names = os.listdir(directory)
    except FileNotFoundError:
        return [], []
    workflows = []
    possible = []
    for name in sorted(names):
        path = parent / name
        if str(path) in (VERIFY, RECONCILE) or path.suffix not in (".yml", ".yaml"):
            continue
        workflows.append(str(path))
        data = _read(repo, path)
        if data is None or len(data) > 1_048_576 or b"factorylight" in data.lower():
            possible.append(str(path))
    return workflows, possible


def _profile(repo):
    from .harness.config import Profile
    from .harness.requirements import unique_object

    def invalid_constant(_):
        raise ValueError("Not a JSON constant")

    raw = _read(repo, Path(".factory/ci.toml"), acceptance=True)
    if raw is None:
        return "missing .factory/ci.toml"
    try:
        profile = Profile.model_validate(tomllib.loads(raw.decode()))
        harness = profile.harness
        data = harness.data
        if (
            profile.model_fields_set != {"version", "harness"}
            or harness.model_fields_set != {"capabilities", "data"}
            or harness.capabilities != ["data"]
            or not data
            or data.model_fields_set - {"image", "command", "cases", "timeout_seconds"}
            or not re.fullmatch(
                r"docker\.io/library/[a-z0-9][a-z0-9_-]*@sha256:[0-9a-f]{64}",
                data.image,
            )
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.json", data.cases)
        ):
            raise ValueError
    except (ValueError, RecursionError):
        return "invalid .factory/ci.toml: require a data-only profile, pinned Docker Official Image and local JSON cases"
    fixture = _read(repo, Path(".factory") / data.cases, acceptance=True)
    if fixture is None:
        return "missing cases"
    try:
        cases = json.loads(
            fixture.decode(),
            object_pairs_hook=unique_object,
            parse_constant=invalid_constant,
        )
        if (
            not isinstance(cases, list)
            or not 1 <= len(cases) <= 32
            or not all(
                isinstance(case, dict) and set(case) == {"input", "expected"}
                for case in cases
            )
        ):
            raise ValueError
    except (ValueError, RecursionError):
        return "invalid cases"
    return "parsed locally, acceptance not executed"


def onboard_ci(
    repo: Path, pin: str | None, base: str, controller: bool, write: bool, check: bool
):
    if write and check:
        raise ValueError("Choose either --write or --check")
    if write and pin is None:
        raise ValueError(
            "Confirm a reviewed FactoryLight commit with --factorylight-sha before writing"
        )
    head = revision(repo, offline=True)
    templates = (
        render(pin, base)
        if pin is not None
        else _templates("<REVIEWED_FACTORYLIGHT_SHA>", base)
    )
    if not controller:
        templates = {VERIFY: templates[VERIFY]}
    profile = _profile(repo)
    workflows, ambiguous = _other_workflows(repo)
    origin_head = (
        git(
            repo,
            "for-each-ref",
            "--format=%(symref)",
            "refs/remotes/origin/HEAD",
            offline=True,
        )
        .decode()
        .strip()
    )
    cached_base = (
        origin_head.removeprefix("refs/remotes/origin/")
        if origin_head.startswith("refs/remotes/origin/")
        else None
    )
    config_present = _read(repo, Path(".factory/config.toml")) is not None
    files = {}
    rollout = {}
    for name, data in templates.items():
        existing = _read(repo, Path(name))
        if existing is None:
            files[name] = "missing"
        elif name != POLICY:
            if pin is None:
                files[name] = "unconfirmed pin"
            else:
                files[name] = "matches" if existing == data else "conflict"
        else:
            from .downstream_policy import parse_policy

            try:
                policy = parse_policy(existing)
            except ValueError:
                files[name] = "conflict"
            else:
                if pin is None:
                    files[name] = "unconfirmed pin"
                else:
                    files[name] = (
                        "matches"
                        if (policy.factorylight_sha, policy.base) == (pin, base)
                        else "conflict"
                    )
                rollout = {
                    "mode": policy.mode,
                    "workflow_id": policy.workflow_id,
                    "ownership_confirmed": policy.ownership_confirmed,
                    "check_name": policy.check_name,
                    "reserved_prs": policy.reserved_prs,
                }
    if write:
        conflicts = [name for name, state in files.items() if state == "conflict"]
        if ambiguous or conflicts:
            raise ValueError(
                f"Review conflicting or ambiguous files before writing: {ambiguous + conflicts}"
            )
        if (
            not controller
            and files[VERIFY] == "missing"
            and (
                _read(repo, Path(POLICY)) is not None
                or _read(repo, Path(RECONCILE)) is not None
            )
        ):
            raise ValueError(
                "Check the existing installation with --controller before restoring verification"
            )
        if rollout.get("mode") == "merge" and "missing" in files.values():
            raise ValueError("Restore report mode before installing missing workflows")
        for name, state in files.items():
            if state == "missing":
                _create(repo, Path(name), templates[name])
                files[name] = "created"
    if files.get(POLICY) == "created":
        rollout = {"mode": "report", "workflow_id": 0, "ownership_confirmed": False}
    local_ok = (
        not ambiguous
        and profile.startswith("parsed")
        and all(state in ("matches", "created") for state in files.values())
    )
    return {
        "head": head,
        "base": base,
        "cached_origin_default": cached_base,
        "other_workflows": workflows,
        "development_config_present": config_present,
        "factorylight_sha": pin,
        "controller": controller,
        "files": files,
        "profile": profile,
        "possible_ambiguous_workflows": ambiguous,
        "local_ok": local_ok,
        "rollout": rollout,
        "expected": {
            "workflow": "FactoryLight PR",
            "permissions": "contents: read",
            "check": "verify / FactoryLight acceptance",
            **(
                {
                    "controller_permissions": "permissions: {}, dedicated repository App with no bypass, contents read for report or write for merge",
                    "environment": "factorylight-merge protected for the default branch only",
                    "repository_variable": "FACTORYLIGHT_MODE=report before enabling merge",
                }
                if controller
                else {}
            ),
        },
        "remote": dict.fromkeys(
            (
                "permissions",
                "pin_availability",
                "workflow_identity",
                "required_checks",
                "branch_protection",
                "environment_protection",
                "ambiguous_evidence",
                "rollout_readiness",
            ),
            "unknown (offline)",
        ),
        "next_step": "Review the pin and trusted .factory/ci.toml. Confirm GitHub permissions, unique workflow and required check, branch protection and report evidence before merge rollout.",
        **(
            {"preview": {name: data.decode() for name, data in templates.items()}}
            if not write and not check
            else {}
        ),
    }
