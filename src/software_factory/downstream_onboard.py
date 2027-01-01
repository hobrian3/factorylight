"""Offline downstream GitHub Actions callers. Never authorize a remote change."""

import difflib
import hashlib
import json
import os
import re
import secrets
import stat
import tomllib
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .workspace import git, revision

VERIFY = ".github/workflows/factorylight-pr.yml"
RECONCILE = ".github/workflows/factorylight-reconcile.yml"
POLICY = ".factory/merge.toml"

# Reviewed read-only workflows, never callers or controllers. Re-audit byte changes.
_READ_ONLY = {
    "3c9f2a9341d51c0f9facb8a313e2bc364a71adebf7c2355c5dca8bbccb97e740",  # reusable
    "80f7e04718e760656b3f2ead5120986391667204fe64e80be12520c8c66aed51",  # advisory
}
_COMPETING = re.compile(
    rb"factorylight|gh\s+pr\s+merge|mergepullrequest|pulls\.merge\b|"
    rb"(?:auto[-_ ]?merge|merge[-_ ]?queue)|/pulls/[^/\n]+/merge\b|"
    rb"contents[\"']?\s*:\s*[\"']?write\b|write-all\b",
    re.I,
)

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

_TRIGGERS = """name: FactoryLight reconciliation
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
"""
_CONTROLLER = (
    _TRIGGERS
    + """  reconcile:
    if: >-
      github.ref == format('refs/heads/{0}', github.event.repository.default_branch) &&
      (vars.FACTORYLIGHT_MODE == 'report' || vars.FACTORYLIGHT_MODE == 'merge')
    environment: factorylight-merge
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - name: Check exact authority inputs before requesting a token
        shell: bash
        env:
          BASE: ${{ github.event.repository.default_branch }}
          MODE: ${{ vars.FACTORYLIGHT_MODE }}
          REPOSITORY: ${{ github.event.repository.full_name }}
          CLIENT_ID: ${{ vars.FACTORYLIGHT_APP_CLIENT_ID }}
        run: |
          test "$GITHUB_RUN_ATTEMPT" = 1
          test -n "$BASE" && test "$GITHUB_REF" = "refs/heads/$BASE" || exit 1
          test "$GITHUB_REPOSITORY" = "$REPOSITORY"
          test -n "$CLIENT_ID"
          case "$GITHUB_EVENT_NAME" in workflow_run|workflow_dispatch|schedule) ;; *) exit 1 ;; esac
          case "$MODE" in report|merge) ;; *) exit 1 ;; esac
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
          permission-metadata: read
          permission-pull-requests: read
          permission-statuses: read
          permission-actions-variables: read
      - id: reconcile
        uses: hobrian3/factorylight/.github/actions/reconcile@PIN
        with:
          pin: 'PIN'
          mode: ${{ vars.FACTORYLIGHT_MODE }}
        env:
          FACTORYLIGHT_APP_SLUG: ${{ steps.app.outputs.app-slug }}
          GH_TOKEN: ${{ steps.app.outputs.token }}
"""
)


def _actions_job(mode: str) -> str:
    operator, access = ("==", "write") if mode == "merge" else ("!=", "read")
    return f"""  {mode}:
    if: >-
      github.ref == format('refs/heads/{{0}}', github.event.repository.default_branch) &&
      github.run_attempt == 1 && vars.FACTORYLIGHT_MODE {operator} 'merge'
    permissions:
      actions: read
      checks: read
      contents: {access}
      pull-requests: read
      statuses: {access}
      issues: read
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - id: reconcile
        uses: hobrian3/factorylight/.github/actions/reconcile@PIN
        with:
          pin: 'PIN'
          mode: {mode}
          builtin: 'true'
          token: ${{{{ github.token }}}}
"""


def _validate_pin(pin: str):
    if not re.fullmatch(r"[0-9a-f]{40}", pin) or pin == "0" * 40:
        raise ValueError("Expected a full lowercase --factorylight-sha commit pin")


def render(pin: str, base: str) -> dict[str, bytes]:
    _validate_pin(pin)
    return _templates(pin, base)


