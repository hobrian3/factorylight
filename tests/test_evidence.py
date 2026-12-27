"""Offline CLI regression tests for private imports and immutable history."""

import hashlib
import json
import sqlite3
import subprocess
from contextlib import closing

import pytest

from software_factory.artifacts import Run, connect

POLICY = """version = 1
target = "service"
[[stages]]
id = "candidate"
scope = "candidate"
producer = "checks"
max_age_seconds = 3600
[[stages.checks]]
id = "healthy"
metric = "healthy"
operator = "eq"
threshold = true
unit = "boolean"
required = true
"""
PRIVATE = "PRIVATE-REJECTED-MARKER"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def private_write(path, data):
    path.write_bytes(data)
    path.chmod(0o600)


@pytest.fixture
def evidence_case(tmp_path, monkeypatch, factory):
    from software_factory import evidence

    out = tmp_path / "state"
    out.mkdir(mode=0o700, exist_ok=True)
    out.chmod(0o700)
    with closing(connect(out)) as db:
        run = Run(out, db)
        run.finish("passed")
    local = dict(
        run_id=run.path.name,
        repository_id="a" * 64,
        attempt=2,
        manifest_sha256="b" * 64,
        candidate_sha256="c" * 64,
        patch_sha256="d" * 64,
        base_commit="e" * 40,
        execution_type="live",
        status="passed",
    )
    monkeypatch.setattr(evidence, "source", lambda run: dict(local))
    monkeypatch.setattr(evidence, "now", lambda: "2026-12-23T12:00:00Z")
    root = out / "evidence"
    root.mkdir(mode=0o700)
    policy = root / "policy.toml"
    private_write(policy, POLICY.encode())
    data = dict(
        version=1,
        target="service",
        stage="candidate",
        producer="checks",
        subject_id="subject-1",
        observations=[
            dict(
                check_id="healthy",
                metric="healthy",
                status="measured",
                value=True,
                unit="boolean",
                samples=1,
                window_start="2026-12-23T11:59:00Z",
                window_end="2026-12-23T12:00:00Z",
            )
        ],
    )
    input_path = tmp_path / "external-evidence.json"
    receipt = dict(
        version=1,
        receipt_id="receipt-1",
        repository_id=local["repository_id"],
        target="service",
        stage="candidate",
        producer="checks",
        subject_id="subject-1",
        run_id=local["run_id"],
        attempt=2,
        manifest_sha256=local["manifest_sha256"],
        candidate_sha256=local["candidate_sha256"],
        policy_sha256=digest(policy.read_bytes()),
        evidence_sha256="0" * 64,
        simulated=False,
    )
    case = dict(
        out=out,
        root=root,
        policy=policy,
        input=input_path,
        local=local,
        data=data,
        receipt=receipt,
        fixture=False,
    )

    def seal():
        private_write(case["input"], json.dumps(data).encode())
        receipt["policy_sha256"] = digest(case["policy"].read_bytes())
        receipt["evidence_sha256"] = digest(case["input"].read_bytes())
        raw = json.dumps(receipt).encode()
        private_write(case["root"] / f"{receipt['receipt_id']}.json", raw)
        private_write(
            case["root"] / f"current-service={receipt['stage']}.sha256",
            digest(raw).encode(),
        )

    def evaluate(code=0, **overrides):
        args = dict(
            policy=case["policy"],
            stage="candidate",
            receipt=receipt["receipt_id"],
            input=case["input"],
        )
        args.update(overrides)
        command = ["evidence", "evaluate", local["run_id"]]
        for key, value in args.items():
            command.extend(["--" + key, str(value)])
        if case["fixture"]:
            command.append("--fixture")
        return json.loads(factory(*command, "--json", code=code))

    case.update(seal=seal, evaluate=evaluate)
    seal()
    return case


def assert_invalid(case):
    result = case["evaluate"](code=2)
    assert result["decision"] == "BLOCKED"
    assert not result.get("decision_id")
    assert PRIVATE not in json.dumps(result)
    return result


def rows(case, table):
    with sqlite3.connect(case["out"] / "tasks.sqlite3") as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        return db.execute(f"SELECT * FROM {table}").fetchall() if exists else []


