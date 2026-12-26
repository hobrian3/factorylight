#!/usr/bin/env python3
"""Run with python3 examples/evidence/demo.py [--work NEW_PRIVATE_DIRECTORY].

Requires installed factory, Git, Docker, and the python:3.12-slim image.
Default: disposable state. --work: retain private synthetic evidence.
Candidates run only in Docker. No models, deployment, or GitHub writes.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

CODES = {"PASS": 0, "FAIL": 1, "BLOCKED": 2, "INCONCLUSIVE": 3}
POLICY = """version = 1
target = "events"
[[stages]]
id = "artifact"
scope = "artifact"
producer = "demo"
max_age_seconds = 3600
[[stages.checks]]
id = "ready"
metric = "ready"
operator = "eq"
threshold = true
unit = "boolean"
required = true
[[stages]]
id = "deployment"
scope = "deployment"
producer = "demo"
max_age_seconds = 3600
[[stages.checks]]
id = "latency"
metric = "latency"
operator = "lte"
threshold = 250
unit = "ms"
required = true
min_samples = 100
min_window_seconds = 300
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(*args, code=0):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True)
    require(
        result.returncode == code,
        f"{args}: expected exit {code}, got "
        f"{result.returncode}\n{result.stdout}\n{result.stderr}",
    )
    return result.stdout


def factory(*args, code=0):
    return json.loads(command("factory", *args, code=code))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
    path.chmod(0o600)


def emit(**data):
    print(json.dumps(data, sort_keys=True), flush=True)


def prepare_runs(work):
    events = Path(__file__).resolve().parents[1] / "events"
    repo = work / "repo"
    shutil.copytree(events / "repo", repo)
    command("git", "init", "-q", repo)
    command("git", "-C", repo, "add", ".")
    identity = "-c user.name=Example -c user.email=example@example.invalid"
    command("git", "-C", repo, *identity.split(), "commit", "-qm", "baseline")
    processor = repo / "processor.py"
    original = processor.read_bytes()
    repaired = json.loads((events / "fixtures/2.json").read_text())["files"][0]
    require(repaired["path"] == "processor.py", "Unexpected fixture path")
    processor.write_text(repaired["content"])
    verification = events / "verification.toml"
    options = ["--repo", repo, "--verification", verification]
    verified = factory("verify", *options, "--json")
    require(verified["status"] == "passed", "Working edit did not pass")
    require(
        command("git", "-C", repo, "diff", "--name-only").strip() == "processor.py",
        "Expected an uncommitted working edit",
    )
    emit(scenario="working-edit", run_id=verified["run_id"], status="passed")
    processor.write_bytes(original)
    require(
        not command("git", "-C", repo, "status", "--porcelain").strip(),
        "Managed task needs the clean baseline",
    )
    options += ["--task", events / "task.toml", "--fixtures", events / "fixtures"]
    command("factory", "run", "--demo", *options, "--max-retries", "1")
    managed = [
        r for r in factory("status", "--json") if r["run_id"] != verified["run_id"]
    ]
    require(len(managed) == 1, "Expected exactly one managed run")
    run_id = managed[0]["run_id"]
    report = factory("inspect", run_id)
    require(report["status"] == "passed", "Managed task did not pass")
    require(
        [a["status"] for a in report["attempts"]] == ["failed", "passed"],
        "Expected a failed proposal followed by a verified repair",
    )
    emit(scenario="scripted-repair", run_id=run_id, status="passed", attempts=2)
    return verified["run_id"], run_id


def checked_run(run_id, home):
    report = factory("inspect", run_id)
    raw = (home / run_id / "manifest.json").read_bytes()
    require(sha(raw) == report["manifest_sha256"], "Manifest digest differs")
    manifest = json.loads(raw)
    require(manifest["run_id"] == run_id, "Manifest run differs")
    require(
        manifest["candidate_sha256"]
        == report.get("candidate_sha256", manifest["candidate_sha256"]),
        "Candidate differs",
    )
    require(manifest["attempt"] == report["attempts"][-1]["number"], "Attempt differs")
    return report, manifest


