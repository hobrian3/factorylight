"""Exercise signed artifact evidence against a private synthetic order service.

Run: python3 examples/evidence/sandbox.py --work NEW_DIRECTORY
Recover an abandoned lease after 60 seconds: repeat with --recover RUN_ID.
Only use work directories created by this trusted example, outside the target.
"""

import argparse
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from demo import CODES, checked_run, command, emit, factory, require, sha, write

IMAGE = "software-factory-self:0.19.0"
POLICY = Path(__file__).with_name("sandbox-policy.toml")
# This fixed client requests operations. It cannot report outcomes or access state.
CLIENT = b"""import json, sys
case = json.load(sys.stdin)
steps = ["reserve", "price"]
if case == "parallel":
    steps.reverse()
if case == "unauthorized":
    steps = ["publish", "withdraw"] + steps
print(json.dumps(steps + ["approve", "publish"]))
"""
CASES = {
    "normal": "PASS",
    "parallel": "PASS",
    "unauthorized": "FAIL",
    "missing": "INCONCLUSIVE",
    "slow": "FAIL",
}


def verify_client(work):
    repo = work / "repo"
    repo.mkdir()
    client = repo / "client.py"
    client.write_text("print('[]')\n")
    command("git", "init", "-q", repo)
    command("git", "-C", repo, "add", "client.py")
    command(
        "git",
        "-C",
        repo,
        "-c",
        "user.name=Example",
        "-c",
        "user.email=example@example.invalid",
        "commit",
        "-qm",
        "baseline",
    )
    client.write_bytes(CLIENT)
    spec = work / "verification.toml"
    spec.write_text(
        f'image = "{IMAGE}"\ncommand = ["python", "-IB", "client.py"]\n'
        'tests = "test_client.py"\ntimeout_seconds = 60\n'
    )
    (work / "test_client.py").write_text(
        'def test_client(execute):\n    assert execute("normal")[-1] == "publish"\n'
    )
    result = factory("verify", "--repo", repo, "--verification", spec, "--json")
    require(
        result["status"] == "passed" and client.read_bytes() == CLIENT, "Client changed"
    )
    return checked_run(result["run_id"], work / "state")


def requests(case):
    # No mounts, inherited secrets or access to the verifier. Bound even a detached run.
    result = subprocess.run(
        [
            "docker",
            "--host=unix:///var/run/docker.sock",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=65534:65534",
            "--pids-limit=16",
            "--memory=64m",
            "-i",
            IMAGE,
            "timeout",
            "-k",
            "1",
            "10",
            "python",
            "-IB",
            "-c",
            CLIENT.decode(),
        ],
        input=json.dumps(case).encode(),
        capture_output=True,
        timeout=20,
        check=True,
    )
    actions = json.loads(result.stdout)
    require(isinstance(actions, list) and len(actions) <= 16, "Bad request batch")
    return actions


def authorized(events):
    # Reserve and price are independent. Both must precede approval and publication.
    return (
        len(events) == 4
        and set(events[:2]) == {"reserve", "price"}
        and events[2:] == ["approve", "publish"]
    )


def history(trace, resource, journal):
    # The service alone owns this log. Reject stale, truncated or replaced records.
    try:
        if trace.is_symlink():
            return None
        record = json.loads(trace.read_bytes())
    except (OSError, ValueError):
        return None
    if record != {"resource": resource.name, "events": journal}:
        return None
    return authorized(record["events"])


def service(resource, actions, trace, case):
    start = time.perf_counter_ns()
    state = {"published": False}
    journal = []
    for action in actions:
        if action in ("reserve", "price", "approve"):
            state[action] = True
        elif action in ("publish", "withdraw"):
            state["published"] = action == "publish"
        else:
            raise ValueError("Unknown operation")
        write(resource / "order.json", state)
        journal.append(action)
    if case == "slow":
        time.sleep(0.15)  # Inject a service delay, not a fabricated metric.
    elapsed = (time.perf_counter_ns() - start) / 1_000_000
    if case != "missing":
        write(trace, dict(resource=resource.name, events=journal))
    expected = dict(reserve=True, price=True, approve=True, published=True)
    return {
        "confirmed_order": state == expected,
        "authorized_sequence": history(trace, resource, journal),
        "batch_latency": elapsed,
    }


def paths(work, owner, mode):
    require(re.fullmatch("[0-9a-f]{32}", owner), "Invalid run ID")
    require(mode in ("shared", "disposable"), "Invalid sandbox mode")
    parent = work / "shared" if mode == "shared" else work
    require(not parent.is_symlink(), "Unexpected service link")
    return parent / f"orders-{owner}", work / f"lease-{owner}.json"