@pytest.mark.parametrize(
    ("value", "decision", "code"), [(True, "PASS", 0), (False, "FAIL", 1)]
)
def test_history_repeats_and_survives_missing_inputs(
    evidence_case, factory, monkeypatch, value, decision, code
):
    case = evidence_case
    case["data"]["observations"][0]["value"] = value
    case["seal"]()
    report_path = case["out"] / case["local"]["run_id"] / "report.json"
    before = report_path.read_bytes()
    first = case["evaluate"](code=code)
    second = case["evaluate"](code=code)
    assert first["decision"] == second["decision"] == decision
    assert first["local"] == case["local"]
    assert first["receipt"] == case["receipt"]
    assert first["simulated"] is second["simulated"] is False
    assert first["checks"] and first["checks"] == second["checks"]
    assert first["decision_id"] != second["decision_id"]
    assert len(rows(case, "evidence_imports")) == 1
    assert len(rows(case, "evidence_decisions")) == 2
    assert report_path.read_bytes() == before
    with sqlite3.connect(case["out"] / "tasks.sqlite3") as db:
        assert json.loads(
            db.execute("SELECT report FROM tasks").fetchone()[0]
        ) == json.loads(before)
    for path in (
        case["input"],
        case["policy"],
        case["root"] / "receipt-1.json",
        case["root"] / "current-service=candidate.sha256",
    ):
        path.unlink()

    def unavailable(run):
        raise AssertionError("History must not consult the current source run")

    monkeypatch.setattr("software_factory.evidence.source", unavailable)
    monkeypatch.setattr("software_factory.evidence.now", lambda: "2030-01-01T00:00:00Z")
    for action in ("inspect", "replay"):
        result = json.loads(factory("evidence", action, first["decision_id"], "--json"))
        assert result == dict(
            first, historical=True, **({"matches": True} if action == "replay" else {})
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("run_id", "f" * 32),
        ("repository_id", "f" * 64),
        ("attempt", 3),
        ("manifest_sha256", "f" * 64),
        ("candidate_sha256", "f" * 64),
        ("policy_sha256", "f" * 64),
        ("evidence_sha256", "f" * 64),
        ("target", "other"),
        ("stage", "other"),
        ("producer", "other"),
        ("subject_id", "other"),
        ("simulated", True),
    ],
)
def test_receipt_bindings(evidence_case, field, value):
    case = evidence_case
    case["receipt"][field] = value
    case["seal"]()
    # Keep intentional digest mismatches instead of refreshing them.
    if field.endswith("sha256"):
        raw = json.loads((case["root"] / "receipt-1.json").read_text())
        raw[field] = value
        content = json.dumps(raw).encode()
        private_write(case["root"] / "receipt-1.json", content)
        private_write(
            case["root"] / "current-service=candidate.sha256", digest(content).encode()
        )
    assert_invalid(case)
    assert not rows(case, "evidence_imports")
    assert not rows(case, "evidence_decisions")


def test_invalid_arguments_are_private_json(factory):
    output = factory("evidence", "evaluate", PRIVATE, "--json", code=2)
    assert json.loads(output) == {"decision": "BLOCKED", "reason": "invalid_arguments"}


def test_deployment_receipts_at_fixed_clock(evidence_case, monkeypatch):
    case = evidence_case
    case["root"] = case["out"] / "evidence-fixtures"
    case["root"].mkdir(mode=0o700)
    case["fixture"] = True
    case["policy"] = case["root"] / "policy.toml"
    private_write(
        case["policy"],
        b"""version = 1
target = "service"
[[stages]]
id = "candidate"
scope = "deployment"
producer = "checks"
max_age_seconds = 900
[[stages.checks]]
id = "elapsed"
metric = "duration_p95"
operator = "lte"
threshold = 250
unit = "ms"
min_samples = 100
min_window_seconds = 300
required = true
""",
    )
    monkeypatch.setattr("software_factory.evidence.now", lambda: "2030-01-01T12:06:00Z")
    receipt = case["receipt"]
    receipt.update(
        simulated=True,
        artifact_sha256="a" * 64,
        build_ref="build",
        running_sha256="a" * 64,
        environment="cell",
        deployment_id="current",
        deployment_start="2030-01-01T11:59:00Z",
    )
    observation = case["data"]["observations"][0]
    observation.update(
        check_id="elapsed",
        metric="duration_p95",
        unit="ms",
        window_end="2030-01-01T12:05:00Z",
    )
    for n, (value, samples, second, decision, code) in enumerate(
        [
            (249, 120, 0, "PASS", 0),
            (250, 120, 0, "PASS", 0),
            (251, 120, 0, "FAIL", 1),
            (250, 99, 0, "INCONCLUSIVE", 3),
            (250, 120, 1, "INCONCLUSIVE", 3),
        ]
    ):
        receipt["receipt_id"] = f"boundary-{n}"
        observation.update(
            value=value, samples=samples, window_start=f"2030-01-01T12:00:0{second}Z"
        )
        case["seal"]()
        assert case["evaluate"](code=code)["decision"] == decision
    assert len(rows(case, "evidence_imports")) == 5
    assert case["evaluate"](code=2, receipt="boundary-0")["decision"] == "BLOCKED"


