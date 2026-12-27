import json

import pytest
from test_maintenance import commit, configure

from software_factory.maintenance import rules


def test_prior_misses():
    files = {
        "test_app.py": """
import pytest
@pytest.fixture
def data():
    return [1,2]

@pytest.fixture
def duplicate():
    return [1,2]

@pytest.fixture
def other():
    return [2,1]

def test_send(data, unused):
    first = deliver(data)
    second = deliver(data)
    assert first == 1

def test_gate():
    assert propose(code=2)

def test_specific():
    assert "Unknown path" in propose(code=2)

def _internal(arg, ignored):
    return arg
"""
    }
    issues, *_ = rules.analyze(files, set(), rules.Policy(version=1, suggestions=True))
    assert {key[0] for key in issues} >= {
        "SETUP_UNUSED",
        "REPEATED_SETUP",
        "HELPER_COPY",
        "PRIVATE_ARGUMENT",
        "EXIT_ONLY",
    }
    assert [k[2] for k in issues if k[0] == "HELPER_COPY"] == ["duplicate"]
    assert [k[2] for k in issues if k[0] == "EXIT_ONLY"] == ["test_gate"]


def test_all_findings(repo, factory):
    configure(repo)
    (repo / "large.py").write_text(
        "".join(
            f"def branch{i}(x):\n" + "    if x: return 1\n" * 12 for i in range(140)
        )
    )
    commit(repo)
    factory("maintenance", "assess", "--repo", repo, "--revision", "HEAD", "--json")

    def page(offset):
        return json.loads(
            factory(
                "maintenance",
                "status",
                "--repo",
                repo,
                "--offset",
                str(offset),
                "--json",
            )
        )

    first = page(0)
    assert first["total"] == 140
    assert len({f["id"] for i in range(0, 140, 20) for f in page(i)["findings"]}) == 140


def test_pinned_installer():
    policy = rules.Policy(
        version=1,
        suggestions=True,
        release=dict(
            guide="Guide.md",
            heading="## Current",
            version="2.0.0",
            archives=["demo-VERSION-offline-linux-amd64.tar.gz"],
        ),
    )
    files = {
        "Guide.md": "## Current\n`demo-1.0.0-offline-linux-arm64.tar.gz`\n## Historical\n/releases/tag/v1.0.0\n",
        "test_docs.py": 'def test_setup():\n assert "/releases/tag/v1.0.0" in current',
    }
    assert {i[0] for i in rules.analyze(files, set(), policy)[0]} == {
        "DOC_INSTALL",
        "INSTALL_PIN",
    }
    files["Guide.md"] = files["Guide.md"].replace(
        "1.0.0-offline-linux-arm64", "VERSION-offline-linux-amd64"
    )
    files["test_docs.py"] = files["test_docs.py"].replace("v1.0.0", "v2.0.0")
    assert not rules.analyze(files, set(), policy)[0]
    policy.release.version = None
    gaps = set()
    rules.analyze(files, gaps, policy)
    assert gaps == {"missing_release_metadata"}


