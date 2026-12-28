"""A06/A14: reevaluate signed evidence for the requested action, never grant it."""

import json
import tomllib

import pytest
from test_evidence import digest, private_write, sign_receipt, ssh_key
from test_evidence import evidence_case as evidence_case
from test_evidence import release_case as release_case

from software_factory import decisions, evidence, observations, workspace
from software_factory.decision_rules import Gate, Policy, Snapshot

NOW = "2026-12-23T12:00:00Z"


@pytest.fixture
def stages_case(release_case, repo, factory, monkeypatch, request):
    case = release_case
    local = case["local"]
    config = f"""version = 1
    evidence_sha256 = "{digest(case["policy"].read_bytes())}"
    [[gates]]
    action = "release"
    stages = ["artifact"]
    [[gates]]
    action = "deployment"
    stages = ["artifact", "deployment"]
    """.encode()
    if hasattr(request, "param"):
        config = (
            config.replace(b"[[gates]]", b"[[gates]]\ncoverage = true") + request.param
        )
    rules = repo / ".factory/decisions.toml"
    rules.parent.mkdir(exist_ok=True)
    rules.write_bytes(config)
    workspace.git(repo, "add", "-f", ".factory/decisions.toml")
    workspace.git(
        repo, "-c", "user.name=A", "-c", "user.email=x@test", "commit", "-m", "rules"
    )
    local.update(
        repository_id=observations.repository_id(repo),
        base_commit=workspace.revision(repo),
    )
    monkeypatch.setattr(decisions, "now", lambda: NOW)
    folder = case["out"] / "decisions"
    folder.mkdir(mode=0o700)
    folder /= local["repository_id"]
    folder.mkdir(mode=0o700)
    binding = dict(
        repository_id=local["repository_id"],
        base=local["base_commit"],
        issue=0,
        grant_sha256="1" * 64,
        policy_sha256=digest(config),
        run_id=local["run_id"],
        attempt=local["attempt"],
        candidate_sha256=local["candidate_sha256"],
        artifact_sha256="a" * 64,
        build_ref="build-1",
    )
    ids = {}

    def submit(stage, **kwargs):
        result = case["import_stage"](
            stage, repository_id=local["repository_id"], **kwargs
        )
        ids[stage] = result["decision_id"]
        return result

    def check(action, status="passed", **changes):
        subject = dict(binding)
        if action == "deployment":
            subject.update(environment="cell", deployment_id="deployment-1")
        subject.update(changes)
        snapshot = Snapshot(
            action=action,
            binding=subject,
            decisions=ids,
            valid_until="2026-12-24T00:00:00Z",
        )
        private_write(folder / f"0-{action}.json", snapshot.model_dump_json().encode())
        code = {"passed": 0, "failed": 1, "blocked": 2, "inconclusive": 3}[status]
        report = json.loads(
            factory("decision", "check", action, "--repo", repo, "--json", code=code)
        )
        assert report["status"] == status
        assert report["authorized"] is report["historical"] is False
        if status == "blocked":
            assert "decision_id" not in report
        return report

    case.update(
        check=check,
        submit=submit,
        binding=binding,
        rules=tomllib.loads(config.decode()),
    )
    return case


@pytest.mark.parametrize(
    "stages_case",
    [
        b"[expected]\nversion = 2\n"
        + 2
        * b"""
[[expected.requirements]]
id = "R1"
criteria = "Private criterion"
stages = ["release", "deployment"]
evidence_source = "stage/artifact"
checks = ["healthy"]
boundary = []
negative = []
"""
    ],
    indirect=True,
)
def test_duplicate_protected_requirement_blocks_without_disclosing_criteria(
    stages_case,
):
    result = stages_case["check"]("release", "blocked")
    assert result["steps"][0]["reason"] == "ambiguous_requirement"
    assert "Private criterion" not in json.dumps(result)