def test_current_receipt_digest_prevents_substitution(evidence_case):
    case = evidence_case
    path = case["root"] / "receipt-1.json"
    private_write(path, path.read_bytes() + b"\n")
    assert_invalid(case)


@pytest.mark.parametrize(
    "which", ["out", "root", "policy", "input", "receipt", "pointer"]
)
def test_symlinks_are_rejected(evidence_case, tmp_path, which):
    case = evidence_case
    path = {
        "out": case["out"],
        "root": case["root"],
        "policy": case["policy"],
        "input": case["input"],
        "receipt": case["root"] / "receipt-1.json",
        "pointer": case["root"] / "current-service=candidate.sha256",
    }[which]
    moved = tmp_path / (which + "-real")
    path.rename(moved)
    path.symlink_to(moved)
    assert_invalid(case)


@pytest.mark.parametrize("which", ["out", "root", "policy", "receipt", "pointer"])
def test_unsafe_private_modes_are_rejected(evidence_case, which):
    case = evidence_case
    path = {
        "out": case["out"],
        "root": case["root"],
        "policy": case["policy"],
        "receipt": case["root"] / "receipt-1.json",
        "pointer": case["root"] / "current-service=candidate.sha256",
    }[which]
    path.chmod(0o755 if path.is_dir() else 0o644)
    assert_invalid(case)


@pytest.mark.parametrize("option", ["stage", "receipt"])
@pytest.mark.parametrize(
    "value", ["../escape", "/absolute", "candidat\u00e9", "candidate_name"]
)
def test_identifier_paths_are_rejected(evidence_case, option, value):
    result = evidence_case["evaluate"](code=2, **{option: value})
    assert result["decision"] == "BLOCKED"
    assert not result.get("decision_id")


def test_policy_outside_private_namespace_is_rejected(evidence_case, tmp_path):
    case = evidence_case
    outside = tmp_path / "copied-policy.toml"
    private_write(outside, case["policy"].read_bytes())
    result = case["evaluate"](code=2, policy=outside)
    assert result["decision"] == "BLOCKED"


@pytest.mark.parametrize("which", ["policy", "input", "receipt"])
def test_oversize_import_is_rejected_without_payload_leak(evidence_case, which):
    case = evidence_case
    if which == "policy":
        private_write(
            case["policy"], POLICY.encode() + ("#" + PRIVATE + "\n").encode() * 70000
        )
        case["seal"]()
    elif which == "input":
        case["data"]["private"] = PRIVATE * 100000
        case["seal"]()
    else:
        case["receipt"]["private"] = PRIVATE * 100000
        case["seal"]()
    assert_invalid(case)
    assert not rows(case, "evidence_imports")
    assert not rows(case, "evidence_decisions")


def test_rejected_payload_is_not_persisted(evidence_case):
    case = evidence_case
    case["data"]["observations"][0]["value"] = PRIVATE
    case["seal"]()
    assert_invalid(case)
    assert not rows(case, "evidence_imports")
    assert not rows(case, "evidence_decisions")
    for path in case["out"].rglob("*"):
        if path.is_file() and path.parent != case["root"]:
            assert PRIVATE.encode() not in path.read_bytes()


def test_receipt_id_cannot_be_reimported_with_new_bytes(evidence_case):
    case = evidence_case
    first = case["evaluate"]()
    case["data"]["observations"][0]["value"] = False
    case["seal"]()
    assert_invalid(case)
    assert len(rows(case, "evidence_imports")) == 1
    assert len(rows(case, "evidence_decisions")) == 1
    assert first["decision"] == "PASS"