def demonstrate(work):
    home = work / "state"
    home.mkdir(mode=0o700)
    fixtures = home / "evidence-fixtures"
    fixtures.mkdir(mode=0o700)
    os.environ.update(
        FACTORY_HOME=str(home),
        NO_COLOR="1",
        FACTORY_UPDATE_CHECK="0",
        FACTORY_OFFLINE="1",
    )
    command("factory", "evidence", "evaluate", "--help")
    local, managed = prepare_runs(work)
    policy = fixtures / "policy.toml"
    write(policy, POLICY.encode())
    end = datetime.now(timezone.utc).replace(microsecond=0)

    def stamp(seconds):
        return (end - timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")

    scenarios = [
        ("artifact-true", local, True, 1, 300, False, "PASS"),
        ("artifact-false", local, False, 1, 300, False, "FAIL"),
        ("repaired-artifact", managed, True, 1, 300, False, "PASS"),
        ("latency-boundary", managed, 250, 100, 300, False, "PASS"),
        ("latency-over", managed, 251, 100, 300, False, "FAIL"),
        ("insufficient-samples", managed, 250, 99, 300, False, "INCONCLUSIVE"),
        ("insufficient-window", managed, 250, 100, 299, False, "INCONCLUSIVE"),
        ("running-digest-mismatch", managed, 250, 100, 300, True, "BLOCKED"),
    ]
    for index, (name, run_id, value, samples, duration, mismatch, verdict) in enumerate(
        scenarios
    ):
        report, manifest = checked_run(run_id, home)
        artifact = type(value) is bool
        stage = "artifact" if artifact else "deployment"
        metric = "ready" if artifact else "latency"
        unit = "boolean" if artifact else "ms"
        common = dict(version=1, target="events", stage=stage, producer="demo")
        common["subject_id"] = f"{stage}-demo"
        observation = dict(check_id=metric, metric=metric, status="measured")
        observation.update(value=value, unit=unit, samples=samples)
        observation.update(window_start=stamp(duration), window_end=stamp(0))
        evidence = dict(common, observations=[observation])
        evidence_path = work / f"evidence-{index}.json"
        write(evidence_path, evidence)
        receipt_id = f"receipt-{index}"
        artifact_digest = sha(b"synthetic artifact, not a deployed image\n")
        receipt = dict(common, receipt_id=receipt_id, run_id=run_id, simulated=True)
        receipt.update(
            repository_id=report["repository_id"], attempt=manifest["attempt"]
        )
        receipt.update(manifest_sha256=report["manifest_sha256"])
        receipt.update(candidate_sha256=manifest["candidate_sha256"])
        receipt.update(policy_sha256=sha(policy.read_bytes()))
        receipt.update(evidence_sha256=sha(evidence_path.read_bytes()))
        receipt.update(artifact_sha256=artifact_digest, build_ref="build-demo")
        if not artifact:
            receipt.update(
                environment="demo",
                deployment_id=common["subject_id"],
                running_sha256=sha(b"different") if mismatch else artifact_digest,
                deployment_start=stamp(301),
            )
        path = fixtures / f"{receipt_id}.json"
        write(path, receipt)
        write(
            fixtures / f"current-events={stage}.sha256", sha(path.read_bytes()).encode()
        )
        options = ["--policy", policy, "--stage", stage, "--receipt", receipt_id]
        options += ["--input", evidence_path, "--fixture", "--json"]
        result = factory("evidence", "evaluate", run_id, *options, code=CODES[verdict])
        decision_id = result.get("decision_id")
        require(
            bool(decision_id) == (verdict != "BLOCKED"), "Decision ID contract differs"
        )
        for operation in ("evaluate", "inspect", "replay"):
            if operation != "evaluate":
                if not decision_id:
                    continue
                # Historical inspect/replay return zero, not current acceptance.
                saved = factory(
                    "evidence", operation, decision_id, "--fixture", "--json"
                )
                require(saved["decision_id"] == decision_id, "Decision ID changed")
                require(saved["checks"] == result["checks"], "Check results changed")
            else:
                saved = result
            require(saved["decision"] == verdict, f"{name}: decision differs")
            require(saved["simulated"] is True, "Missing simulation label")
            summary = dict(scenario=name, operation=operation, run_id=run_id)
            summary.update(decision_id=decision_id, decision=verdict, simulated=True)
            if verdict == "BLOCKED":
                require(bool(saved.get("reason")), "Missing blocked reason")
                emit(**summary, reason=saved["reason"])
            else:
                require(isinstance(saved["checks"], list), "Missing checks")
                emit(**summary, checks=saved["checks"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work", type=Path, help="New directory for retained private evidence"
    )
    args = parser.parse_args()
    os.umask(0o077)
    if args.work:
        work = args.work.expanduser().resolve()
        work.mkdir(mode=0o700, parents=True, exist_ok=False)
        emit(work=str(work), retained=True)
        demonstrate(work)
    else:
        with tempfile.TemporaryDirectory(prefix="factory-evidence-") as directory:
            demonstrate(Path(directory))


if __name__ == "__main__":
    main()
