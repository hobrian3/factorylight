"""Exercise installed, isolated PR workers against one private synthetic fleet."""

import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
from multiprocessing import Pipe
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from test_host_manager import HEAD, arm, cli, review
from test_host_manager import fleet as fleet

from software_factory import host_github, manager, manager_service
from software_factory import host_registry as store

# Keep the scheduler's isolated interpreter, arguments, environment and leases.
# Only the transport crosses the inherited socket. No server listens on a port.
_TRANSPORT = """
from multiprocessing.connection import Connection
from software_factory import downstream, host_github
pipe = Connection({fd})
def client(context, *, write=False):
    api = downstream.GitHub(context)
    def call(name, *args, **kwargs):
        api.calls += 1
        pipe.send((context, write, name, args, kwargs))
        return pipe.recv()
    api.request = lambda *a, **kw: call('request', *a, **kw)
    api.list_page = lambda *a: call('list_page', *a)
    return api
host_github.Client = client
"""


def review_in_new_process(owner):
    factory = Path(sys.executable).with_name("factory")
    # The advisory image exposes /app/src via a .pth file, without console scripts.
    command = (
        [factory]
        if factory.is_file()
        else [
            sys.executable,
            "-I",
            "-c",
            "from software_factory.cli import app; app(prog_name='factory')",
        ]
    )
    return json.loads(
        subprocess.check_output(
            [*command, "manager", "review", "--owner", owner, "--json"],
            env={k: os.environ[k] for k in ("HOME", "PATH", "XDG_STATE_HOME")},
        )
    )


@pytest.fixture
def schedule(fleet, monkeypatch):
    workers = {}
    children = {}
    applied, release = Barrier(2, timeout=20), Event()

    overlap = None

    def serve(pipe, barrier):
        clients = {}
        calls = 0
        with pipe:
            while True:
                try:
                    context, write, name, args, kwargs = pipe.recv()
                except EOFError:
                    return calls
                if calls == 0 and barrier:
                    barrier.wait()
                if write not in clients:
                    clients[write] = host_github.Client(context, write=write)
                calls += 1
                try:
                    reply = getattr(clients[write], name)(*args, **kwargs)
                except ValueError as exc:
                    assert kwargs.get("method") == "PUT" and str(exc) == "timeout"
                    applied.wait()
                    assert release.wait(20)
                    return calls
                pipe.send(reply)

    def launch(command, *, pass_fds=(), **kwargs):
        parent, child = Pipe()
        with child:
            original = command
            command = list(command)
            kwargs["stderr"] = subprocess.PIPE
            assert command[1:3] == ["-I", "-c"]
            command[3] = _TRANSPORT.format(fd=child.fileno()) + command[3]
            proc = subprocess.Popen(
                command,
                pass_fds=(*pass_fds, child.fileno()),
                **kwargs,
            )
        workers[proc] = pool.submit(serve, parent, overlap), original, kwargs
        return proc

    def tick(count):
        nonlocal overlap
        overlap = Barrier(count, timeout=15) if count > 1 else None
        with manager.registry() as db, redirect_stderr(StringIO()) as stream:
            # Advance eligibility, not the system clock or the grant lifetime.
            db.execute("UPDATE pr_targets SET due=0")
            db.commit()
            manager_service.pr_tick(db, children)
        assert not stream.getvalue()
        assert len(children) == count
        return [proc for proc, _ in children.values()]

    def finish(proc, *, killed=False):
        _, stderr = proc.communicate(timeout=20)
        assert proc.returncode == (-signal.SIGKILL if killed else 0), stderr
        return workers.pop(proc)[0].result(timeout=20)

    def compete(proc):
        _, command, kwargs = workers[proc]
        return launch(command, **kwargs)

    def reap():
        with manager.registry() as db, redirect_stderr(StringIO()) as stream:
            manager_service.pr_tick(db, children, stopping=time.monotonic())
        assert not children
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    monkeypatch.setattr(
        manager_service,
        "subprocess",
        SimpleNamespace(Popen=launch, DEVNULL=subprocess.DEVNULL),
    )
    with ThreadPoolExecutor() as pool:
        try:
            yield SimpleNamespace(
                tick=tick,
                finish=finish,
                compete=compete,
                reap=reap,
                applied=applied,
                release=release,
            )
        finally:
            if overlap:
                overlap.abort()
            applied.abort()
            release.set()
            for proc in workers:
                proc.kill()
                proc.communicate(timeout=20)