def test_transaction_failure_rolls_back_import_and_decision(evidence_case):
    case = evidence_case
    case["evaluate"]()
    with sqlite3.connect(case["out"] / "tasks.sqlite3") as db:
        db.execute("DELETE FROM evidence_decisions")
        db.execute("DELETE FROM evidence_imports")
        db.execute("""CREATE TRIGGER reject_decision BEFORE INSERT ON evidence_decisions
            BEGIN SELECT RAISE(ABORT, 'forced transaction failure'); END""")
    assert_invalid(case)
    assert not rows(case, "evidence_imports")
    assert not rows(case, "evidence_decisions")
    with sqlite3.connect(case["out"] / "tasks.sqlite3") as db:
        db.execute("DROP TRIGGER reject_decision")
    assert case["evaluate"]()["decision"] == "PASS"


def test_tampered_stored_decision_is_rejected(evidence_case, factory):
    case = evidence_case
    result = case["evaluate"]()
    with sqlite3.connect(case["out"] / "tasks.sqlite3") as db:
        db.execute(
            "UPDATE evidence_decisions SET payload=?",
            (json.dumps(dict(result, decision="FAIL")),),
        )
    for action in ("inspect", "replay"):
        invalid = json.loads(
            factory("evidence", action, result["decision_id"], "--json", code=2)
        )
        assert invalid["decision"] == "BLOCKED"


def test_fixture_namespace_and_state_isolation(
    evidence_case, factory, monkeypatch, tmp_path
):
    case = evidence_case
    live = case["evaluate"]()
    case["root"] = case["out"] / "evidence-fixtures"
    case["root"].mkdir(mode=0o700)
    case["policy"] = case["root"] / "policy.toml"
    private_write(case["policy"], POLICY.encode())
    case["receipt"]["simulated"] = True
    case["fixture"] = True
    case["seal"]()
    simulated = case["evaluate"]()
    assert simulated["decision"] == "PASS" and simulated["simulated"] is True
    assert live["decision_id"] != simulated["decision_id"]
    assert len(rows(case, "evidence_imports")) == 2
    for key, fixture in (
        (live["decision_id"], True),
        (simulated["decision_id"], False),
    ):
        args = ["evidence", "inspect", key, "--json"]
        if fixture:
            args.append("--fixture")
        assert json.loads(factory(*args, code=2))["decision"] == "BLOCKED"
    assert json.loads(
        factory("evidence", "replay", simulated["decision_id"], "--fixture", "--json")
    ) == dict(simulated, historical=True, matches=True)
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "different-state"))
    for action in ("inspect", "replay"):
        assert (
            json.loads(
                factory("evidence", action, live["decision_id"], "--json", code=2)
            )["decision"]
            == "BLOCKED"
        )


SIGNATURE_NAMESPACE = "software-factory-evidence-v1"


def ssh_key(path):
    """Create an ephemeral Ed25519 signer without a passphrase or external service."""
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
        check=True,
        capture_output=True,
    )
    return path


def sign_receipt(path, key, namespace=SIGNATURE_NAMESPACE):
    signature = path.with_suffix(path.suffix + ".sig")
    signature.unlink(missing_ok=True)
    subprocess.run(
        ["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", namespace, str(path)],
        check=True,
        capture_output=True,
    )
    signature.chmod(0o600)