@pytest.mark.parametrize(
    ("verdict", "severity"),
    [("changes_requested", "critical"), ("passed", "medium"), ("passed", None)],
)
def test_release_review(repo, factory, tmp_path, monkeypatch, verdict, severity):
    from software_factory import observations, updates
    from software_factory.agents.reviewer import CodexReviewer

    configure(repo)
    calls = []

    def provider(self, request, timeout):
        calls.append(request)
        from software_factory.agents.reviewer import guidance

        assert guidance(request).startswith(
            "Read-only architecture and maintenance assessment"
        )
        assert "Inspect the actual diff" not in guidance(request)
        assert "diagrams and decisions" in guidance(request)
        assert list(request.candidate) == ["processor.py"]
        return json.dumps(
            dict(
                schema_version=1,
                verdict=verdict,
                summary="review",
                findings=[]
                if severity is None
                else [
                    dict(
                        file="processor.py",
                        line=1,
                        severity=severity,
                        category="architecture",
                        evidence="run returns None",
                        impact="no output",
                        description="no processing",
                        recommendation="Check contract",
                        suggested_test="call run",
                    )
                ],
            )
        ).encode()

    monkeypatch.setattr(CodexReviewer, "review", provider)
    monkeypatch.setattr(updates, "offline", lambda: False)
    path = tmp_path / "review.toml"
    path.write_text(
        f'repository="{observations.repository_id(repo)}"\npaths=["processor.py"]\ntriggers=["release"]\nagent="codex"\nbudget=1\ntimeout=20'
    )
    path.chmod(0o600)

    def invoke(*args):
        return json.loads(
            factory(
                "maintenance",
                "release",
                "v2.0.0",
                "--repo",
                repo,
                "--revision",
                "HEAD",
                "--json",
                *args,
            )
        )

    initial = invoke()
    assert (
        "review" not in initial
        and not calls
        and initial["review_status"] == "unverified"
    )
    assessed = invoke("--review-policy", path)
    if verdict == "passed":
        expected = "unverified" if severity else "passed"
        assert assessed["review_status"] == expected
        assert ("review" in assessed) == (severity is None)
        assert invoke("--review-policy", path)["review_status"] == expected
        assert len(calls) == 1
        return
    assert assessed["review_status"] == "changes_requested"
    assert assessed["review"]["summary"] == "review"
    finding = assessed["findings"][0]
    assert finding["source"] == "reviewer" and finding["severity"] == "advisory"
    assert finding["reviewer_severity"] == "critical"
    assert invoke("--review-policy", path)["status"] == "reported" and len(calls) == 1
    (repo / "README.md").write_text("other")
    commit(repo)
    assert (
        invoke("--review-policy", path)["review_status"] == "unverified"
        and len(calls) == 1
    )


def test_old_exit_only_patterns():
    files = {
        "test_input.py": """def test_path():
    propose(DELETE, code=2)
def test_reference(pilot):
    pilot[1]('links', code=2)
def test_rejection(pilot):
    assert 'Broken link' in pilot[1]('links', code=2)
"""
    }
    issues, *_ = rules.analyze(files, set(), rules.Policy(version=1, suggestions=True))
    assert {i[2] for i in issues if i[0] == "EXIT_ONLY"} == {
        "test_path",
        "test_reference",
    }


def test_runtime_signal():
    import sqlite3

    from software_factory.maintenance import integrity_failure, schedule

    with sqlite3.connect(":memory:") as db:
        evidence = dict(
            decision="failed",
            lost={"id": "skipped"},
            affected={"skipped": 1},
            check="unit",
            attempt=1,
            candidate_sha256="abc",
            base_commit="def",
            run_id="run",
        )
        for i in (1, 2):
            evidence["attempt"] = i
            integrity_failure(
                db,
                {"maintenance_selection": ["target", "policy"]},
                {"test_integrity": evidence},
            )
        (row,) = schedule.summary(db, "target")["findings"]
        assert row["source"] == "runtime" and row["severity"] == "critical"
        assert schedule.summary(db, "another")["total"] == 0


def test_ambiguous_move(repo):
    import pytest

    from software_factory.maintenance.links import plan_for

    (repo / "old.md").write_text("intro")
    commit(repo)
    (repo / "old.md").rename(repo / "new.md")
    (repo / "another.md").write_text("intro")
    head = commit(repo)
    with pytest.raises(ValueError, match="one exact tracked move"):
        plan_for(
            repo,
            'operation="repair_link"\nrepository="test"\npath="Guide.md"\nbranch="main"\nlimit=1',
            "test",
            dict(rule="DOC_LINK", symbol="old.md", path="Guide.md", revision=head),
        )


def test_before_after_pr_trigger():
    from pathlib import Path

    workflow = (
        Path(__file__).parents[1] / ".github/workflows/maintenance.yml"
    ).read_text()
    assert "  pull_request:" in workflow and "pull_request_target:" not in workflow
    assert "opened, reopened, synchronize" in workflow
    assert "runs-on: ubuntu-24.04" in workflow and "secrets." not in workflow
    assert 'test "$(git rev-parse HEAD)" = "$BASE_SHA"' in workflow
    assert 'test "$(git rev-parse FETCH_HEAD)" = "$HEAD_SHA"' in workflow
    assert "ref: ${{ github.event.pull_request.base.sha }}" in workflow
    assert "persist-credentials: false" in workflow and "contents: read" in workflow
    assert 'git fetch --no-tags origin "refs/pull/$NUMBER/head"' in workflow
    assert 'maintenance check --base "$BASE_SHA" --head "$HEAD_SHA"' in workflow


