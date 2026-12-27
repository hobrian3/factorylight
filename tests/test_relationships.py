"""Compare local Git objects. Never import the sample application."""

from hashlib import sha256

import pytest
from test_maintenance import commit

from software_factory.maintenance import architecture, rules

DECISION = "".join(f"## {s}\nScoped evidence.\n" for s in architecture.SECTIONS)
USES = 'Runner["Run"] -->|records| Store["Storage"]'
WHY = "Runner -> Store: Persist verified results for replay."
REMOVED = "Runner -/-> Store: Offline replay reads the local event log."
IMPORT = "raise AssertionError('never run')\nfrom .store import Writer as W\n"


def diagram(edge="", reason=""):
    return f"```mermaid\nflowchart TD\nRunner --> Log\n{edge}\n```\n{reason}\n"


def record(repo, source, guide):
    (repo / "runner.py").write_text(source)
    (repo / "architecture.md").write_text(guide)
    return commit(repo)


@pytest.fixture
def project(repo):
    (repo / "decision.md").write_text(DECISION)
    policy = repo / rules.CONFIG
    policy.parent.mkdir(exist_ok=True)
    policy.write_text(f'''version=1
enforce=["ARCH_DIAGRAM", "ARCH_RATIONALE"]
[[boundaries]]
source="runner.py"
decision="decision.md"
sha256="{sha256(DECISION.encode()).hexdigest()}"
forbidden=["external.agent"]
diagram="architecture.md"
component="Runner"
relationships={{".store"="Store", "app.store"="Store"}}
''')
    return repo


def compare(repo, base, head):
    config, _ = rules.policy(repo, base or head)
    after, gaps, _ = rules.snapshot(repo, head, config)
    before = rules.snapshot(repo, base, config)[0] if base else None
    current = rules.analyze(after, gaps, config)[0]
    report = architecture.impact(before, after, config.boundaries, current, gaps)
    assert not gaps
    assert all(item["action"] for item in current.values())
    return report, {rule for rule, _, _ in current}


def test_add_remove_and_static_consistency(project):
    base = record(project, "pass\n", diagram())
    added = record(project, IMPORT, diagram(USES, WHY))
    removed = record(project, "pass\n", diagram(reason=REMOVED))
    for start, end, change in [
        (base, added, "added"),
        (added, removed, "removed"),
        (None, added, "present"),
        (None, removed, "absent"),
    ]:
        report, issues = compare(project, start, end)
        assert not issues
        assert report["impact"] == ("relationship_change" if start else "assessment")
        assert report["decisions"] == ["decision.md"]
        assert report["diagrams"] == ["architecture.md"]
        (row,) = report["relationships"]
        assert row["change"] == change
        if change != "absent":
            assert (row["before"] or row["after"]) == [
                {"module": ".store.Writer", "line": 2}
            ]


@pytest.mark.parametrize(
    "guide,missing",
    [
        (diagram(), {"ARCH_DIAGRAM", "ARCH_RATIONALE"}),
        (diagram("Store --> Runner", WHY), {"ARCH_DIAGRAM"}),
        (diagram("Runner --> Storehouse", WHY), {"ARCH_DIAGRAM"}),
        (
            diagram(USES, "Runner -> Log: Record errors for inspection."),
            {"ARCH_RATIONALE"},
        ),
        (diagram(USES, "Runner -> Store: TODO"), {"ARCH_RATIONALE"}),
        (diagram(USES, WHY).replace("```mermaid", "```text"), {"ARCH_DIAGRAM"}),
        (diagram(USES, "```text\n" + WHY + "\n```"), {"ARCH_RATIONALE"}),
    ],
)
def test_unrelated_or_missing_evidence(project, guide, missing):
    base = record(project, "pass\n", diagram())
    head = record(project, IMPORT, guide)
    for revision in (None, base):
        assert compare(project, revision, head)[1] == missing


def test_cosmetic_removal_and_reverse_drift(project):
    base = record(project, IMPORT, diagram(USES, WHY))
    cosmetic = record(
        project,
        "pass\n",
        diagram(
            " Runner-->Store;",
            "Runner -/-> Store: PERSIST VERIFIED RESULTS FOR REPLAY!",
        ),
    )
    assert compare(project, base, cosmetic)[1] == {"ARCH_DIAGRAM", "ARCH_RATIONALE"}
    missing = record(project, "pass\n", diagram())
    assert compare(project, base, missing)[1] == {"ARCH_RATIONALE"}
    stale = record(project, "pass\n", diagram(USES, WHY))
    for start in (missing, None):
        assert compare(project, start, stale)[1] == {"ARCH_DIAGRAM", "ARCH_RATIONALE"}
    # An inherited edge and rewritten label alone cannot justify a new dependency.
    added = record(project, IMPORT, diagram("Runner --> Store", WHY + "!"))
    assert compare(project, stale, added)[1] == {"ARCH_DIAGRAM", "ARCH_RATIONALE"}