@pytest.fixture
def release_case(evidence_case, factory, tmp_path):
    """Publish independent candidate, artifact, and deployment stage receipts."""
    case = evidence_case
    case["key"] = ssh_key(tmp_path / "signer")
    case["producer"] = "ci/checks@service"
    case["public_key"] = case["root"] / (
        "producer-" + digest(case["producer"].encode("utf-8")) + ".pub"
    )
    private_write(case["public_key"], case["key"].with_suffix(".pub").read_bytes())
    policy = 'version = 1\ntarget = "service"\n'
    for stage in ("candidate", "artifact", "deployment"):
        policy += (
            ("[[stages]]" + POLICY.split("[[stages]]", 1)[1])
            .replace('id = "candidate"', f'id = "{stage}"', 1)
            .replace('scope = "candidate"', f'scope = "{stage}"', 1)
            .replace('producer = "checks"', f'producer = "{case["producer"]}"')
        )
    private_write(case["policy"], policy.encode())
    template = dict(case["receipt"])
    observation = dict(case["data"]["observations"][0])
    case["published"] = {}
    sequence = 0

    def publish(stage, *, value=True, observations=None, **bindings):
        nonlocal sequence
        sequence += 1
        receipt = case["receipt"]
        receipt.clear()
        receipt.update(
            template,
            receipt_id=f"{stage}-{sequence}",
            stage=stage,
            producer=case["producer"],
            simulated=case["fixture"],
        )
        if stage != "candidate":
            receipt.update(artifact_sha256="a" * 64, build_ref="build-1")
        if stage == "deployment":
            receipt.update(
                running_sha256="a" * 64,
                environment="cell",
                deployment_id="deployment-1",
                deployment_start="2026-12-23T11:58:00Z",
            )
        receipt.update(bindings)
        case["data"].update(
            stage=stage,
            producer=case["producer"],
            observations=[dict(observation, value=value)]
            if observations is None
            else observations,
        )
        case["input"] = tmp_path / f"{receipt['receipt_id']}-evidence.json"
        case["seal"]()
        path = case["root"] / f"{receipt['receipt_id']}.json"
        if stage != "candidate" and not case["fixture"]:
            sign_receipt(path, case["key"])
        case["published"][stage] = path
        return stage

    def import_stage(stage, *, code=0, **kwargs):
        publish(stage, **kwargs)
        return case["evaluate"](stage=stage, code=code)

    def readiness(decisions, *, code=0, run_id=None, policy=None):
        args = [
            "evidence",
            "readiness",
            run_id or case["local"]["run_id"],
            "--policy",
            policy or case["policy"],
        ]
        for decision in decisions:
            args.extend(["--decision", decision["decision_id"]])
        if case["fixture"]:
            args.append("--fixture")
        return json.loads(factory(*args, "--json", code=code))

    case.update(publish=publish, import_stage=import_stage, readiness=readiness)
    return case


@pytest.mark.parametrize("stage", ["artifact", "deployment"])
@pytest.mark.parametrize(
    "fault",
    [
        "missing-key",
        "wrong-key",
        "multiple-keys",
        "invalid-key-type",
        "missing-signature",
        "wrong-namespace",
        "tamper",
    ],
)
def test_release_stage_requires_live_receipt_signature(
    release_case, tmp_path, stage, fault
):
    case = release_case
    case["publish"](stage)
    path = case["published"][stage]
    if fault == "missing-key":
        case["public_key"].unlink()
    elif fault == "wrong-key":
        wrong = ssh_key(tmp_path / "wrong-signer")
        private_write(case["public_key"], wrong.with_suffix(".pub").read_bytes())
    elif fault == "multiple-keys":
        private_write(case["public_key"], case["public_key"].read_bytes() * 2)
    elif fault == "invalid-key-type":
        private_write(
            case["public_key"],
            case["public_key"].read_bytes().replace(b"ssh-ed25519 ", b"ssh-rsa ", 1),
        )
    elif fault == "missing-signature":
        path.with_suffix(".json.sig").unlink()
    elif fault == "wrong-namespace":
        sign_receipt(path, case["key"], "other-evidence-namespace")
    else:
        # Preserve parsed content and update the pointer, but not the signature.
        private_write(path, path.read_bytes() + b"\n")
        private_write(
            case["root"] / f"current-service={stage}.sha256",
            digest(path.read_bytes()).encode(),
        )
    assert case["evaluate"](stage=stage, code=2)["decision"] == "BLOCKED"
    assert not rows(case, "evidence_imports")
    assert not rows(case, "evidence_decisions")


@pytest.mark.parametrize("stage", ["artifact", "deployment"])
def test_signed_release_stage_and_history_after_trust_removal(
    release_case, factory, stage
):
    case = release_case
    result = case["import_stage"](stage)
    assert result["decision"] == "PASS"
    assert result["classification"]["properties"] == [
        "deterministic_execution",
        "measured_runtime",
        "authenticated_external",
    ]
    assert result["classification"]["at"] == result["evaluated_at"]
    case["public_key"].unlink()
    case["published"][stage].with_suffix(".json.sig").unlink()
    assert case["evaluate"](stage=stage, code=2)["decision"] == "BLOCKED"
    for action in ("inspect", "replay"):
        historical = json.loads(
            factory("evidence", action, result["decision_id"], "--json")
        )
        assert historical == dict(
            result, historical=True, **({"matches": True} if action == "replay" else {})
        )