def cleanup(work, owner, *, expired=False):
    _, lease = paths(work, owner, "disposable")
    require(not lease.is_symlink(), "Unexpected lease link")
    record = json.loads(lease.read_bytes())
    require(record["owner"] == owner, "Wrong lease owner")
    if expired:
        require(time.time() >= record["expires"], "Lease still active")
    resource, _ = paths(work, owner, record["mode"])
    require(not resource.is_symlink(), "Unexpected resource link")
    if resource.exists():
        (resource / "order.json").unlink(missing_ok=True)
        resource.rmdir()  # Never recursively remove unrecognized resources.
    lease.unlink()


def measure(work, owner, mode, case):
    resource, lease = paths(work, owner, mode)
    trace = work / f"trace-{case}.json"
    require(not trace.exists() and not trace.is_symlink(), "Refusing to reuse a trace")
    resource.mkdir(mode=0o700)
    try:
        with lease.open("x") as file:
            json.dump(dict(owner=owner, mode=mode, expires=time.time() + 60), file)
    except BaseException:
        resource.rmdir()
        raise
    try:
        values = service(resource, requests(case), trace, case)
    finally:
        try:
            cleanup(work, owner)
        except OSError:
            emit(cleanup="failed", recovery_run_id=owner)
            cleaned = False
        else:
            cleaned = True
    return values | {"resources_removed": cleaned}


def stamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def assess(work, report, manifest, key, case, values, start):
    folder = work / "state/evidence"
    policy = folder / "policy.toml"
    common = dict(
        version=1,
        target="orders",
        stage="sandbox",
        producer="local-orders",
        subject_id="client-" + sha(CLIENT),
    )
    observations = []
    end = stamp()
    for check, metric in (
        ("behavior", "confirmed_order"),
        ("history", "authorized_sequence"),
        ("performance", "batch_latency"),
        ("cleanup", "resources_removed"),
    ):
        item = dict(check_id=check, metric=metric, status="unavailable")
        if values[metric] is not None:
            item.update(
                status="measured",
                value=values[metric],
                samples=1,
                unit="ms" if check == "performance" else "boolean",
                window_start=start,
                window_end=end,
            )
        observations.append(item)
    data = work / f"input-{case}.json"
    write(data, dict(common, observations=observations))
    receipt = folder / f"{case}.json"
    write(
        receipt,
        dict(
            common,
            receipt_id=case,
            simulated=False,
            repository_id=report["repository_id"],
            run_id=report["run_id"],
            attempt=manifest["attempt"],
            candidate_sha256=manifest["candidate_sha256"],
            manifest_sha256=report["manifest_sha256"],
            policy_sha256=sha(policy.read_bytes()),
            evidence_sha256=sha(data.read_bytes()),
            artifact_sha256=sha(CLIENT),
            build_ref="client-" + sha(CLIENT),
        ),
    )
    command(
        "ssh-keygen",
        "-Y",
        "sign",
        "-f",
        key,
        "-n",
        "software-factory-evidence-v1",
        receipt,
    )
    # This private walkthrough models both roles. Never install into operator state.
    write(folder / "current-orders=sandbox.sha256", sha(receipt.read_bytes()).encode())
    expected = CASES[case] if values["resources_removed"] else "FAIL"
    result = factory(
        "evidence",
        "evaluate",
        report["run_id"],
        "--stage",
        "sandbox",
        "--policy",
        policy,
        "--receipt",
        case,
        "--input",
        data,
        "--json",
        code=CODES[expected],
    )
    require(result["decision"] == expected, "Unexpected verdict")
    emit(
        case=case,
        run_id=report["run_id"],
        decision=expected,
        decision_id=result["decision_id"],
        values=values,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument(
        "--mode", choices=["disposable", "shared"], default="disposable"
    )
    parser.add_argument("--recover", metavar="RUN_ID")
    args = parser.parse_args()
    os.umask(0o077)
    work = args.work.absolute()
    if args.recover:
        cleanup(work, args.recover, expired=True)
        return
    work.mkdir(mode=0o700)
    if args.mode == "shared":
        (work / "shared").mkdir()
    folder = work / "state/evidence"
    folder.mkdir(parents=True)
    os.environ.update(
        FACTORY_HOME=str(work / "state"),
        FACTORY_OFFLINE="1",
        FACTORY_UPDATE_CHECK="0",
        NO_COLOR="1",
    )
    report, manifest = verify_client(work)
    write(folder / "policy.toml", POLICY.read_bytes())
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        key = Path(temp) / "private"
        command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
        write(
            folder / f"producer-{sha(b'local-orders')}.pub",
            key.with_suffix(".pub").read_bytes(),
        )
        for case in CASES:
            start = stamp()
            values = measure(work, report["run_id"], args.mode, case)
            assess(work, report, manifest, key, case, values, start)
            require(values["resources_removed"], "Recover sandbox before retry")


if __name__ == "__main__":
    main()