def render_actions(pin: str, base: str) -> dict[str, bytes]:
    _validate_pin(pin)
    return _templates(pin, base, actions=True)


def _templates(pin: str, base: str, *, actions=False) -> dict[str, bytes]:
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
    workflow = _CONTROLLER
    auto_path = "docs/guides/**/*.md"
    if actions:
        workflow = _TRIGGERS + _actions_job("report") + _actions_job("merge")
        auto_path = "docs/guide.md"
    policy = f'''version = {3 if actions else 1}
mode = "report"
base = {json.dumps(base)}
factorylight_sha = "{pin}"
workflow_id = 0
ownership_confirmed = false
reserved_prs = []
auto_paths = ["{auto_path}"]
manual_paths = [
    ".github/**", ".factory/**", "scripts/**", "tests/**", "auth/**",
    "security/**", "infra/**", "migrations/**", "docs/architecture/**",
]
hold_labels = ["hold", "factory-hold"]
max_files = 4
max_changed_lines = 120
'''
    if actions:
        policy += """repository_id = 0
controller = "actions"
sources = ["ordinary"]
trusted_authors = [] # Numeric GitHub user IDs only
followup_confirmed = false
native_workflows = {}
native_checks = {}
"""
    return {
        VERIFY: _PR.replace("PIN", pin).encode(),
        RECONCILE: workflow.replace("PIN", pin).encode(),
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


def _same_file(directory, name, fd):
    current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    return os.path.samestat(current, os.fstat(fd))


def _remove_created(directory, name, fd, expected=None):
    # Only private staging names may contain partial writes. Keep edited outputs.
    try:
        if expected is not None and (
            os.pread(fd, len(expected) + 1, 0) != expected or os.fstat(fd).st_nlink != 1
        ):
            return
        if _same_file(directory, name, fd):
            os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        return


def _install(repo, files, templates):
    # Keep parents and created inodes open through rollback, even across renames.
    staged = []
    with ExitStack() as handles, ExitStack() as rollback, ExitStack() as cleanup:
        for name, state in files.items():
            if state != "missing":
                continue
            path = Path(name)
            directory = handles.enter_context(
                _directory(repo, path.parent, create=True)
            )
            temporary = f".factorylight-{secrets.token_hex(16)}.tmp"
            fd = os.open(
                temporary,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o644,
                dir_fd=directory,
            )
            handles.callback(os.close, fd)
            cleanup.callback(_remove_created, directory, temporary, fd)
            expected = templates[name]
            with os.fdopen(fd, "wb", closefd=False) as stream:
                if stream.write(expected) != len(expected):
                    raise OSError(f"short write: {name}")
            staged.append((name, directory, temporary, fd))

        for name, directory, temporary, fd in staged:
            expected = templates[name]
            if not _same_file(directory, temporary, fd) or (
                os.pread(fd, len(expected) + 1, 0) != expected
            ):
                raise OSError(f"staged file mismatch: {name}")
            final = Path(name).name
            os.link(
                temporary,
                final,
                src_dir_fd=directory,
                dst_dir_fd=directory,
                follow_symlinks=False,
            )
            rollback.callback(_remove_created, directory, final, fd, expected)
            if not _same_file(directory, final, fd):
                raise OSError(f"installed file mismatch: {name}")
            files[name] = "created"
        cleanup.close()
        rollback.pop_all()


def _reviewed_workflow(path, data, native):
    if data is None or len(data) > 1_048_576:
        return False
    digest = hashlib.sha256(data).hexdigest()
    if native is None:
        return digest in _READ_ONLY or not _COMPETING.search(data)
    return (
        native.get(path) == digest
        and not _COMPETING.search(data)
        and not re.search(rb"(?:statuses|checks)[\"']?\s*:\s*[\"']?write\b", data, re.I)
    )


def _other_workflows(repo, native=None):
    parent = Path(VERIFY).parent
    try:
        with _directory(repo, parent) as directory:
            names = os.listdir(directory)
    except FileNotFoundError:
        return [], sorted(native or {})
    workflows = []
    possible = []
    for name in sorted(names):
        path = parent / name
        if str(path) in (VERIFY, RECONCILE) or path.suffix.lower() not in (
            ".yml",
            ".yaml",
        ):
            continue
        workflows.append(str(path))
        if not _reviewed_workflow(str(path), _read(repo, path), native):
            possible.append(str(path))
    return workflows, sorted(set(possible) | (set(native or {}) - set(workflows)))


def _profile(repo):
    error = profile_error(lambda path: _read(repo, Path(path), acceptance=True))
    return error or "parsed locally, acceptance not executed"


def profile_error(read):
    """Validate the same protected profile and cases locally or at a pinned Git ref."""
    from .harness.config import Profile
    from .harness.requirements import unique_object

    def invalid_constant(_):
        raise ValueError("Not a JSON constant")

    raw = read(".factory/ci.toml")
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
    fixture = read(".factory/" + data.cases)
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
    return None


def onboard_ci(
    repo: Path,
    pin: str | None,
    base: str,
    controller: bool,
    write: bool,
    check: bool,
    *,
    automerge: bool = False,
):
    if automerge and controller:
        raise ValueError("Choose either --automerge or --controller")
    if write and check:
        raise ValueError("Choose either --write or --check")
    if automerge and pin is None:
        raise ValueError("--automerge requires a reviewed --factorylight-sha")
    if write and pin is None:
        raise ValueError(
            "Confirm a reviewed FactoryLight commit with --factorylight-sha before writing"
        )
    head = revision(repo, offline=True)
    renderer = render_actions if automerge else render
    templates = (
        renderer(pin, base)
        if pin is not None
        else _templates("<REVIEWED_FACTORYLIGHT_SHA>", base)
    )
    if not (controller or automerge):
        templates = {VERIFY: templates[VERIFY]}
    profile = _profile(repo)
    native = {} if automerge else None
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
            if automerge:
                from .actions_policy import parse_policy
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
                if automerge:
                    native = policy.native_workflows
                    rollout["repository_id"] = policy.repository_id
    workflows, ambiguous = _other_workflows(repo, native)
    if write:
        conflicts = [name for name, state in files.items() if state == "conflict"]
        if ambiguous or conflicts:
            raise ValueError(
                f"Review conflicting or ambiguous files before writing: {ambiguous + conflicts}"
            )
        if (
            not (controller or automerge)
            and files[VERIFY] == "missing"
            and (
                _read(repo, Path(POLICY)) is not None
                or _read(repo, Path(RECONCILE)) is not None
            )
        ):
            raise ValueError(
                "Check the existing installation with --controller or --automerge before restoring verification"
            )
        if rollout.get("mode") == "merge" and "missing" in files.values():
            raise ValueError("Restore report mode before installing missing workflows")
        _install(repo, files, templates)
    if files.get(POLICY) == "created":
        rollout = {"mode": "report", "workflow_id": 0, "ownership_confirmed": False}
        if automerge:
            rollout["repository_id"] = 0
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
        **({"automerge": True} if automerge else {}),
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
                else {
                    "controller_permissions": "github.token: read in report, contents and statuses write only in merge",
                    "repository_variable": "FACTORYLIGHT_MODE defaults to report. Set merge only after review.",
                }
                if automerge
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
        "next_step": (
            'Provide an independent data-only .factory/ci.toml with a digest-pinned Docker Official Image and local JSON cases under .factory/ (for example [{"input":1,"expected":2}]). Review numeric repository, workflow and author IDs, ownership, branch protection and report evidence before enabling merge.'
            if automerge
            else "Review the pin and trusted .factory/ci.toml. Confirm GitHub permissions, unique workflow and required check, branch protection and report evidence before merge rollout."
        ),
        **(
            {
                "diff": "".join(
                    line
                    for name, data in templates.items()
                    if files[name] == "missing"
                    for line in difflib.unified_diff(
                        [],
                        data.decode().splitlines(True),
                        fromfile="/dev/null",
                        tofile="b/" + name,
                    )
                )
            }
            if automerge and not write and not check
            else {}
        ),
        **(
            {"preview": {name: data.decode() for name, data in templates.items()}}
            if not write and not check
            else {}
        ),
    }