@pytest.mark.parametrize("stage", ["artifact", "deployment"])
def test_simulated_release_stage_does_not_require_signature(release_case, stage):
    case = release_case
    case["root"] = case["out"] / "evidence-fixtures"
    case["root"].mkdir(mode=0o700)
    policy = case["policy"].read_bytes()
    case["policy"] = case["root"] / "policy.toml"
    private_write(case["policy"], policy)
    case["fixture"] = True
    result = case["import_stage"](stage)
    assert result["decision"] == "PASS"
    assert result["simulated"] is True
    assert "authenticated_external" not in result["classification"]["properties"]
    assert not list(case["root"].glob("*.sig"))
    assert not list(case["root"].glob("producer-*.pub"))


def evidence_state(case):
    """Capture state bytes and membership, including the database and run report."""
    return {
        str(path.relative_to(case["out"])): path.read_bytes()
        for path in case["out"].rglob("*")
        if path.is_file()
    }


def test_readiness_complete_is_report_only(release_case):
    case = release_case
    decisions = [
        case["import_stage"](stage) for stage in ("candidate", "artifact", "deployment")
    ]
    before = evidence_state(case)
    for _ in range(2):
        result = case["readiness"](decisions)
        assert result["decision"] == "PASS"
        assert result["simulated"] is False
        assert evidence_state(case) == before


@pytest.mark.parametrize("missing", ["candidate", "artifact", "deployment"])
def test_readiness_requires_every_policy_stage(release_case, missing):
    case = release_case
    decisions = [
        case["import_stage"](stage)
        for stage in ("candidate", "artifact", "deployment")
        if stage != missing
    ]
    before = evidence_state(case)
    assert case["readiness"](decisions, code=3)["decision"] == "INCONCLUSIVE"
    assert evidence_state(case) == before


def test_readiness_reevaluates_freshness(release_case, monkeypatch):
    case = release_case
    decisions = [
        case["import_stage"](stage) for stage in ("candidate", "artifact", "deployment")
    ]
    monkeypatch.setattr("software_factory.evidence.now", lambda: "2026-12-23T13:00:00Z")
    assert case["readiness"](decisions)["decision"] == "PASS"
    monkeypatch.setattr("software_factory.evidence.now", lambda: "2026-12-23T13:00:01Z")
    before = evidence_state(case)
    assert case["readiness"](decisions, code=3)["decision"] == "INCONCLUSIVE"
    assert evidence_state(case) == before


@pytest.mark.parametrize(
    "incomplete", ["missing-stage", "missing-observation", "stale-observation"]
)
def test_readiness_failed_required_stage_beats_incomplete(release_case, incomplete):
    case = release_case
    decisions = [case["import_stage"]("artifact", value=False, code=1)]
    if incomplete != "missing-stage":
        observations = []
        if incomplete == "stale-observation":
            observations = [
                dict(
                    case["data"]["observations"][0],
                    value=True,
                    window_start="2026-12-23T10:00:00Z",
                    window_end="2026-12-23T10:01:00Z",
                )
            ]
        decisions.append(
            case["import_stage"]("candidate", observations=observations, code=3)
        )
        decisions.append(case["import_stage"]("deployment"))
    before = evidence_state(case)
    assert case["readiness"](decisions, code=1)["decision"] == "FAIL"
    assert evidence_state(case) == before


@pytest.mark.parametrize("field", ["artifact_sha256", "build_ref"])
def test_readiness_rejects_mixed_release_bindings(release_case, field):
    case = release_case
    changes = {field: "b" * 64 if field == "artifact_sha256" else "build-2"}
    decisions = [
        case["import_stage"]("candidate"),
        case["import_stage"]("artifact", **changes),
        case["import_stage"]("deployment"),
    ]
    assert case["readiness"](decisions, code=2)["decision"] == "BLOCKED"


