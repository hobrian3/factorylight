import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from test_issue_delivery import installed_providers as installed_providers
from test_issue_delivery import planning_policy as planning_policy

from software_factory import manager, observations
from software_factory import manager_control as control
from software_factory.agents import loopback, pi
from software_factory.agents.roles import ROLES
from software_factory.models import Proposal


@pytest.fixture
def db(tmp_path, monkeypatch, repo, planning_policy):
    path = tmp_path / "manager #1.sqlite"
    _, policy = planning_policy
    observations.home().mkdir(mode=0o700, exist_ok=True)
    _, _, pin, verification = manager.inspect_inputs(repo, policy)
    monkeypatch.setenv("FACTORY_MANAGER_DB", str(path))
    monkeypatch.setenv("FACTORY_MANAGER_ID", "a")
    monkeypatch.setenv("FACTORY_MANAGER_TOKEN", "cycle")
    db = sqlite3.connect(path, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(
        """
        CREATE TABLE settings(id INTEGER PRIMARY KEY, paused INTEGER, daily_calls INTEGER DEFAULT 0);
        CREATE TABLE repos(key TEXT PRIMARY KEY, paused INTEGER, daily_calls INTEGER DEFAULT 0,
                           token TEXT, policy TEXT, pin TEXT, repo TEXT, verification TEXT,
                           result TEXT DEFAULT 'running');
        INSERT INTO settings(id, paused) VALUES(1, 0);
        INSERT INTO repos(key, paused) VALUES('a', 0), ('b', 0);
        """
        + control.SCHEMA
    )
    db.execute(
        "UPDATE repos SET token='cycle', policy=?, pin=?, repo=?, verification=?",
        (str(policy), pin, str(repo), verification),
    )
    try:
        yield db
    finally:
        db.close()


def test_unmanaged_and_incomplete_configuration(db, monkeypatch, tmp_path):
    monkeypatch.delenv("FACTORY_MANAGER_ID")
    with pytest.raises(ValueError):
        control.reserve("planner")
    monkeypatch.delenv("FACTORY_MANAGER_DB")
    monkeypatch.delenv("FACTORY_MANAGER_TOKEN")
    assert not control.managed()
    control.check_active()
    control.reserve("planner")
    monkeypatch.setenv("FACTORY_MANAGER_ID", "a")
    for path in (None, "relative", str(tmp_path / "missing")):
        if path:
            monkeypatch.setenv("FACTORY_MANAGER_DB", path)
        assert control.managed()
        with pytest.raises(ValueError):
            control.check_active()
    assert not (tmp_path / "missing").exists()
    assert control.usage(db)["total"] == 0


def test_limits_and_rollover(db, monkeypatch):
    monkeypatch.setattr(control, "_today", lambda: "2026-01-01")
    control.check_active()
    with pytest.raises(ValueError, match="global"):
        control.reserve("planner")
    db.execute("UPDATE settings SET daily_calls=2")
    with pytest.raises(ValueError, match="repository"):
        control.reserve("planner")
    db.execute("UPDATE repos SET daily_calls=1")
    control.reserve("planner")
    with pytest.raises(ValueError, match="repository"):
        control.reserve("implementer")
    monkeypatch.setenv("FACTORY_MANAGER_ID", "b")
    control.reserve("implementer")
    db.execute("DELETE FROM repos WHERE key='a'")
    db.execute("UPDATE repos SET daily_calls=2")
    with pytest.raises(ValueError, match="global"):
        control.reserve("reviewer")
    assert control.usage(db, "b")["total"] == 1
    assert control.usage(db) == dict(
        day="2026-01-01", total=2, roles=dict(planner=1, implementer=1, reviewer=0)
    )
    monkeypatch.setattr(control, "_today", lambda: "2026-01-02")
    control.reserve("reviewer")
    assert control.usage(db)["total"] == 1


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE settings SET paused=1",
        "UPDATE repos SET paused=1",
        "DELETE FROM repos",
        "UPDATE repos SET token='new'",
        "UPDATE repos SET token=NULL",
        "UPDATE repos SET result='stopping'",
        "missing_token",
        "policy",
    ],
)
def test_dispatch_rechecks_registration(db, monkeypatch, tmp_path, change):
    monkeypatch.setenv("FACTORY_MANAGER_TOKEN", "cycle")
    db.executescript(
        "UPDATE settings SET daily_calls=1; UPDATE repos SET daily_calls=1;"
    )
    control.check_active()
    if change == "missing_token":
        monkeypatch.delenv("FACTORY_MANAGER_TOKEN")
    elif change == "policy":
        (tmp_path / "grant.toml").write_bytes(b"modified")
    else:
        db.execute(change)
    with pytest.raises(ValueError):
        control.check_active()
    with pytest.raises(ValueError):
        control.reserve("planner")
    assert control.usage(db)["total"] == 0