@pytest.mark.parametrize(
    "stages_case",
    [
        b"""
[expected]
version = 2
[[expected.requirements]]
id = "R1"
criteria = "The artifact passes its health check."
stages = ["release", "deployment"]
evidence_source = "stage/artifact"
checks = ["healthy"]
boundary = []
negative = []
[[expected.requirements]]
id = "R2"
criteria = "The running service passes its health check."
stages = ["deployment"]
evidence_source = "stage/deployment"
checks = ["healthy"]
case_types = { healthy = "integration" }
boundary = []
negative = []
"""
    ],
    indirect=True,
)
def test_requirement_stages_are_distinct_and_historical(stages_case, factory, repo):
    case = stages_case
    artifact = case["submit"]("artifact")
    release = case["check"]("release")
    checked = json.loads(
        factory(
            "decision",
            "check",
            "release",
            "--repo",
            repo,
            "--require-mappings",
            "--json",
        )
    )
    assert checked == release
    assert checked["steps"][1]["eligible"] is True
    coverage = release["steps"][1]["coverage"]
    assert coverage["total_checks"] == coverage["passed_checks"] == 1
    assert [r["id"] for r in coverage["requirements"]] == ["R1"]
    assert (
        coverage["requirements"][0]["cases"][0]["evidence"] == artifact["decision_id"]
    )
    pending = case["check"]("deployment", "inconclusive")["steps"][1]
    assert pending["eligible"] is False
    missing = pending["coverage"]
    assert missing["status"] == "unverified" and missing["passed_checks"] == 1
    assert missing["requirements"][1]["cases"][0]["reasons"] == ["missing_stage"]
    case["submit"]("deployment", value=False, code=1)
    rejected = case["check"]("deployment", "failed")["steps"][1]
    assert rejected["eligible"] is False
    failed = rejected["coverage"]
    assert failed["total_checks"] == 2 and failed["passed_checks"] == 1
    link = failed["requirements"][1]["cases"][0]
    assert link["status"] == "failed" and link["kind"] == "integration"
    assert link["expected"]["threshold"] is True
    assert link["observed"]["value"] is False
    replay = json.loads(factory("decision", "replay", release["decision_id"], "--json"))
    assert replay == dict(release, historical=True, matches=True)


def test_require_mappings_blocks_unconfigured_gate(stages_case, factory, repo):
    stages_case["submit"]("artifact")
    ordinary = stages_case["check"]("release")
    assert all("eligible" not in row for row in ordinary["steps"])
    result = json.loads(
        factory(
            "decision",
            "check",
            "release",
            "--repo",
            repo,
            "--require-mappings",
            "--json",
            code=2,
        )
    )
    assert result["status"] == "blocked" and not result["authorized"]
    assert result["steps"][0]["reason"] == "mandatory_mappings_not_configured"


def test_inspect_bound_run_uses_current_decision(stages_case, factory, repo):
    case = stages_case
    missing = case["check"]("release", "inconclusive")
    args = ("decision", "check", "release", "--repo", repo, "--run-id")
    run_id = case["binding"]["run_id"]
    assert json.loads(factory(*args, run_id, "--json", code=3)) == missing
    assert missing["next_step"]["reason"] == "missing_stage"
    assert missing["next_step"]["owner"] == "producer"
    assert "artifact" in factory(*args, run_id, "--brief", code=3)
    case["submit"]("artifact")
    case["check"]("release")
    passed = json.loads(factory(*args, run_id, "--json"))
    assert passed["next_step"]["step"] == "authority" and not passed["authorized"]
    wrong = json.loads(factory(*args, "wrong", "--json", code=2))
    assert wrong["next_step"]["reason"] == "changed_run_id"
    replay = json.loads(factory("decision", "replay", missing["decision_id"], "--json"))
    assert replay == dict(missing, matches=True, historical=True)


def test_release_does_not_wait_for_or_consult_deployment(stages_case, factory):
    case = stages_case
    artifact = case["submit"]("artifact")
    release = case["check"]("release")
    assert [s["step"] for s in release["steps"]] == ["verification", "artifact"]
    assert release["steps"][-1]["decision_id"] == artifact["decision_id"]
    missing = case["check"]("deployment", "inconclusive")
    assert missing["steps"][-1]["reason"] == "missing_stage"
    deployment = case["submit"]("deployment")
    report = case["check"]("deployment")
    assert [s["decision_id"] for s in report["steps"][1:]] == [
        artifact["decision_id"],
        deployment["decision_id"],
    ]
    private_write(case["root"] / "current-service=deployment.sha256", b"f" * 64)
    blocked = case["check"]("deployment", "blocked")
    assert blocked["steps"][0]["reason"] == "not_current"
    assert case["check"]("release")["steps"] == release["steps"]
    history = json.loads(factory("decision", "replay", report["decision_id"], "--json"))
    assert history == dict(report, historical=True, matches=True)