@pytest.mark.parametrize(
    "mismatch",
    ["run", "mixed-run", "policy", "mixed-policy", "duplicate-id", "duplicate-stage"],
)
def test_readiness_rejects_mismatches_and_duplicates(release_case, mismatch):
    case = release_case
    decisions = [
        case["import_stage"](stage) for stage in ("candidate", "artifact", "deployment")
    ]
    kwargs = {}
    if mismatch in ("run", "mixed-run"):
        with closing(connect(case["out"])) as db:
            other = Run(case["out"], db)
            other.finish("passed")
        if mismatch == "run":
            kwargs["run_id"] = other.path.name
        else:
            original = case["local"]["run_id"]
            case["local"]["run_id"] = other.path.name
            decisions[-1] = case["import_stage"]("deployment", run_id=other.path.name)
            case["local"]["run_id"] = original
    elif mismatch in ("policy", "mixed-policy"):
        private_write(case["policy"], case["policy"].read_bytes() + b"\n# new policy\n")
        if mismatch == "mixed-policy":
            decisions[-1] = case["import_stage"]("deployment")
    elif mismatch == "duplicate-id":
        decisions.append(decisions[0])
    else:
        decisions.append(case["evaluate"](stage="deployment"))
    before = evidence_state(case)
    assert case["readiness"](decisions, code=2, **kwargs)["decision"] == "BLOCKED"
    assert evidence_state(case) == before


@pytest.mark.parametrize(
    "change", ["pointer", "receipt", "key", "signature", "wrong-namespace"]
)
def test_readiness_rechecks_live_approval_and_signature(release_case, change):
    case = release_case
    decisions = [
        case["import_stage"](stage) for stage in ("candidate", "artifact", "deployment")
    ]
    path = case["published"]["artifact"]
    if change == "pointer":
        private_write(case["root"] / "current-service=artifact.sha256", b"f" * 64)
    elif change == "receipt":
        private_write(path, path.read_bytes() + b"\n")
        private_write(
            case["root"] / "current-service=artifact.sha256",
            digest(path.read_bytes()).encode(),
        )
    elif change == "key":
        case["public_key"].unlink()
    elif change == "signature":
        path.with_suffix(".json.sig").unlink()
    else:
        sign_receipt(path, case["key"], "other-evidence-namespace")
    before = evidence_state(case)
    assert case["readiness"](decisions, code=2)["decision"] == "BLOCKED"
    assert evidence_state(case) == before


@pytest.mark.parametrize("stage", ["artifact", "deployment"])
def test_readiness_accepts_one_required_release_stage(release_case, stage):
    case = release_case
    policy = (
        POLICY.replace('scope = "candidate"', f'scope = "{stage}"')
        .replace('id = "candidate"', f'id = "{stage}"', 1)
        .replace('producer = "checks"', f'producer = "{case["producer"]}"')
    )
    private_write(case["policy"], policy.encode())
    decision = case["import_stage"](stage)
    before = evidence_state(case)
    assert case["readiness"]([decision])["decision"] == "PASS"
    assert evidence_state(case) == before


def test_nonfixture_readiness_rejects_candidate_only_policy(evidence_case, factory):
    case = evidence_case
    decision = case["evaluate"]()
    before = evidence_state(case)
    result = json.loads(
        factory(
            "evidence",
            "readiness",
            case["local"]["run_id"],
            "--policy",
            case["policy"],
            "--decision",
            decision["decision_id"],
            "--json",
            code=2,
        )
    )
    assert result["decision"] == "BLOCKED"
    assert evidence_state(case) == before


def test_fixture_readiness_accepts_candidate_only_policy(evidence_case, factory):
    case = evidence_case
    case["root"] = case["out"] / "evidence-fixtures"
    case["root"].mkdir(mode=0o700)
    case["policy"] = case["root"] / "policy.toml"
    private_write(case["policy"], POLICY.encode())
    case["fixture"] = True
    case["receipt"]["simulated"] = True
    case["seal"]()
    decision = case["evaluate"]()
    before = evidence_state(case)
    result = json.loads(
        factory(
            "evidence",
            "readiness",
            case["local"]["run_id"],
            "--policy",
            case["policy"],
            "--decision",
            decision["decision_id"],
            "--fixture",
            "--json",
        )
    )
    assert result["decision"] == "PASS"
    assert result["simulated"] is True
    assert evidence_state(case) == before