def test_scheduled_review_across_restarts(fleet, schedule):
    a, b = fleet(), fleet(74)
    for remote in (a, b):
        cli("resume", "--target", remote.target)
    cli("resume")
    runs = a.routes[f"commits/{HEAD}/check-runs?filter=all"]["check_runs"]
    runs[0].update(status="queued", conclusion=None)
    b.review["reviewDecision"] = "REVIEW_REQUIRED"
    b.routes["branches/main/protection"]["required_pull_request_reviews"][
        "required_approving_review_count"
    ] = 1

    def cycle(label):
        start = time.monotonic()
        workers = schedule.tick(2)
        assert workers[0].pid != workers[1].pid
        calls = [schedule.finish(proc) for proc in workers]
        print(
            f"{label}: scheduled workers {time.monotonic() - start:.3f}s, transport calls {calls}"
        )
        assert all(calls)
        with manager.registry() as db:
            assert sorted(calls) == [
                row[0]
                for row in db.execute(
                    "SELECT requests FROM pr_targets ORDER BY requests"
                )
            ]
        return schedule.reap()

    alerts = cycle("pending + review")
    assert [(e["event"], e["target"], e["owner"], e["pr"]) for e in alerts] == [
        ("pr_attention", b.target, "reviewer", 1)
    ]
    assert cycle("unchanged restart") == []
    # Read persisted state from a new process. Exercise each filter through
    # the same manager CLI in this process, without restarting for every flag.
    assert {item["target"]: item["code"] for item in review_in_new_process("all")} == {
        a.target: "pending",
        b.target: "reviewer",
    }
    (reviewer,) = review("reviewer")
    assert reviewer["url"] == f"https://github.com/{b.target}/pull/1"
    assert reviewer["head"] == HEAD and reviewer["next"] and not reviewer["stale"]
    assert not review("author") and not review("operator")

    runs[0].update(status="completed", conclusion="failure")
    b.review["reviewDecision"] = "APPROVED"
    user = dict(id=14, login="alice", type="User")
    b.routes["pulls/1/reviews"] = [
        dict(state="APPROVED", commit_id=HEAD, user=user, author_association="MEMBER")
    ]
    b.routes["collaborators/alice/permission"] = dict(user=user, permission="write")
    (alert,) = cycle("failure + approval")
    assert (alert["target"], alert["owner"]) == (a.target, "author")
    assert not review("reviewer")
    assert review("author")[0]["next"]
    runs[0]["conclusion"] = "success"
    assert cycle("checks repaired") == []
    assert {item["target"]: item["code"] for item in review("all")} == {
        a.target: "would_merge",
        b.target: "would_merge",
    }
    assert not a.writes and not b.writes


def test_lost_reply_during_competing_process(fleet, schedule):
    remote = fleet()
    arm(remote)
    remote.loss = "after"
    start = time.monotonic()
    (writer,) = schedule.tick(1)
    schedule.applied.wait()
    assert remote.merges == [1]
    with manager.registry() as db:
        assert store.pending(db, store.get(db, remote.target))
    # Bypass only dispatch, as if another worker already held the same work.
    rival = schedule.compete(writer)
    rival_calls = schedule.finish(rival)
    assert rival_calls == 0 and writer.poll() is None
    writer.kill()
    writer.wait(timeout=20)
    schedule.release.set()
    write_calls = schedule.finish(writer, killed=True)
    assert any(e["owner"] == "operator" for e in schedule.reap())
    (restart,) = schedule.tick(1)
    read_calls = schedule.finish(restart)
    assert not schedule.reap()
    print(
        f"lost reply + rival + restart: {time.monotonic() - start:.3f}s, transport calls {[write_calls, rival_calls, read_calls]}"
    )
    assert read_calls > 0 and len(remote.writes) == 1
    with manager.registry() as db:
        assert [r[0] for r in db.execute("SELECT outcome FROM pr_attempts")] == [
            "merged"
        ]
    assert not review_in_new_process("operator")