def test_maintenance_gate_summary_and_exit(repo, tmp_path):
    import os
    import subprocess
    import sys
    import textwrap
    from pathlib import Path

    workflow = (
        Path(__file__).parents[1] / ".github/workflows/maintenance.yml"
    ).read_text()
    gate = workflow.split('test "$(git rev-parse FETCH_HEAD)" = "$HEAD_SHA"\n')[1]
    script = textwrap.dedent(gate.split("      - name:")[0])
    configure(repo)
    base = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True
    ).strip()
    (repo / rules.CONFIG).write_text("version=1\n")
    proposed = commit(repo)
    (repo / "processor.py").write_text("def run(limit=2): pass\n")
    failed = commit(repo)
    # The isolated self image imports /app/src without installing entry points.
    assert script.count(".venv/bin/factory maintenance check") == 1
    script = script.replace(
        ".venv/bin/factory",
        "\"$PYTHON\" -c 'from software_factory.cli import app; app()'",
    )
    for head, expected in [(proposed, 0), (failed, 1), ("f" * 40, 2)]:
        result = subprocess.run(
            ["bash", "-e", "-c", script],
            cwd=repo,
            env=dict(
                os.environ,
                BASE_SHA=base,
                HEAD_SHA=head,
                PYTHON=sys.executable,
                TMPDIR=str(tmp_path),
                FACTORY_OFFLINE="1",
                FACTORY_UPDATE_CHECK="0",
            ),
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected, result
        assert "Guide.md" not in result.stdout
        if expected != 2:
            assert "Policy changed: True" in result.stdout
            assert "Base enforcement: ['DOC_DEFAULT']" in result.stdout
    assert 'export FACTORY_HOME="$(mktemp -d)"' not in workflow


def test_secondary_setup_and_retained_behavior():
    shared = "def save(repo):\n    stage(repo)\n    commit(repo)\n"
    files = {
        "test_a.py": shared + "    return revision(repo)\n",
        "test_b.py": shared
        + """
@pytest.fixture
def existing():
    return submit(1)

def test_more(existing):
    assert submit(2)

def test_consumes(existing):
    assert existing != submit(2)
""",
    }
    issues, *_ = rules.analyze(files, set(), rules.Policy(version=1, suggestions=True))
    assert ("SHARED_SETUP", "test_b.py", "save") in issues
    assert [k[2] for k in issues if k[0] == "REPEATED_SETUP"] == ["test_more.existing"]


def test_managed_review_scopes_architecture():
    from software_factory.execution.review import _architecture

    paths = {"selected.py", "decision.md", "diagram.md"}
    sources = ["private.py", "selected.py"]
    rows = [
        dict(source=source, module=module, line=1)
        for source, module in zip(
            sources, ["UNRELATED_SENTINEL", "approved"], strict=True
        )
    ]
    doc = dict(
        version=3,
        architecture=dict(
            affected=sources,
            decisions=["decision.md"],
            diagrams=["diagram.md"],
            relationships=[
                dict(source=r["source"], before=[r], after=[r]) for r in rows
            ],
            imports=rows,
        ),
        findings=[
            dict(
                rule="ARCH_IMPORT",
                path=r["source"],
                symbol=r["module"],
                line=1,
                change="present",
            )
            for r in rows
        ],
    )
    summary = _architecture(doc, paths)
    assert "UNRELATED_SENTINEL" not in json.dumps(summary)
    assert summary["relationships"] == doc["architecture"]["relationships"][1:]
    assert summary["imports"] == rows[1:]
    assert summary["findings"] == doc["findings"][1:]
    assert summary["affected"] == ["selected.py"]
    assert len(doc["architecture"]["relationships"]) == 2


@pytest.mark.parametrize("change", ["pre_existing", "resolved"])
def test_managed_review_scopes_shared_diagram(change, tmp_path, monkeypatch):
    from software_factory.execution.review import _architecture

    files = {"private.py": "import hidden\n", "diagram.md": "# Guide"}
    config = rules.Policy(
        version=1,
        boundaries=[
            dict(
                source="private.py",
                decision="decision.md",
                sha256="0" * 64,
                diagram="diagram.md",
                component="PrivateSource",
                relationships={"hidden": "HiddenTarget"},
            )
        ],
    )

    def snapshot(_, revision, policy):
        if revision == "head" and change == "resolved":
            return {**files, "private.py": "pass\n"}, set(), []
        return files, set(), []

    monkeypatch.setattr(rules, "snapshot", snapshot)
    monkeypatch.setattr(rules, "git", lambda *_: b"private.py\0")
    doc = rules.evaluate(tmp_path, "repo", "base", "head", config, "digest", 3)
    findings = [f for f in doc["findings"] if f["change"] == change]
    assert {f["rule"] for f in findings if f["path"] == "diagram.md"} == {
        "ARCH_DIAGRAM",
        "ARCH_RATIONALE",
    }
    summary = _architecture(doc, {"diagram.md"})
    assert summary["relationships"] == summary["imports"] == summary["findings"] == []
    assert "PrivateSource" not in json.dumps(summary)
    assert "HiddenTarget" not in json.dumps(summary)
    selected = _architecture(doc, set(files))
    assert {f["rule"] for f in selected["findings"] if f["change"] == change} == {
        "ARCH_DIAGRAM",
        "ARCH_RATIONALE",
    }
    rows = doc["architecture"]["relationships"]
    rows.append(dict(rows[0], source="other.py"))
    assert not _architecture(doc, set(files))["findings"]


@pytest.mark.parametrize("version", [2, 3])
def test_managed_review_serialized_scope(version, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from software_factory.execution import review

    selected = {"selected.py": "import approved\n", "shared.md": "Changed decision"}
    files = {
        **selected,
        "PRIVATE_SOURCE.py": "import hidden\n",
        "PRIVATE_DIAGRAM.md": "Diagram",
        "PRIVATE_DECISION.md": "Decision",
    }
    config = rules.Policy(
        version=1,
        boundaries=[
            dict(
                source="selected.py",
                decision=decision,
                sha256="0" * 64,
                diagram="PRIVATE_DIAGRAM.md",
                component="Selected",
                relationships={"approved": "Approved"},
            )
            for decision in ("shared.md", "PRIVATE_DECISION.md")
        ]
        + [
            dict(
                source="PRIVATE_SOURCE.py",
                decision="shared.md",
                sha256="0" * 64,
                forbidden=["hidden"],
            )
        ],
    )
    monkeypatch.setattr(rules, "snapshot", lambda *_: (files, set(), []))
    doc = rules.evaluate(tmp_path, "repo", None, "head", config, "digest", version)
    assert any(
        f["path"] == "shared.md" and f["symbol"] == "PRIVATE_SOURCE.py"
        for f in doc["findings"]
    )
    if version == 3:
        rows = doc["architecture"]["relationships"]
        assert rows[1]["decision"] == "PRIVATE_DECISION.md"
        assert rows[0]["diagram"] == "PRIVATE_DIAGRAM.md"
    # A mapped guide can also name a document outside the review context.
    doc["guides"] = ["shared.md", "PRIVATE_GUIDE.md"]
    saved = json.dumps(doc)
    run = SimpleNamespace(
        path=tmp_path,
        report=dict(base_commit="base", attempts=[{}], patch_sha256="patch"),
    )
    manifest = dict(
        original=dict(status="passed", maintenance=doc),
        harness={},
        repo=str(tmp_path),
        base_commit="base",
        candidate_sha256="candidate",
        attempt=1,
        artifacts={"change.patch": "patch", "attempts/001/verification.json": "proof"},
    )
    monkeypatch.setattr(
        review.replay, "recorded_manifest", lambda _, **kwargs: manifest
    )
    monkeypatch.setattr(review.Task, "load", lambda _: None)
    monkeypatch.setattr(review.workspace, "snapshot", lambda *_: None)
    monkeypatch.setattr(review.workspace, "context", lambda *_: selected)
    monkeypatch.setattr(review.replay, "apply_checked", lambda *_: None)
    monkeypatch.setattr(
        review.replay,
        "read_checked",
        lambda _, digest: (
            b'{"design_proposal":"proposal"}' if digest == "proof" else b"diff"
        ),
    )
    request = review.prepare(run, standalone=True)
    payload = request.model_dump_json()
    assert json.dumps(doc) == saved
    assert "PRIVATE_" not in payload
    verification = json.loads(payload)["verification"]
    assert verification["maintenance"]["guides"] == ["shared.md"]
    assert verification["untrusted_design_proposal"] == "proposal"
    projection = verification["architecture"]
    assert projection["decisions"] == ["shared.md"]
    assert [f["symbol"] for f in projection["findings"]] == ["selected.py"]
    if version == 3:
        rows = projection["relationships"]
        assert rows[0]["decision"] == "shared.md"
        assert rows[0]["after"] == [{"module": "approved", "line": 1}]
    else:
        assert "relationships" not in projection


def test_legacy_maintenance_projection(repo):
    from software_factory.maintenance import candidate
    from software_factory.workspace import git

    configure(repo)
    (repo / ".factory/maintenance.toml").write_text("version=1\nsuggestions=true\n")
    base = commit(repo)
    (repo / "test_unused.py").write_text("def test_one(unused): pass\n")
    git(repo, "add", ".")
    digest = rules.policy(repo, base)[1]
    old = candidate(repo, base, ["a", digest], {"status": "passed"}, version=1)
    prior = candidate(repo, base, ["a", digest], {"status": "passed"}, version=2)
    new = candidate(repo, base, ["a", digest], {"status": "passed"})
    assert old["version"] == 1 and not old["findings"]
    assert prior["version"] == 2 and prior["findings"][0]["rule"] == "SETUP_UNUSED"
    assert "interfaces" not in prior and "architecture" not in prior
    assert new["version"] == 3 and new["findings"] == prior["findings"]
    assert new["architecture"]["conformance"] == "unverified"


def test_non_python_change_keeps_base_review_paths(repo):
    from software_factory.maintenance import inspect_revision

    configure(repo)
    policy = repo / rules.CONFIG
    policy.write_text('version=1\n[review_paths]\n"ops"="guide.md"\n')
    (repo / "guide.md").write_text("Test deployment procedure")
    (repo / "ops").mkdir()
    script = repo / "ops/action.yml"
    script.write_text("name: before")
    base = commit(repo)
    script.write_text("name: after")
    policy.write_text("version=1\n")
    head = commit(repo)
    result = inspect_revision(repo, head, base)
    assert result["policy_changed"] and result["documentation"] == "unverified"
    assert result["path_reviews"] == [
        dict(
            source="ops",
            guide="guide.md",
            paths=["ops/action.yml"],
            total=1,
            status="unverified",
            reason="review_behavior_and_trust",
        )
    ]
    assert not inspect_revision(repo, head)["path_reviews"]


def test_architecture_reassessment(repo):
    from hashlib import sha256

    from software_factory.maintenance import inspect_revision
    from software_factory.maintenance.architecture import SECTIONS

    configure(repo)
    text = "".join("## " + s + "\nScoped evidence\n" for s in SECTIONS)
    decision = repo / "decision.md"
    decision.write_text(text)
    (repo / rules.CONFIG).write_text(f"""version=1
enforce=["ARCH_IMPORT","ARCH_DESIGN"]
[[boundaries]]
source="processor.py"
decision="decision.md"
sha256="{sha256(text.encode()).hexdigest()}"
forbidden=["vendor.agent"]
""")
    base = commit(repo)
    assert (
        inspect_revision(repo, base)["architecture"]["conformance"]
        == "static_checks_passed"
    )
    (repo / "processor.py").write_text("from vendor import agent as shadow\n")
    decision.write_text("An attractive diagram")
    head = commit(repo)
    for target in (None, base):
        result = inspect_revision(repo, head, target)
        assert result["status"] == "failed"
        assert {i["rule"] for i in result["findings"]} == {"ARCH_IMPORT", "ARCH_DESIGN"}
        assert result["architecture"]["conformance"] == "contradiction"
    (repo / "processor.py").write_text("import vendor.agent_extra\n")
    decision.write_text(text)
    assert inspect_revision(repo, commit(repo), head)["status"] == "reported"


def test_no_missing_enforced_metadata():
    for rule, gap in (
        ("DOC_INSTALL", "missing_release_metadata"),
        ("ARCH_IMPORT", "missing_architecture_policy"),
    ):
        gaps = set()
        rules.analyze({}, gaps, rules.Policy(version=1, enforce=[rule]))
        assert gap in gaps


def test_scheduled_revocation(repo, tmp_path, monkeypatch):
    from test_maintenance import grant

    from software_factory import observations
    from software_factory.agents.reviewer import CodexReviewer
    from software_factory.maintenance import schedule
    from software_factory.workspace import revision

    p = grant()
    p.checkout = observations.repository_id(repo)
    p.maintenance_sha256 = configure(repo)
    sha = revision(repo)
    p.execute = False
    path = tmp_path / "grant.toml"
    path.write_text(
        f'repository="{p.checkout}"\npaths=["processor.py"]\ntriggers=["scheduled"]\nagent="codex"\nbudget=1\ntimeout=20'
    )
    path.chmod(0o600)
    p.maintenance_review = str(path)
    ids = set()
    calls = []
    monkeypatch.setattr(schedule, "history", lambda _: (sha, ids.copy()))
    monkeypatch.setattr(CodexReviewer, "review", lambda *_: calls.append(1))
    assert schedule.poll(repo, p, sha) == "below_threshold"
    ids.update(map(str, range(20)))
    assert schedule.poll(repo, p, sha, valid=lambda: False) == "completed"
    with schedule.connect(observations.home()) as db:
        assert (
            schedule.summary(db, p.checkout)["latest_automatic"]["review_status"]
            == "unverified"
        )
        assert db.execute("SELECT count(*) FROM maintenance_reviews").fetchone()[0] == 0
    assert not calls


def test_change_install_version():
    release = rules.signals.Release(
        guide="g.md", heading="## Install", archives=["demo.tar.gz"], version="2.0.0"
    )

    def evaluate(v):
        files = {"g.md": "## Install\ndemo.tar.gz /releases/tag/v" + v}
        hits = rules.analyze(files, set(), rules.Policy(version=1, release=release))[0]
        return next(iter(hits.values()))["after"]

    assert evaluate("1.0.0") != evaluate("1.1.0")


def test_duplicate_edge_is_worse(repo):
    from hashlib import sha256

    from software_factory.maintenance import inspect_revision
    from software_factory.maintenance.architecture import SECTIONS

    configure(repo)
    text = "".join("## " + s + "\nReview implementation\n" for s in SECTIONS)
    (repo / "decision.md").write_text(text)
    (repo / rules.CONFIG).write_text(f"""version=1
enforce=["ARCH_IMPORT"]
[[boundaries]]
source="processor.py"
decision="decision.md"
sha256="{sha256(text.encode()).hexdigest()}"
forbidden=["vendor.agent"]
""")
    source = repo / "processor.py"
    source.write_text("import vendor.agent\n")
    base = commit(repo)
    source.write_text(source.read_text() + "import vendor.agent as other\n")
    result = inspect_revision(repo, commit(repo), base)
    assert (
        result["status"] == "failed" and result["findings"][0]["change"] == "worsened"
    )


def test_cleanup_cannot_rewrite_boundary(repo):
    import pytest

    from software_factory.maintenance.operations import Plan, derive

    configure(repo)
    (repo / "adr.md").write_text("[guide](old.md)")
    (repo / rules.CONFIG).write_text(f"""version=1
[[boundaries]]
source="processor.py"
decision="adr.md"
sha256="{"a" * 64}"
forbidden=["vendor.agent"]
""")
    base = commit(repo)
    plan = Plan(
        branch="main",
        path="adr.md",
        operation="guide",
        links={"old.md": "new.md"},
        reason="moved",
        risk="navigation",
        preserve="meaning",
    )
    with pytest.raises(ValueError, match="separate reviewed architecture"):
        derive(repo, base, plan)


def test_inspect_saved_integrity(repo, factory):
    import json

    from software_factory import observations
    from software_factory.artifacts import connect
    from software_factory.maintenance import integrity_failure

    owner = observations.repository_id(repo)
    with connect(observations.home()) as db:
        integrity_failure(
            db,
            {"maintenance_selection": [owner, "policy"]},
            {
                "test_integrity": dict(
                    decision="failed",
                    lost={"id": "skipped"},
                    affected={"skipped": 1},
                    check="unit",
                    attempt=1,
                    candidate_sha256="abc",
                    base_commit="def",
                    run_id="run",
                )
            },
        )
    args = ["maintenance", "status", "--repo", repo, "--json"]
    key = json.loads(factory(*args))["recent_scans"][0]["id"]
    assert json.loads(factory(*args, "--scan", key))["reason"] == ["lost_passing_tests"]
    assert "TEST_LOST" in factory(*args[:-1], "--scan", key)
