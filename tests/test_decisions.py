import json
from types import SimpleNamespace

import pytest

from software_factory import decisions as d
from software_factory import issue_delivery, observations, workspace
from software_factory.decision_rules import Gate, Snapshot, instant, order, verdict

CLOCK = "2026-05-01T10:00:00Z"
END = "2026-05-01T11:00:00Z"
BASE = "1" * 40
A = "a" * 40
B = "b" * 40
HASH = "c" * 64
POLICY = b"""version=1
[[gates]]
action="execute"
events={scope="operator",issue="maintainer"}
"""


def event(source, at=CLOCK, **fields):
    return dict(
        source=source,
        status="passed",
        reference=HASH,
        occurred_at=at,
        valid_until=END,
        **fields,
    )


def example():
    return dict(
        action="execute",
        binding=dict(
            repository_id=HASH,
            base=BASE,
            issue=7,
            revision=HASH,
            policy_sha256=d.digest(POLICY),
            grant_sha256=HASH,
        ),
        valid_until=END,
        events=dict(issue=event("maintainer"), scope=event("operator")),
    )


@pytest.mark.parametrize(
    "edges",
    [
        [["issue", "issue"]],
        [["scope", "issue"], ["issue", "scope"]],
        [["approval", "issue"]],
        [["scope"]],
    ],
)
def test_impossible_order(edges):
    with pytest.raises(ValueError):
        Gate(action="execute", events=dict(issue="owner", scope="owner"), before=edges)


@pytest.mark.parametrize(
    "action,fields",
    [
        ("execute", dict(stages=["prod"])),
        ("execute", dict(coverage=True)),
        ("create", dict(events=dict(ci="github"))),
        ("refresh", dict(events=dict(approval="human"))),
        ("release", {}),
        ("deployment", {}),
    ],
)
def test_prerequisites_must_be_obtainable(action, fields):
    with pytest.raises(ValueError):
        Gate(action=action, **fields)


def test_ci_green_for_b_approval_for_a():
    s = example()
    s["action"] = "merge"
    s["binding"].update(pr=5, head=B)
    s["events"] = dict(ci=event("host", head=B), approval=event("reviewer", head=A))
    gate = Gate(action="merge", events=dict(ci="host", approval="reviewer"))
    rows = order(gate, Snapshot.model_validate(s), instant(CLOCK))
    assert verdict(rows) == "human_required"
    row = next(r for r in rows if r["step"] == "approval")
    assert row["record"]["head"] == A and row["record"]["expected_head"] == B
    assert B in row["next_action"]
    s["events"]["approval"]["head"] = B
    assert verdict(order(gate, Snapshot.model_validate(s), instant(CLOCK))) == "passed"


@pytest.mark.parametrize(
    "previous,status",
    [
        (None, "inconclusive"),
        (CLOCK, "inconclusive"),
        ("2026-05-01T10:00:01Z", "failed"),
        ("2026-05-01T09:00:00Z", "passed"),
    ],
)
def test_order_only_when_explicit(previous, status):
    s = example()
    s["events"] = dict(authorization=event("owner", previous), operation=event("job"))
    gate = Gate(action="execute", events=dict(authorization="owner", operation="job"))
    snapshot = Snapshot.model_validate(s)
    t = instant("2026-05-01T10:00:02Z")
    assert verdict(order(gate, snapshot, t)) == "passed"
    gate.before = [["authorization", "operation"]]
    assert verdict(order(gate, snapshot, t)) == status


