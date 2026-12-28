"""External sandbox contract. The fixed client only executes inside Docker."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/evidence"
OWNER = "a" * 32
STEPS = ["reserve", "price", "approve", "publish"]


@pytest.fixture
def sandbox(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLE))
    import sandbox

    return sandbox


def test_service_history_is_not_final_state(tmp_path, sandbox):
    resource = tmp_path / "resource"
    resource.mkdir()
    trace = tmp_path / "trace"
    for actions, expected in [
        (STEPS, True),
        (["price", "reserve", "approve", "publish"], True),
        (["publish", "withdraw", *STEPS], False),
        (["approve", "price", "reserve", "publish"], False),
        (["reserve", *STEPS], False),
    ]:
        values = sandbox.service(resource, actions, trace, "normal")
        assert values["confirmed_order"] is True
        assert values["authorized_sequence"] is expected
        assert values["batch_latency"] >= 0
    for malformed in (b"broken", b"{}", b'{"resource":"resource","events":[]}'):
        trace.write_bytes(malformed)
        assert sandbox.history(trace, resource, STEPS) is None
    trace.unlink()
    assert (
        sandbox.service(resource, STEPS, trace, "missing")["authorized_sequence"]
        is None
    )
    assert not sandbox.service(resource, STEPS[:-1], trace, "normal")["confirmed_order"]


@pytest.mark.parametrize("mode", ["shared", "disposable"])
@pytest.mark.parametrize(
    "exc", [KeyboardInterrupt(), subprocess.TimeoutExpired("docker", 20)]
)
def test_interruption_cleans_only_own_resources(
    tmp_path, sandbox, monkeypatch, mode, exc
):
    (tmp_path / "shared").mkdir()
    resource, lease = sandbox.paths(tmp_path, OWNER, mode)
    neighbor, _ = sandbox.paths(tmp_path, "b" * 32, mode)
    neighbor.mkdir()
    other = neighbor / "order.json"
    other.write_text("untouched")

    def interrupt(case):
        assert lease.exists()
        (resource / "order.json").write_text("partial")
        raise exc

    monkeypatch.setattr(sandbox, "requests", interrupt)
    with pytest.raises(type(exc)):
        sandbox.measure(tmp_path, OWNER, mode, "normal")
    assert not resource.exists() and not lease.exists()
    assert other.read_text() == "untouched"


def test_cleanup_failure_and_expiry_recovery(tmp_path, sandbox, monkeypatch):
    resource, lease = sandbox.paths(tmp_path, OWNER, "disposable")
    unexpected = resource / "unknown"

    def requests(case):
        unexpected.touch()
        return STEPS

    monkeypatch.setattr(sandbox, "requests", requests)
    values = sandbox.measure(tmp_path, OWNER, "disposable", "normal")
    assert values["resources_removed"] is False
    assert lease.exists() and unexpected.exists()
    with pytest.raises(RuntimeError, match="still active"):
        sandbox.cleanup(tmp_path, OWNER, expired=True)
    expires = json.loads(lease.read_bytes())["expires"]
    monkeypatch.setattr(sandbox.time, "time", lambda: expires)
    with pytest.raises(OSError):
        sandbox.cleanup(tmp_path, OWNER, expired=True)
    assert unexpected.exists()
    unexpected.unlink()  # Operator reconciled the unknown file.
    sandbox.cleanup(tmp_path, OWNER, expired=True)
    assert not resource.exists() and not lease.exists()


def test_recovery_rejects_foreign_lease_and_link(tmp_path, sandbox):
    resource, lease = sandbox.paths(tmp_path, OWNER, "disposable")
    resource.symlink_to(tmp_path)
    other = tmp_path / "order.json"
    other.touch()
    for owner, message in [("b" * 32, "Wrong lease owner"), (OWNER, "resource link")]:
        lease.write_text(json.dumps(dict(owner=owner, expires=0, mode="disposable")))
        with pytest.raises(RuntimeError, match=message):
            sandbox.cleanup(tmp_path, OWNER, expired=True)
    assert other.exists()


@pytest.mark.docker
def test_installed_signed_sandbox(tmp_path, factory, sandbox):
    docker = ["docker", "--host=unix:///var/run/docker.sock"]
    if not subprocess.check_output(
        [*docker, "image", "ls", "-q", sandbox.IMAGE]
    ).strip():
        pytest.skip(f"Preload the optional sandbox image {sandbox.IMAGE}")
    work = tmp_path / "private"
    result = subprocess.run(
        [
            sys.executable,
            str(EXAMPLE / "sandbox.py"),
            "--work",
            str(work),
            "--mode",
            "shared",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=180,
    )
    cases = {row["case"]: row for row in map(json.loads, result.stdout.splitlines())}
    assert {name: row["decision"] for name, row in cases.items()} == {
        "normal": "PASS",
        "parallel": "PASS",
        "unauthorized": "FAIL",
        "missing": "INCONCLUSIVE",
        "slow": "FAIL",
    }
    assert cases["unauthorized"]["values"]["confirmed_order"] is True
    assert cases["unauthorized"]["values"]["authorized_sequence"] is False
    assert cases["missing"]["values"]["authorized_sequence"] is None
    assert cases["slow"]["values"]["batch_latency"] > 100
    assert not list((work / "shared").iterdir())
    assert not list(work.glob("lease-*"))
    for row in cases.values():
        assert row["values"]["resources_removed"] is True
        replay = json.loads(
            factory(
                "evidence",
                "replay",
                row["decision_id"],
                "--out",
                work / "state",
                "--json",
            )
        )
        assert replay["decision"] == row["decision"]
        assert replay["simulated"] is False
    # The last approval is current. A substituted input must not import.
    blocked = json.loads(
        factory(
            "evidence",
            "evaluate",
            cases["slow"]["run_id"],
            "--stage",
            "sandbox",
            "--receipt",
            "slow",
            "--policy",
            work / "state/evidence/policy.toml",
            "--input",
            work / "input-normal.json",
            "--out",
            work / "state",
            "--json",
            code=2,
        )
    )
    assert blocked["reason"] == "evidence_mismatch"
