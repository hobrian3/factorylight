"""Synthetic REST records. No blobs, PR checkout or GitHub access."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from software_factory.downstream_policy import Hold, changes, parse_policy

BASE, HEAD, OLD, NEW, A, B = (c * 40 for c in "abcdef")
COMPARE = f"compare/{BASE}...{HEAD}"
RAW = f'''version = 1
mode = "report"
base = "main"
factorylight_sha = "{A}"
auto_paths = ["docs/**/*.md", "README.md"]
manual_paths = ["docs/**/held.md"]
hold_labels = ["do-not-merge"]
max_files = 2
max_changed_lines = 4
'''.encode()
POLICY = parse_policy(RAW)


def test_self_policy_is_report_only_and_excludes_protected_or_mixed_changes():
    root = Path(__file__).parents[1]
    policy = parse_policy((root / ".factory/merge.toml").read_bytes())
    assert policy.mode == "report" and policy.base == "main"
    assert not policy.workflow_id and not policy.ownership_confirmed
    assert policy.max_files == 1 and policy.max_changed_lines == 6
    assert policy.auto_paths == ["docs/README.md", "examples/README.md"]
    for path in policy.auto_paths:
        files = [file(path)]
        changes(policy, files, BASE, HEAD, api(files).pop)
    for path in (
        "docs/architecture.md",
        "docs/reference.md",
        "src/software_factory/downstream.py",
        "examples/events/processor.py",
        ".factory/ci.toml",
        ".github/workflows/ci.yml",
        "scripts/installer.py",
        "tests/test_replay.py",
        "unknown.md",
    ):
        for files in ([file(path)], [file("docs/README.md"), file(path)]):
            with pytest.raises(Hold) as blocked:
                changes(policy, files, BASE, HEAD, pytest.fail)
            assert blocked.value.outcome == "human_review"


def test_self_adoption_stages_only_the_pinned_read_only_caller(repo, factory):
    from software_factory.downstream_onboard import POLICY, RECONCILE, VERIFY

    root = Path(__file__).parents[1]
    for path in (POLICY, ".factory/ci.toml", ".factory/integrity.json"):
        (repo / path).parent.mkdir(exist_ok=True)
        (repo / path).write_bytes((root / path).read_bytes())
    workflows = (repo / VERIFY).parent
    workflows.mkdir(parents=True)
    for workflow in (root / workflows.relative_to(repo)).iterdir():
        if workflow.name != Path(VERIFY).name:
            (workflows / workflow.name).write_bytes(workflow.read_bytes())
    args = (
        "onboard",
        "--repo",
        repo,
        "--github-ci",
        "--base",
        "main",
        "--factorylight-sha",
        "1f3f2636f5f88925c73e2a7e299c860ba6990323",
    )
    preview = json.loads(factory(*args))
    assert not preview["possible_ambiguous_workflows"]
    assert preview["files"] == {VERIFY: "missing"}
    factory(*args, "--write", code=2)
    assert not (repo / VERIFY).exists()
    (repo / VERIFY).write_text(preview["preview"][VERIFY])
    assert json.loads(factory(*args, "--check"))["local_ok"]
    assert not (repo / RECONCILE).exists()
    assert (repo / POLICY).read_bytes() == (root / POLICY).read_bytes()


def test_defaults():
    assert POLICY.workflow_id == 0 and POLICY.actions_app_id == 15368
    assert POLICY.check_name == "verify / FactoryLight acceptance"
    assert POLICY.reserved_prs == [] and POLICY.ownership_confirmed is False
    assert (
        parse_policy(
            RAW.replace(b"report", b"merge")
            + b"workflow_id = 7\nreserved_prs = [8]\nownership_confirmed = true"
        ).workflow_id
        == 7
    )


@pytest.mark.parametrize(
    "old,new",
    [
        (b"version = 1", b"version = true"),
        (b"version = 1", b"version = 2"),
        (b"report", b"auto"),
        (b"main", b"../main"),
        (A.encode(), b"v1"),
        (b"max_files = 2", b"max_files = 301"),
        (b"max_files = 2", b"max_files = 0"),
        (b"max_changed_lines = 4", b"max_changed_lines = 1.0"),
        (b"max_changed_lines = 4", b"max_changed_lines = 10001"),
        (b"hold_labels", b"labels"),
        (b"do-not-merge", b""),
        (b"docs/**/*.md", b"/absolute"),
        (b"docs/**/*.md", b"docs/***.md"),
        (b"docs/**/*.md", b"docs/../x"),
        (b"docs/**/*.md", b"!secret"),
        (b"docs/**/*.md", b"docs//*.md"),
        (b"docs/**/*.md", b"[bad]"),
        (b"manual_paths", b"unknown"),
        (b"auto_paths", b"manual_paths"),
    ],
)
def test_strict_policy(old, new):
    with pytest.raises(ValueError):
        parse_policy(RAW.replace(old, new))


@pytest.mark.parametrize(
    "extra",
    [
        b"workflow_id = -1",
        b"actions_app_id = 0",
        b"reserved_prs = [true]",
        b"ownership_confirmed = 1",
        b'check_name = " "',
        b'check_name = "not the pinned job"',
        b"ignore = 1",
        b"\xff",
    ],
)
def test_invalid_options(extra):
    with pytest.raises(ValueError):
        parse_policy(RAW + extra)


def file(path="docs/page.md", **kwargs):
    return (
        dict(
            filename=path,
            status="modified",
            additions=1,
            deletions=1,
            changes=2,
            sha=NEW,
            patch="@@ -1 +1 @@\n-old\n+new",
        )
        | kwargs
    )


def tree(sha):
    return f"git/trees/{sha}?recursive=1"


def api(files):
    replies = {
        COMPARE: dict(
            status="ahead",
            base_commit=dict(sha=BASE),
            merge_base_commit=dict(sha=BASE),
            commits=[dict(sha=HEAD)],
            files=deepcopy(files),
        )
    }
    for commit, root, blob in ((BASE, A, OLD), (HEAD, B, NEW)):
        replies[f"git/commits/{commit}"] = dict(sha=commit, tree=dict(sha=root))
        entries = [
            dict(type="blob", mode="100644", path=f["filename"], sha=blob)
            for f in files
        ]
        replies[tree(root)] = dict(sha=root, truncated=False, tree=entries)
    return replies


@pytest.mark.parametrize("path", ["README.md", "docs/page.md", "docs/a/b/page.md"])
def test_anchored_recursive_globs_and_exact_caps(path):
    files = [
        file(path),
        file(
            "docs/other.md",
            patch="@@ -1,2 +1,2 @@ heading\n intro\n-old\n+new\n\\ No newline at end of file",
        ),
    ]
    replies = api(files)
    replies[COMPARE]["files"].reverse()
    for root, subtree in ((A, OLD), (B, NEW)):
        replies[tree(root)]["tree"].append(
            dict(type="tree", mode="040000", path="docs", sha=subtree)
        )
    assert changes(POLICY, files, BASE, HEAD, replies.pop) is None
    assert not replies


@pytest.mark.parametrize(
    "path",
    [
        "docs/held.md",
        "docs/a/held.md",
        "DOCS/page.md",
        "docs/page.MD",
        "sub/docs/page.md",
        "sub/README.md",
        "docs/a/page.md.txt",
        "docs/../page.md",
    ],
)
def test_deny_mixed(path):
    with pytest.raises(Hold) as exc:
        changes(POLICY, [file(), file(path)], BASE, HEAD, pytest.fail)
    assert exc.value.outcome == "human_review" and path in exc.value.reason


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/verify.yml",
        ".gitlab-ci.yml",
        "src/Jenkinsfile",
        "azure-pipelines.yml",
        "docs/CODEOWNERS",
        "a/.factory/config.toml",
        "AGENTS.md",
        "scripts/run.py",
        "migrations/add.sql",
        "buildspec.yml",
        "appveyor.yml",
        "auth/README.md",
        "docs/architecture.md",
        "src/merge_authorization.py",
        "src/authorization.py",
        "src/downstream_proof.py",
        "src/evidence.py",
        "src/harness/integrity.py",
        "src/review.py",
        "src/sandbox.py",
        "src/isolation.py",
        "src/installer.py",
        "src/distribution.py",
        "src/merge.py",
        "bin/install",
        "src/registry.py",
        "config/permissions.toml",
        "tests/x.py",
        "docs/a.test.ts",
        "lib/conftest.py",
        "src/test_calc.py",
        "src/pytest.ini",
        "a/.env.local",
        "src/server.PEM",
        "id_ed25519",
        "config/credentials.json",
        "keys/abc",
        "pyproject.toml",
        "packages/ui/package.json",
        "app/requirements-dev.txt",
        "pnpm-lock.yaml",
        "uv.lock",
        "Cargo.toml",
        "go.mod",
        "pom.xml",
        "lib/build.gradle",
        "Makefile",
        "Dockerfile.prod",
        "deploy/prod.yaml",
        "charts/service.yaml",
        "main.tf",
        "infra/app.py",
        "src/x.sh",
    ],
)
def test_builtin_denials(path):
    with pytest.raises(Hold) as exc:
        changes(
            POLICY.model_copy(update={"auto_paths": ["**"]}),
            [file(path)],
            BASE,
            HEAD,
            pytest.fail,
        )
    assert path in exc.value.reason


@pytest.mark.parametrize(
    "files",
    [
        [],
        [file(), file()],
        [file(), file("docs/y.md"), file("docs/z.md")],
        [file(status="added")],
        [file(status="removed")],
        [file(status="renamed", previous_filename="tests/x.py")],
        [file(previous_filename="docs/old.md")],
        [file("tests/x.py", previous_filename="docs/x.md")],
        [file(sha=None)],
        [file(patch=None)],
        [file(binary=True)],
        [file(truncated=True)],
        [file(patch="Binary files differ")],
        [file(patch="@@ -1 +1 @@\n-old\n+\0")],
        [file(patch="@@ -1 +1 @@\n-old")],
        [file(patch="@@ -1,2 +1,2 @@\n-old\n+new")],
        [file(additions=True)],
        [file(changes=1)],
        [file(changes=0, additions=0, deletions=0, patch="")],
        [
            file(),
            file(
                "README.md",
                changes=3,
                additions=2,
                patch="@@ -1 +1,2 @@\n-old\n+new\n+more",
            ),
        ],
    ],
)
def test_deny_before_further_queries(files):
    with pytest.raises(Hold):
        changes(POLICY, files, BASE, HEAD, pytest.fail)


def test_hostile_path_not_reflected():
    with pytest.raises(Hold) as exc:
        changes(POLICY, [file("docs/x\n::error::%0A")], BASE, HEAD, pytest.fail)
    assert exc.value.reason.endswith("docs/x___error___0A")


@pytest.mark.parametrize(
    "route,delta",
    [
        (COMPARE, dict(files=[])),
        (COMPARE, dict(truncated=True)),
        (COMPARE, dict(files=[file("README.md")])),
        (COMPARE, dict(files=[file(patch="@@ -1 +1 @@\n-old\n+other")])),
        (COMPARE, dict(status="diverged")),
        (COMPARE, dict(base_commit={"sha": HEAD})),
        (COMPARE, dict(merge_base_commit={})),
        (COMPARE, dict(commits=[dict(sha=BASE)])),
        (f"git/commits/{BASE}", dict(sha=HEAD)),
        (f"git/commits/{HEAD}", dict(tree={"sha": "../x"})),
        (tree(A), dict(truncated=True)),
        (tree(B), dict(sha=A)),
        (tree(B), dict(tree=[])),
    ],
)
def test_bindings(route, delta):
    files = [file()]
    replies = api(files)
    replies[route].update(delta)
    with pytest.raises(Hold):
        changes(POLICY, files, BASE, HEAD, replies.__getitem__)


@pytest.mark.parametrize(
    "root,delta",
    [
        (A, dict(mode="100755")),
        (B, dict(mode="100755")),
        (A, dict(mode="120000")),
        (B, dict(type="commit", mode="160000")),
        (A, dict(sha=NEW)),
        (B, dict(sha=OLD)),
    ],
)
def test_bound_modes(root, delta):
    files = [file()]
    replies = api(files)
    replies[tree(root)]["tree"][0].update(delta)
    with pytest.raises(Hold):
        changes(POLICY, files, BASE, HEAD, replies.__getitem__)


def test_omitted_change_even_if_pr_and_comparison_agree():
    files = [file()]
    replies = api(files)
    replies[tree(B)]["tree"].append(
        dict(type="blob", mode="100644", path="CODEOWNERS", sha=NEW)
    )
    with pytest.raises(Hold, match="CODEOWNERS"):
        changes(POLICY, files, BASE, HEAD, replies.__getitem__)