@pytest.mark.parametrize("change", ["pointer", "time"])
def test_stage_change_during_signature_check(stages_case, monkeypatch, change):
    case = stages_case
    case["submit"]("artifact")
    case["submit"]("deployment")
    read = evidence.current_receipt

    def verify(*args):
        record, receipt = read(*args)
        if receipt.stage == "deployment":
            if change == "pointer":
                private_write(
                    case["root"] / "current-service=artifact.sha256", b"f" * 64
                )
            else:
                monkeypatch.setattr(decisions, "now", lambda: "2026-12-23T13:00:01Z")
        return record, receipt

    monkeypatch.setattr(evidence, "current_receipt", verify)
    case["check"]("deployment", "blocked" if change == "pointer" else "inconclusive")


def test_signed_deployment_cannot_replace_artifact(stages_case, tmp_path):
    case = stages_case
    case["submit"]("deployment")
    missing = case["check"]("release", "inconclusive")
    assert missing["steps"][-1]["reason"] == "missing_stage"
    case["submit"]("artifact")
    case["check"]("deployment")
    sign_receipt(case["published"]["deployment"], ssh_key(tmp_path / "wrong"))
    blocked = case["check"]("deployment", "blocked")
    assert blocked["steps"][0]["reason"] == "producer_not_verified"
    case["check"]("release")


def test_signed_failure_and_expiry_are_not_cached_passes(stages_case, monkeypatch):
    case = stages_case
    case["submit"]("artifact")
    case["submit"]("deployment", value=False, code=1)
    failed = case["check"]("deployment", "failed")
    assert failed["steps"][-1]["checks"][0]["decision"] == "FAIL"
    monkeypatch.setattr(decisions, "now", lambda: "2026-12-23T13:00:00Z")
    case["check"]("release")
    monkeypatch.setattr(decisions, "now", lambda: "2026-12-23T13:00:01Z")
    stale = case["check"]("release", "inconclusive")
    assert stale["steps"][-1]["checks"][0]["reasons"] == ["stale_observation"]


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("snapshot", "candidate_changed"),
        ("receipt", "source_mismatch"),
        ("wrong-key", "producer_not_verified"),
        ("replacement-key", "signer_changed"),
        ("revoked", "not_current"),
    ],
)
def test_release_rechecks_signed_candidate(stages_case, tmp_path, fault, reason):
    case = stages_case
    case["submit"]("artifact")
    case["check"]("release")
    if fault == "snapshot":
        case["binding"]["candidate_sha256"] = "f" * 64
    elif fault == "receipt":
        # The new snapshot matches the local run but not the signed import.
        case["binding"]["candidate_sha256"] = "f" * 64
        case["local"]["candidate_sha256"] = "f" * 64
    elif fault == "revoked":
        private_write(case["root"] / "current-service=artifact.sha256", b"f" * 64)
    else:
        key = ssh_key(tmp_path / "other")
        sign_receipt(case["published"]["artifact"], key)
        if fault == "replacement-key":
            private_write(case["public_key"], key.with_suffix(".pub").read_bytes())
    blocked = case["check"]("release", "blocked")
    assert blocked["steps"][0]["reason"] == reason


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"artifact_sha256": "b" * 64, "running_sha256": "b" * 64}, "build_mismatch"),
        ({"build_ref": "build-2"}, "build_mismatch"),
        ({"deployment_id": "deployment-2"}, "deployment_mismatch"),
        ({"environment": "other"}, "deployment_mismatch"),
    ],
)
def test_deployment_rejects_mixed_signed_stages(stages_case, changes, reason):
    case = stages_case
    case["submit"]("artifact")
    assert case["submit"]("deployment", **changes)["decision"] == "PASS"
    report = case["check"]("deployment", "blocked")
    assert report["steps"][0]["reason"] == reason


@pytest.mark.parametrize(
    ("action", "selected", "reason"),
    [
        ("release", ["candidate"], "missing_artifact_stage"),
        ("release", ["artifact", "deployment"], "premature_deployment_stage"),
        ("deployment", ["artifact"], "missing_deployment_stage"),
        ("deployment", ["unknown"], "unknown_stage"),
    ],
)
def test_invalid_scope_blocks_before_lookup(stages_case, action, selected, reason):
    case = stages_case
    gate = Gate(action=action, stages=selected)
    snapshot = Snapshot(action=action, binding=case["binding"], valid_until=NOW)
    with pytest.raises(evidence.Blocked, match=f"^{reason}$"):
        decisions.stages(
            case["out"],
            None,
            Policy.model_validate(case["rules"]),
            gate,
            snapshot,
            case["local"],
        )
