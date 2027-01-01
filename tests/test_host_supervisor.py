import json
import os
import signal
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

from software_factory import host_pr, host_registry, manager
from software_factory import manager_service as service


@pytest.fixture
def db():
    with manager.registry() as db:
        with db:
            db.execute("UPDATE settings SET paused=0")
            db.executemany(
                "INSERT INTO pr_targets(target,registration,paused,managed) VALUES(?,?,0,1)",
                [("sample/" + key, key) for key in "abc"],
            )
        yield db


def test_supervisor_preserves_gh_keyring_not_tokens(db, monkeypatch):
    for name in (
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_RUNTIME_DIR",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_CONFIG_DIR",
    ):
        monkeypatch.setenv(name, "synthetic")
    launch = Mock()
    monkeypatch.setattr(service.subprocess, "Popen", launch)
    service.pr_tick(db, {})
    env = launch.call_args.kwargs["env"]
    assert env["DBUS_SESSION_BUS_ADDRESS"] == env["XDG_RUNTIME_DIR"] == "synthetic"
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR"} & env.keys()


def test_restart_counts_inherited_lanes(db, monkeypatch):
    popen = subprocess.Popen
    processes = []

    def launch(command, **kwargs):
        assert command[-1] == str(os.getpid())
        assert kwargs["stderr"] == subprocess.DEVNULL
        proc = popen([sys.executable, "-c", "import signal; signal.pause()"], **kwargs)
        processes.append(proc)
        return proc

    monkeypatch.setattr(service.subprocess, "Popen", launch)
    try:
        original = {}
        service.pr_tick(db, original)
        assert set(original) == {"a", "b"}
        replacement = {}
        service.pr_tick(db, replacement)
        assert not replacement
        processes[0].kill()
        processes[0].wait(timeout=5)
        service.pr_tick(db, replacement)
        assert set(replacement) == {"c"}
    finally:
        for proc in processes:
            proc.kill()
            proc.wait(timeout=5)


def test_guard_detects_parent_loss_and_timeout():
    # The grandchild holds stdout until the kernel kills it on parent death.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, signal, time
from software_factory.manager_service import _guard_poll
parent = os.getpid()
r, w = os.pipe()
if os.fork():
    os.close(w)
    os.read(r, 1)
    os._exit(0)
_guard_poll(parent)
print(signal.alarm(10), flush=True)
os.write(w, b'1')
time.sleep(2)
print('survived')
""",
        ],
        capture_output=True,
        text=True,
        timeout=8,
        check=True,
    )
    assert result.stdout.strip() == "480"
    with pytest.raises(SystemExit):
        service.pr_child("missing", -1)
    expired = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, signal; from software_factory import manager_service as s; "
            "s._POLL_TIMEOUT = 1; s._guard_poll(os.getppid()); signal.pause()",
        ],
        timeout=8,
    )
    assert expired.returncode == -signal.SIGALRM


def test_launch_failure_is_not_contention(db, monkeypatch, capsys):
    proc = Mock()
    launch = Mock(side_effect=[BlockingIOError("private details"), proc])
    monkeypatch.setattr(service.subprocess, "Popen", launch)
    children = {}
    with service.lock(service.location("poll:a").with_suffix(".lock")):
        service.pr_tick(db, children)
    assert set(children) == {"c"}
    assert host_registry.get(db, "sample/a")["failures"] == 0
    row = host_registry.get(db, "sample/b")
    assert row["result"] == "launch_failed" and row["failures"] == 1
    assert row["due"] > row["finished"]
    assert json.loads(capsys.readouterr().err) == {
        "event": "pr_attention",
        "target": "sample/b",
        "pr": 0,
        "code": "launch_failed",
        "owner": "operator",
    }
    proc.poll.side_effect = [None, -signal.SIGKILL]
    service.pr_tick(db, children, stopping=time.monotonic())
    proc.kill.assert_called_once()
    service.pr_tick(db, children, stopping=time.monotonic())
    assert not children
    assert host_registry.get(db, "sample/c")["result"] == "interrupted"


def test_supervisor_reads_only_current_safe_decisions_once(db, capsys):
    row = host_registry.get(db, "sample/a")
    host_pr._record(db, row, 7, {}, "review", "reviewer")
    host_pr._record(db, row, 7, {"private": "secret"}, "failed", "author")
    host_pr._record(db, row, 8, {}, "untrusted\ntext", "operator")
    capsys.readouterr()  # Worker stderr is discarded by the real supervisor.
    service.pr_tick(db, {}, stopping=0)
    assert json.loads(capsys.readouterr().err) == {
        "event": "pr_attention",
        "target": "sample/a",
        "pr": 7,
        "code": "failed",
        "owner": "author",
    }
    with manager.registry() as restarted:
        service.pr_tick(restarted, {}, stopping=0)
    assert not capsys.readouterr().err