@pytest.fixture
def private_case(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(d, "now", lambda: CLOCK)
    out = tmp_path / "state"
    out.mkdir(mode=0o700, exist_ok=True)
    out.chmod(0o700)
    db = d.connect(out)
    rules = repo / ".factory/decisions.toml"
    rules.parent.mkdir(exist_ok=True)
    rules.write_bytes(POLICY)
    workspace.git(repo, "add", "-f", ".factory/decisions.toml")
    workspace.git(
        repo, "-c", "user.name=A", "-c", "user.email=x@test", "commit", "-m", "rules"
    )
    s = example()
    checkout = observations.repository_id(repo)
    s["binding"].update(repository_id=checkout, base=workspace.revision(repo))
    folder = out / "decisions" / checkout
    folder.mkdir(parents=True, mode=0o700)
    path = folder / "7-execute.json"

    def save():
        path.write_text(json.dumps(s))
        path.chmod(0o600)

    save()
    yield db, out, s, save, path
    db.close()


def test_cli_old_decision_not_present_authority(
    factory, repo, private_case, monkeypatch
):
    db, out, s, save, path = private_case
    args = ("decision", "check", "execute", "--repo", repo, "--issue", 7, "--json")
    (repo / ".factory/decisions.toml").write_text("candidate removes all requirements")
    before = json.loads(factory(*args))
    assert before["status"] == "passed" and not before["authorized"]
    s["events"]["issue"]["status"] = "failed"
    del s["events"]["scope"]
    save()
    assert json.loads(factory(*args, code=1))["status"] == "failed"
    monkeypatch.setattr(d, "now", lambda: END)
    assert json.loads(factory(*args, code=2))["status"] == "blocked"
    path.unlink()
    assert json.loads(factory(*args, code=2))["status"] == "blocked"
    old = json.loads(factory("decision", "replay", before["decision_id"], "--json"))
    assert old["matches"] and old["historical"] and not old["authorized"]
    assert old["steps"] == before["steps"]
    plain = factory("decision", "replay", before["decision_id"])
    assert "Historical result" in plain and CLOCK in plain
    with db:
        db.execute("UPDATE action_decisions_v1 SET payload='{}'")
    factory("decision", "replay", before["decision_id"], "--json", code=2)


@pytest.mark.parametrize(
    "field,value",
    [
        ("policy_sha256", "0" * 64),
        ("grant_sha256", "0" * 64),
        ("issue", 4),
        ("base", A),
        ("repository_id", "0" * 64),
        ("revision", "0" * 64),
    ],
)
def test_watcher_rechecks_binding(private_case, repo, field, value, monkeypatch):
    db, out, s, save, path = private_case
    p = SimpleNamespace(
        host="example",
        repository_id=4,
        decision_actions=["execute"],
        decision_sha256=d.digest(POLICY),
        enforce_decisions=False,
    )
    claim = dict(issue=7, base=s["binding"]["base"], revision=HASH, grant_hash=HASH)
    mirror = out / "issue-bases" / observations.digest((p.host, p.repository_id))
    workspace.git(repo, "clone", "--bare", str(repo), str(mirror))

    monkeypatch.setattr(issue_delivery, "same_grant", lambda *args: True)

    def watch():
        return issue_delivery.prerequisite(
            db, out, repo, p, claim, "execute", path=path
        )

    assert watch()["status"] == "passed"
    s["binding"][field] = value
    save()
    assert watch()["status"] == "blocked"
    p.enforce_decisions = True
    with pytest.raises(issue_delivery.Pending):
        watch()
    p.decision_actions = []
    assert watch() is None


@pytest.mark.parametrize(
    "status,code",
    [
        ("pending", 3),
        ("human_required", 3),
        ("inconclusive", 3),
        ("advisory", 3),
        ("blocked", 2),
        ("failed", 1),
    ],
)
def test_outcomes(private_case, repo, factory, status, code):
    db, out, s, save, path = private_case
    s["events"]["issue"]["status"] = status
    save()
    report = json.loads(
        factory(
            "decision",
            "check",
            "execute",
            "--repo",
            repo,
            "--issue",
            7,
            "--json",
            code=code,
        )
    )
    assert report["status"] == status and not report["authorized"]
    assert report["steps"][0]["next_action"]


@pytest.mark.parametrize("location", ["root", "sibling", "common"])
def test_reject_state_before_opening_database(location, repo, tmp_path, factory):
    other = tmp_path / "linked"
    workspace.git(repo, "worktree", "add", "--detach", str(other))
    state = {"root": repo, "sibling": other, "common": repo / ".git"}[
        location
    ] / "private"
    state.mkdir(mode=0o700)
    database = state / "tasks.sqlite3"
    database.touch(mode=0o600)
    factory("decision", "check", "execute", "--repo", repo, "--out", state, code=2)
    assert database.read_bytes() == b""


@pytest.mark.parametrize("field", ["environment", "deployment_id", "build_ref"])
def test_inapplicable_private_fields(private_case, factory, repo, field):
    _, _, snapshot, save, _ = private_case
    snapshot["binding"][field] = "PRIVATE_MARKER"
    save()
    output = factory(
        "decision", "check", "execute", "--repo", repo, "--issue", 7, "--json", code=2
    )
    assert "PRIVATE_MARKER" not in output


def test_private_validation_error(private_case, factory, repo):
    path = private_case[-1]
    path.write_text('{"secret":"PRIVATE_MARKER"}')
    output = factory(
        "decision", "check", "execute", "--repo", repo, "--issue", 7, "--json", code=2
    )
    assert "PRIVATE_MARKER" not in output
