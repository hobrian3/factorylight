import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, call

import pytest

from software_factory import manager
from software_factory import manager_service as service


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(service, "launch", Mock(side_effect=AssertionError))
    with manager.registry() as db:
        with db:
            db.execute("UPDATE settings SET paused=0, jobs=2, interval=10")
        yield db


def register(db, *targets, jobs=1):
    with db:
        db.executemany(
            """INSERT INTO repos(key,target,jobs,timeout,paused)
            VALUES(?,?,?,30,0)""",
            [(target, target, jobs) for target in targets],
        )


def test_concurrent_reservations_share_capacity(db):
    register(db, "a", "b", "c")
    ready = Barrier(3, timeout=5)

    def reserve(_):
        with manager.registry() as other:
            ready.wait()
            return service.reserve(other, 100)

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(reserve, range(3)))
    assert {row["target"]: row["slots"] for row in rows} == {"a": 1, "b": 1, "c": 0}
    assert service.reserve(db, 100) is None


def test_waiting_poll_gets_next_turn_before_repeat_work(db):
    register(db, "a", "b", "c", jobs=3)
    first = service.reserve(db, 100)
    assert (first["target"], first["slots"]) == ("a", 2)
    for target in ("b", "c"):
        poll = service.reserve(db, 101)
        assert (poll["target"], poll["slots"]) == (target, 0)
        service.finish(db, poll, "polled", 101)
    assert service.reserve(db, 102) is None
    service.finish(db, first, "complete", 102)
    second = service.reserve(db, 103)
    assert (second["target"], second["slots"]) == ("b", 2)
    service.finish(db, second, "complete", 104)
    third = service.reserve(db, 115)
    assert (third["target"], third["slots"]) == ("c", 2)


def test_pause_and_poll_limit(db):
    register(db, *"abcdefgh")
    manager.switch("a", True)
    manager.switch(None, True)
    assert service.reserve(db, 100) is None
    manager.switch(None, False)
    rows = [service.reserve(db, 100) for _ in range(6)]
    assert [row["target"] for row in rows] == list("bcdefg")
    assert [row["slots"] for row in rows] == [1, 1, 0, 0, 0, 0]
    assert service.reserve(db, 100) is None


def test_recovery_preserves_live_lease_and_ignores_stale_completion(db):
    register(db, "a", jobs=2)
    old = service.reserve(db, 100)
    with service.lock(service.location("a").with_suffix(".lock")):
        service.recover(db, {})
        assert manager.lookup(db, "a")["token"] == old["token"]
        assert service.reserve(db, 110) is None
    service.recover(db, {})
    row = manager.lookup(db, "a")
    assert (row["result"], row["slots"], row["token"]) == ("interrupted", 0, None)
    assert service.reserve(db, row["due"] - 1) is None
    new = service.reserve(db, row["due"])
    assert new["token"] != old["token"]
    service.finish(db, old, "complete", row["due"] + 1)
    assert manager.lookup(db, "a")["token"] == new["token"]


def test_launch_and_worker_failures_back_off_independently(db, monkeypatch):
    register(db, *"abcd")
    clock = Mock()
    clock.time.return_value = clock.monotonic.return_value = 100
    monkeypatch.setattr(service, "time", clock)
    processes = [Mock() for _ in range(3)]
    retry = Mock()
    service.launch.side_effect = [OSError(), *processes, retry]
    active = {}
    service.tick(db, active, None)
    assert set(active) == {"b", "c", "d"}
    for proc, code in zip(processes, (1, 75, 0), strict=True):
        proc.poll.return_value = code
    service.tick(db, active, None)
    assert set(active) == {"d"}
    assert manager.lookup(db, "d")["slots"] == 1
    retry.poll.return_value = 0
    service.tick(db, active, None)
    assert not active
    assert [
        tuple(row)
        for row in db.execute("SELECT result,failures,due FROM repos ORDER BY target")
    ] == [
        ("launch_failed", 1, 120),
        ("failed", 1, 120),
        ("busy", 1, 120),
        ("complete", 0, 110),
    ]
    assert service.reserve(db, 110)["target"] == "d"


@pytest.mark.parametrize("stopping", [None, 110])
def test_timeout_and_shutdown_escalate_after_grace(db, monkeypatch, stopping):
    register(db, "a")
    clock = Mock()
    clock.monotonic.return_value = clock.time.return_value = 100
    monkeypatch.setattr(service, "time", clock)
    kill = Mock()
    monkeypatch.setattr(service.os, "killpg", kill)
    proc = Mock(pid=123)
    proc.poll.return_value = None
    service.launch.side_effect = [proc]
    active = {}
    service.tick(db, active, None)
    if stopping:
        register(db, "b")
    deadline = stopping or 130
    for now in (deadline - 1, deadline, deadline + 4, deadline + 5):
        clock.monotonic.return_value = now
        service.tick(db, active, None, stopping)
        if now < deadline:
            kill.assert_not_called()
        elif now < deadline + 5:
            kill.assert_called_once_with(proc.pid, signal.SIGTERM)
    assert kill.call_args_list == [
        call(proc.pid, signal.SIGTERM),
        call(proc.pid, signal.SIGKILL),
    ]
    proc.poll.return_value = -signal.SIGKILL
    service.tick(db, active, None, stopping)
    assert not active
    assert manager.lookup(db, "a")["result"] == "timeout"
    service.launch.assert_called_once()


def test_empty_supervisor_singleton_and_sigterm(tmp_path):
    state = tmp_path / "xdg"
    assert manager.database().is_relative_to(state)
    with manager.registry() as db:
        assert not db.execute("SELECT 1 FROM repos").fetchone()
        assert db.execute("SELECT paused FROM settings").fetchone()[0]
    env = {
        "HOME": str(tmp_path),
        "XDG_STATE_HOME": str(state),
        "PYTHONPATH": str(Path(manager.__file__).parents[1]),
    }
    command = [
        sys.executable,
        "-c",
        "from software_factory.cli import app; app()",
        "manager",
        "serve",
    ]
    with subprocess.Popen(command, env=env, cwd=tmp_path) as proc:
        try:
            deadline = time.monotonic() + 10
            while not service.running():
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.02)
            other = subprocess.run(
                command,
                env=env,
                cwd=tmp_path,
                timeout=10,
                capture_output=True,
                text=True,
            )
            assert other.returncode == 2
            assert "Manager already running" in other.stderr
            proc.terminate()
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    assert not service.running()
