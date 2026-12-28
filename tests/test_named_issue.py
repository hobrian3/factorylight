import hashlib
import json
from types import SimpleNamespace

import pytest

from software_factory import harness, issue_delivery, observations, replay, traceability
from software_factory.workspace import git


@pytest.fixture
def issue(tmp_path, repo):
    git(repo, "remote", "add", "origin", "https://github.com/sample/project")
    profile = tmp_path / "verification.toml"
    profile.write_text("""version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "python:3.12-slim"
command = ["python", "processor.py"]
cases = "cases.json"
""")
    profile.chmod(0o600)
    policy = tmp_path / "grant.toml"
    out = tmp_path / "state"
    settings = dict(
        host="github.com",
        target="sample/project",
        repository_id=99,
        base="main",
        checkout=observations.repository_id(repo),
        state=str(out),
        verification=str(profile),
        allowed_paths=["processor.py"],
        acceptance_criteria=["Contract"],
    )

    def load(cases, action="create"):
        grant = settings.copy()
        if action:
            grant.update(decision_actions=[action], decision_sha256="a" * 64)
        policy.write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in grant.items()))
        policy.chmod(0o600)
        path = tmp_path / "cases.json"
        path.write_text(cases if isinstance(cases, str) else json.dumps(cases))
        path.chmod(0o600)
        return issue_delivery.load(repo, policy, out, 81)

    return load


def test_issue_case_selection(issue):
    plain = dict(input=1, expected=1)
    named = dict(plain, check_id="standard")
    for action in (None, "execute", "create"):
        assert issue([plain], action)[4]["cases.json"] == json.dumps([plain]).encode()
    with pytest.raises(ValueError, match="golden cases"):
        issue([named], None)
    with pytest.raises(ValueError, match="golden cases"):
        issue([plain, named])
    assert issue([named])[1] != issue([dict(named, check_id="other")])[1]


@pytest.mark.parametrize(
    "name", [None, [], 1, "", "_bad", "a/b", "a" * 65, "data", "same"]
)
def test_invalid_issue_check_id(issue, name):
    with pytest.raises(ValueError, match="data check"):
        issue(
            [
                dict(input=0, expected=0, check_id="same"),
                dict(input=1, expected=1, check_id=name),
            ]
        )


@pytest.mark.parametrize(
    "cases",
    [
        '[{"input":1,"expected":1,"check_id":"a","check_id":"b"}]',
        [dict(input=1, expected=float("inf"), check_id="a")],
        [dict(input=1, expected=1, check_id=name) for name in ("a", "b")],
    ],
)
def test_ambiguous_issue_cases(issue, cases):
    with pytest.raises(ValueError):
        issue(cases)


def test_named_issue_verification_and_replay(issue, tmp_path, repo, monkeypatch):
    cases = [
        dict(check_id="standard", input=7500, expected="free"),
        dict(check_id="below50", input=4999, expected="paid"),
        dict(check_id="exactly50", input=5000, expected="free"),
        dict(check_id="invalid", input=-1, expected="invalid"),
    ]
    names = [case["check_id"] for case in cases]
    _, _, _, profile, files = issue(cases)
    pinned = tmp_path / "saved"
    pinned.mkdir()
    artifacts = {}
    for name, raw in {
        **files,
        "verification.toml": profile,
        "change.patch": b"",
    }.items():
        (pinned / name).write_bytes(raw)
        artifacts[name] = hashlib.sha256(raw).hexdigest()
    (tmp_path / "cases.json").unlink()

    def shipping(*args, data):
        cents = json.loads(data)
        value = "invalid" if cents < 0 else "free" if cents >= minimum else "paid"
        return 0, json.dumps(value).encode()

    def verify():
        return harness.verify_candidate(
            repo, issue_delivery.parse(profile), pinned / "acceptance.py", pinned, None
        )

    monkeypatch.setattr(harness, "execute", shipping)
    minimum = 5001  # A strict > $50 comparison misses the inclusive boundary.
    wrong = verify()
    assert wrong["status"] == "failed"
    assert wrong["project_checks"][0]["checks"]["cases"] == {
        "standard": "passed",
        "below50": "passed",
        "exactly50": "failed",
        "invalid": "passed",
    }
    minimum = 5000
    result = verify()
    assert result["status"] == "passed"
    indexed = traceability.observations(result, 1)
    assert all(indexed[f"data/{name}"]["status"] == "passed" for name in names)
    monkeypatch.setattr(replay, "check_environment", lambda m: None)
    monkeypatch.setattr(replay, "reconstruct", lambda *args: repo)
    monkeypatch.setattr(replay, "resolve", lambda *args: None)
    manifest = dict(
        artifacts=artifacts,
        image_id=None,
        original={},
        environment={"packages": {"software-factory": "0.20.0"}},
        harness=dict(
            capability=None,
            images={"data": "pinned"},
            browser=None,
            sha256=replay.harness.fingerprint(),
        ),
    )
    run = SimpleNamespace(path=pinned, report={"attempts": [result]})
    provenance = dict(run_id="a" * 32, candidate_sha256="b" * 64, attempt=1)
    monkeypatch.setattr(traceability, "source", lambda run: provenance)
    mapping = f'''version = 1
run_id = "{provenance["run_id"]}"
candidate_sha256 = "{provenance["candidate_sha256"]}"
[[requirements]]
id = "R1"
checks = ["data/standard", "data/below50", "data/exactly50", "data/invalid"]
'''.encode()
    expected = [
        dict(
            id="R1",
            checks=["data/standard"],
            boundary=["data/below50", "data/exactly50"],
            negative=["data/invalid"],
        )
    ]
    assert traceability.completeness(run, mapping, expected)["status"] == "passed"
    for case in ("exactly50", "invalid"):
        weaker = mapping.replace(f', "data/{case}"'.encode(), b"")
        incomplete = traceability.completeness(run, weaker, expected)
        assert incomplete["status"] == "failed"
        assert incomplete["weakened"] == [dict(id="R1", check=f"data/{case}")]
    repeated = replay.verify_snapshot(run, manifest, run, manifest, replay=True)
    assert traceability.observations(repeated, 1) == indexed
    (pinned / "cases.json").write_text("[]")
    with pytest.raises(ValueError, match="integrity mismatch: cases.json"):
        replay.verify_snapshot(run, manifest, run, manifest, replay=True)