@pytest.mark.parametrize(
    "role,provider", [(r, p) for r, providers in ROLES.items() for p in providers]
)
def test_adapter_timeout_and_retry(db, monkeypatch, tmp_path, role, provider):
    db.executescript(
        "UPDATE settings SET daily_calls=2; UPDATE repos SET daily_calls=2;"
    )
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "synthetic")
    calls = []

    def timeout(*args, **kwargs):
        calls.append(provider)
        assert control.usage(db)["roles"][role] == len(calls)
        raise subprocess.TimeoutExpired(provider, 1)

    run = subprocess.run
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: run(cmd, **kw) if cmd[0] == "git" else timeout(cmd, **kw),
    )
    monkeypatch.setattr(loopback, "execute", timeout)
    monkeypatch.setattr(pi, "runtime", lambda out: (tmp_path, tmp_path, 1234, {}))
    adapter = ROLES[role][provider]
    if provider == "external":
        from software_factory.agents import external

        monkeypatch.setattr(external, "_load", lambda *args, **kwargs: "a" * 64)
        monkeypatch.setattr(external, "execute", timeout)
        agent = adapter("fixture@" + "a" * 64)
    elif provider == "piccolo":
        from software_factory.agents import piccolo

        identity = dict(
            node=str(tmp_path / "node"), cli=str(tmp_path / "cli"), port=1234
        )
        monkeypatch.setattr(piccolo, "runtime", lambda out: identity)
        agent = adapter("local", out=tmp_path, approved=identity)
    elif provider == "pi":
        agent = adapter("local", out=tmp_path, approved={})
    else:
        agent = adapter()
    request = SimpleNamespace(task=True, verification={}, model_dump_json=lambda: "{}")

    def dispatch():
        if role == "planner":
            agent.invoke("plan", Proposal, 1)
        elif role == "implementer":
            agent.propose(request, 1)
        else:
            agent.review(request, 1)

    for _ in range(2):
        with pytest.raises(subprocess.TimeoutExpired):
            dispatch()
    with pytest.raises(ValueError, match="budget exhausted"):
        dispatch()
    assert calls == [provider, provider]
    assert control.usage(db)["total"] == 2


def test_workers_share_atomic_budget(db, monkeypatch):
    db.executescript(
        "UPDATE settings SET daily_calls=2; UPDATE repos SET daily_calls=3;"
    )
    monkeypatch.setenv("FACTORY_MANAGER_TOKEN", "cycle")
    code = """
from software_factory import manager_control
try:
    manager_control.reserve('implementer')
except ValueError as exc:
    if 'global daily provider budget exhausted' not in str(exc):
        raise
    raise SystemExit(2)
"""

    def child(_):
        return subprocess.run([sys.executable, "-I", "-c", code]).returncode

    with ThreadPoolExecutor(max_workers=5) as pool:
        assert sorted(pool.map(child, range(5))) == [0, 0, 2, 2, 2]
    assert control.usage(db, "a")["total"] == 2