@pytest.mark.parametrize(
    "statement", ["Runner --> Store --> Log", "Runner --> Store; Store --> Log"]
)
def test_unsupported_edge_does_not_prove_removal(project, statement):
    base = record(project, IMPORT, diagram(USES, WHY))
    head = record(project, "pass\n", diagram(statement, REMOVED))
    config, digest = rules.policy(project, base)
    for start in (base, None):
        result = rules.evaluate(project, "fixture", start, head, config, digest)
        assert result["status"] == "unverified"
        assert "unsupported_diagram_edge" in result["reason"]
        assert (
            result["architecture"]["relationships"][0]["diagram_status"]
            == "update_required"
        )


def test_inline_comment_hides_rationale(project):
    base = record(project, "pass\n", diagram())
    config, digest = rules.policy(project, base)
    hidden = record(project, IMPORT, diagram(USES, f"\nNotes: <!--\n{WHY}\n-->"))
    report = rules.evaluate(project, "fixture", base, hidden, config, digest)
    assert report["status"] == "failed"
    assert [f["rule"] for f in report["findings"]] == ["ARCH_RATIONALE"]
    visible = record(project, IMPORT, diagram(USES, f"\nNotes: <!-- one -->\n{WHY}"))
    assert (
        rules.evaluate(project, "fixture", base, visible, config, digest)["status"]
        == "reported"
    )


def test_invisible_changes_do_not_explain_removal(project):
    base = record(project, IMPORT, diagram(USES, WHY))
    for reason in [
        WHY.replace(" -> ", " -/-> ") + " <!-- unchanged -->",
        "Runner -/-> Store: TODO explain later",
    ]:
        head = record(project, "pass\n", diagram(reason=reason))
        assert compare(project, base, head)[1] == {"ARCH_RATIONALE"}


def test_unchanged_group_and_unmapped_imports(project):
    base = record(project, IMPORT, diagram(USES, WHY))
    internal = record(project, IMPORT + "number = 1\n", diagram(USES, WHY))
    report, issues = compare(project, base, internal)
    assert not issues and report["impact"] == "no_update_required" and report["reason"]
    assert "trust boundaries" in report["semantic_review"]
    (project / "unmapped.py").write_text("import sys\n")
    shifted = record(
        project, "import app.store.reader, app.storehouse\n", diagram(USES, WHY)
    )
    report, issues = compare(project, base, shifted)
    assert not issues and report["impact"] == "dependency_review"
    assert report["relationships"][0]["change"] == "present"
    assert {item["module"] for item in report["imports"]} == {
        "sys",
        ".store.Writer",
        "app.store.reader",
        "app.storehouse",
    }


def test_base_stays_authoritative(project):
    base = record(project, "pass\n", diagram())
    (project / rules.CONFIG).write_text("version=1\n")
    (project / "decision.md").write_text("A newer decision")
    head = record(project, IMPORT + "from external import agent\n", diagram())
    assert compare(project, base, head)[1] == {
        "ARCH_IMPORT",
        "ARCH_DESIGN",
        "ARCH_DIAGRAM",
        "ARCH_RATIONALE",
    }


def test_relationship_lifecycle_and_replay(project):
    base = record(project, "pass\n", diagram())
    stale = record(project, IMPORT, diagram())
    inherited = record(project, IMPORT + "number = 1\n", diagram())
    fixed = record(project, IMPORT, diagram(USES, WHY))
    config, digest = rules.policy(project, base)

    for version in (1, 2):
        result = rules.evaluate(
            project, "fixture", base, stale, config, digest, version
        )
        assert not result["findings"] and "relationships" not in result.get(
            "architecture", {}
        )
    for start, end, expected in [
        (base, stale, "introduced"),
        (None, stale, "present"),
        (stale, inherited, "pre_existing"),
        (inherited, fixed, "resolved"),
    ]:
        result = rules.evaluate(project, "fixture", start, end, config, digest, 3)
        assert {f["rule"] for f in result["findings"]} == {
            "ARCH_DIAGRAM",
            "ARCH_RATIONALE",
        }
        assert {f["change"] for f in result["findings"]} == {expected}
        assert result["status"] == (
            "failed" if expected in ("introduced", "present") else "reported"
        )


def test_reject_partial_unsafe_or_empty_boundary():
    args = dict(source="runner.py", decision="d.md", sha256="a" * 64)
    mapping = dict(diagram="a.md", component="Runner", relationships={"..db": "DB"})
    architecture.Boundary(**args, **mapping)
    for invalid in (
        {},
        {"component": "Runner"},
        dict(mapping, diagram="../a.md"),
        dict(mapping, diagram="d.md"),
        dict(mapping, relationships={"db.*": "DB"}),
        dict(mapping, component="A --> B"),
    ):
        with pytest.raises(ValueError):
            architecture.Boundary(**args, **invalid)
