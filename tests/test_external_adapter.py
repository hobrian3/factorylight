import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from software_factory import manager_control
from software_factory.agents.external import (
    ExternalAgent,
    ExternalReviewer,
    ExternalSession,
    validate,
)
from software_factory.agents.reviewer import ReviewInput
from software_factory.models import Proposal, Request, Task

HARNESS = """import json, os, sys
assert len(sys.argv) == 1
assert os.getcwd() == os.environ['HOME'] == os.environ['TMPDIR']
assert set(os.environ) <= {'HOME', 'TMPDIR', 'PATH', 'LC_CTYPE'}
request = json.load(sys.stdin)
assert set(request) == {'role', 'prompt', 'schema'}
assert 'fixture' in request['prompt']
role = request['role']
if role == 'reviewer':
    assert request['schema']['title'] == 'ReviewResult'
    print(json.dumps(dict(schema_version=1, verdict='passed', summary=role, findings=[])))
else:
    assert request['schema']['title'] == 'Proposal'
    print(json.dumps(dict(summary=role, files=[])))
"""


@pytest.fixture
def install(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    folder = tmp_path / "config/software-factory/adapters"
    for directory in (folder.parent.parent, folder.parent, folder):
        directory.mkdir(mode=0o700)
    manifest = folder / "demo.json"
    binary = tmp_path / "bin" / "trusted adapter"
    binary.parent.mkdir(mode=0o700)

    def create(code=HARNESS, **changes):
        binary.write_text(f"#!{sys.executable} -I\n" + code)
        binary.chmod(0o700)
        config = dict(
            executable=str(binary),
            sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
            roles=["planner", "implementer", "reviewer"],
        )
        manifest.write_bytes(json.dumps(config | changes).encode())
        manifest.chmod(0o600)
        return "demo@" + hashlib.sha256(manifest.read_bytes()).hexdigest()

    return create, manifest, binary


# The released verifier intentionally forbids executing the staged adapter.
requires_dispatch = pytest.mark.skipif(
    bool(os.statvfs("/tmp").f_flag & getattr(os, "ST_NOEXEC", 0)),
    reason="Adapter subprocess requires executable /tmp (covered by CI unit tests)",
)


@requires_dispatch
def test_manager_termination_reaps_adapter(install, tmp_path):
    import signal

    create, _, _ = install
    pid = tmp_path / "pid"
    model = create(f"""import os, signal, time
with open({str(pid)!r}, "w") as stream:
    stream.write(str(os.getpid()))
os.kill(os.getppid(), signal.SIGTERM)
time.sleep(4)
""")
    code = """from software_factory import manager_control
from software_factory.agents.external import ExternalSession
from software_factory.models import Proposal
import sys
manager_control.reserve = lambda role: None
ExternalSession(sys.argv[1]).invoke("fixture", Proposal, 6)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, model],
        env={**os.environ, "FACTORY_MANAGER_TOKEN": "fixture"},
        timeout=10,
    )
    assert result.returncode == 128 + signal.SIGTERM
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


@requires_dispatch
def test_all_roles(install, monkeypatch, tmp_path):
    create, manifest, binary = install
    model = create()
    charges = []
    monkeypatch.setattr(manager_control, "reserve", charges.append)
    monkeypatch.setenv("FACTORY_MANAGER_TOKEN", "private")
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "private")
    repo = tmp_path / "target"
    repo.mkdir()
    assert validate(model, "implementer", repo) == model.split("@")[1]
    agent = ExternalAgent(model)
    assert agent.version == hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert not charges
    raw = ExternalSession(model).invoke("fixture", Proposal, 5)
    assert isinstance(raw, bytes) and json.loads(raw)["summary"] == "planner"
    request = Request(
        task=Task(
            id="fixture",
            title="test",
            description="test",
            allowed_paths=["file"],
            acceptance_criteria=["test"],
        ),
        sources={},
        attempt=1,
        feedback="",
    )
    assert agent.propose(request, 5).summary == "implementer"
    review = ReviewInput(
        task=None,
        base_commit="fixture",
        patch_sha256="test",
        diff="diff",
        original={},
        candidate={},
        verification={},
    )
    raw = ExternalReviewer(model).review(review, 5)
    assert json.loads(raw)["summary"] == "reviewer"
    assert charges == ["planner", "implementer", "reviewer"]


@pytest.mark.parametrize(
    "changes",
    [
        {"roles": ["reviewer"]},
        {"roles": ["planner", "planner"]},
        {"roles": ["planner", "admin"]},
        {"roles": "planner"},
        {"roles": ["planner", {}]},
        {"sha256": "0" * 64},
        {"executable": "relative"},
        {"executable": []},
        {"args": ["--run"]},
    ],
)
def test_invalid_manifest(install, changes):
    create, _, _ = install
    with pytest.raises(ValueError):
        validate(create(**changes), "planner")


def test_pins_and_repo_exclusion(install, monkeypatch):
    create, manifest, binary = install
    model = create()
    charges = []
    monkeypatch.setattr(manager_control, "reserve", charges.append)
    for repo in (manifest.parent, binary.parent):
        with pytest.raises(ValueError):
            validate(model, "planner", repo)
    for bad in (None, "demo", "../" + model, model.upper(), model + "\n"):
        with pytest.raises(ValueError):
            validate(bad, "planner")
    session = ExternalSession(model)
    manifest.write_bytes(manifest.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        session.invoke("fixture", Proposal, 5)
    create()
    binary.write_bytes(b"different")
    with pytest.raises(ValueError):
        session.invoke("fixture", Proposal, 5)
    assert not charges


@pytest.mark.parametrize("target", ["manifest", "binary"])
@pytest.mark.parametrize("unsafe", ["mode", "symlink", "hardlink", "directory"])
def test_unsafe_install(install, target, unsafe):
    create, manifest, binary = install
    model = create()
    path = manifest if target == "manifest" else binary
    other = path.with_suffix(".other")
    if unsafe == "mode":
        path.chmod(0o640 if target == "manifest" else 0o770)
    elif unsafe == "directory":
        path.parent.chmod(0o755 if target == "manifest" else 0o777)
    elif unsafe == "symlink":
        path.rename(other)
        path.symlink_to(other)
    else:
        other.hardlink_to(path)
    with pytest.raises(ValueError):
        validate(model, "planner")


def test_non_executable_adapter_rejected_before_charge(install, monkeypatch):
    create, _, binary = install
    model = create()
    if os.access(binary, os.X_OK):
        validate(model, "planner")
        binary.chmod(0o600)
    monkeypatch.setattr(manager_control, "reserve", lambda role: pytest.fail(role))
    with pytest.raises(ValueError, match="Invalid or unapproved external adapter"):
        ExternalSession(model).invoke("fixture", Proposal, 5)


def test_budget_denial_prevents_dispatch(install, monkeypatch):
    create, _, _ = install
    # Pin an existing executable so validation also succeeds on noexec mounts.
    executable = Path("/usr/bin/true").resolve()
    model = create(
        executable=str(executable),
        sha256=hashlib.sha256(executable.read_bytes()).hexdigest(),
    )
    monkeypatch.setattr(
        "software_factory.agents.external.execute",
        lambda *args: pytest.fail("dispatch"),
    )

    def deny(role):
        raise manager_control.Exhausted(role)

    monkeypatch.setattr(manager_control, "reserve", deny)
    with pytest.raises(manager_control.Exhausted, match="planner"):
        ExternalSession(model).invoke("fixture", Proposal, 5)


@requires_dispatch
@pytest.mark.parametrize(
    "code,error",
    [
        ("import time; time.sleep(5)", subprocess.TimeoutExpired),
        ("raise SystemExit('private detail')", RuntimeError),
        ("print('not JSON')", ValueError),
        ("print('{}')", ValueError),
        ('print(\'{"summary":"a","summary":"b","files":[]}\')', ValueError),
        ("print('x' * 4000001)", RuntimeError),
    ],
)
def test_failed_dispatch_is_charged(install, monkeypatch, code, error):
    create, _, _ = install
    charges = []
    monkeypatch.setattr(manager_control, "reserve", charges.append)
    with pytest.raises(error) as exc:
        ExternalSession(create(code)).invoke("fixture", Proposal, 1)
    assert "private detail" not in str(exc.value)
    assert charges == ["planner"]
