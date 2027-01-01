import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
import test_pi
from test_pi import pi_endpoint as pi_endpoint

from software_factory import manager_control
from software_factory.agents import loopback, piccolo
from software_factory.agents.reviewer import ReviewInput
from software_factory.models import Proposal, Request, Task
from software_factory.review_result import ReviewResult

PASS = test_pi.PASS
MODEL = "physical-test"
PROPOSAL = dict(summary="Updated", files=[dict(path="a.py", content="x=1")])


def profile(out, generation, node, port):
    folder = out / "piccolo"
    folder.mkdir(mode=0o700)
    bundle_hash = json.loads((generation / "runtime.json").read_text())["hashes"][
        "bundle"
    ]
    with node.open("rb") as stream:
        node_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    settings = folder / "plain.toml"
    settings.write_text(
        f'port={port}\ngeneration="{generation}"\nnode="{node}"\n'
        f'bundle_sha256="{bundle_hash}"\nnode_sha256="{node_hash}"\n'
    )
    settings.chmod(0o600)
    return settings


@pytest.fixture
def node_profile(tmp_path):
    generation = tmp_path / "generation"
    generation.mkdir(mode=0o700)
    bundle = generation / "bundle"
    package = bundle / "node_modules" / loopback.PACKAGE
    cli = package / "dist/bundle/cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("fixture")
    (bundle / "package.json").write_text(
        json.dumps(dict(name="piccolo", version=piccolo.VERSION))
    )
    (package / "package.json").write_text(
        json.dumps(
            dict(
                name=loopback.PACKAGE,
                version=loopback.VERSION,
                piConfig=dict(name="piccolo", configDir=".piccolo"),
            )
        )
    )
    manifest = generation / "runtime.json"
    manifest.write_text(
        json.dumps(
            dict(
                source=dict(version=piccolo.VERSION, dirty=False),
                hashes=dict(bundle=piccolo._bundle_digest(bundle)),
            )
        )
    )
    manifest.chmod(0o600)
    node = tmp_path / "node"
    node.write_text("fixture")
    node.chmod(0o700)
    return profile(tmp_path, generation, node, 1234)


@pytest.fixture
def pinned(tmp_path, node_profile, monkeypatch):
    # The self-check mounts /tmp noexec. Simulate only the fake Node file's
    # execute permission, including after the ancestor tests move it.
    node = tmp_path / "node"
    if os.statvfs(node).f_flag & getattr(os, "ST_NOEXEC", 0):
        real_access = os.access
        original = node.stat()

        def access(path, mode, **kwargs):
            if mode == os.X_OK and isinstance(path, Path) and path.is_file():
                info = path.stat()
                if os.path.samestat(info, original):
                    return bool(info.st_mode & 0o100)
            return real_access(path, mode, **kwargs)

        monkeypatch.setattr(os, "access", access)
    return node_profile


def exercise(out, monkeypatch, reply):
    approved = json.loads(json.dumps(piccolo.runtime(out)))
    kwargs = dict(out=out, approved=approved)
    charges = []
    monkeypatch.setattr(manager_control, "reserve", charges.append)
    planner = piccolo.PiccoloSession(MODEL, **kwargs)
    task = Task(
        id="abc",
        title="Example",
        description="Example",
        allowed_paths=["a.py"],
        acceptance_criteria=["ok"],
    )
    reply(task.model_dump())
    assert Task.model_validate_json(planner.invoke("Plan", Task, 20)) == task
    assert planner.observed_model == MODEL
    agent = piccolo.Piccolo(MODEL, **kwargs)
    assert agent.version == piccolo.VERSION
    reply(PROPOSAL)
    request = Request(task=task, sources={}, attempt=1, feedback="")
    assert agent.propose(request, 20) == Proposal(**PROPOSAL)
    reviewer = piccolo.PiccoloReviewer(MODEL, **kwargs)
    review = ReviewInput(
        task=task,
        base_commit="a",
        patch_sha256="b",
        diff="test",
        original={},
        candidate={},
        verification={},
    )
    reply(PASS)
    assert json.loads(reviewer.review(review, 20)) == PASS
    assert charges == ["planner", "implementer", "reviewer"]


def test_roles(tmp_path, pinned, monkeypatch):
    replies = []
    monkeypatch.setenv("OPENAI_API_KEY", "not-for-child")

    def execute(argv, env, root, prompt, timeout):
        assert "OPENAI_API_KEY" not in env and env["HOME"] == str(root)
        assert env["FACTORY_COMPLETION"] == "http://127.0.0.1:1234/v1/chat/completions"
        assert {
            "--no-mcp",
            "--no-context-files",
            "--no-tools",
            "--no-session",
            "--no-extensions",
            "--offline",
        }.issubset(argv)
        assert argv[3].is_relative_to(tmp_path / "generation/bundle")
        assert 0 < timeout <= 20 and b"Output schema:" in prompt
        (root / "observed").write_text(MODEL)
        return test_pi.encode(test_pi.stream(MODEL, json.dumps(replies.pop())))

    monkeypatch.setattr(loopback, "execute", execute)
    exercise(tmp_path, monkeypatch, replies.append)


@pytest.mark.parametrize(
    "change", ["node", "bundle", "permission", "profile", "symlink", "generic"]
)
def test_rejects_drift(tmp_path, pinned, monkeypatch, change):
    approved = piccolo.runtime(tmp_path)
    session = piccolo.PiccoloSession(MODEL, out=tmp_path, approved=approved)
    monkeypatch.setattr(manager_control, "reserve", lambda _: pytest.fail("charged"))
    if change == "node":
        Path(approved["node"]).write_text("different")
    if change == "bundle":
        Path(approved["cli"]).write_text("different")
    if change == "permission":
        pinned.chmod(0o644)
    if change == "profile":
        pinned.write_text(pinned.read_text().replace("1234", "4321"))
    if change == "symlink":
        alias = tmp_path / "active"
        alias.symlink_to(approved["generation"])
        pinned.write_text(
            pinned.read_text().replace(approved["generation"], str(alias))
        )
    if change == "generic":
        metadata = Path(approved["cli"]).parents[2] / "package.json"
        metadata.write_text(metadata.read_text().replace("piccolo", "pi"))
        monkeypatch.setattr(
            piccolo, "_bundle_digest", lambda _: approved["runtime_sha256"]
        )
    with pytest.raises(ValueError):
        session.invoke("Plan", Task, 10)


@pytest.mark.parametrize("name", ["generation", "node"])
@pytest.mark.parametrize("change", ["checkout", "shared"])
def test_rejects_unsafe_ancestor(tmp_path, pinned, monkeypatch, name, change):
    parent = tmp_path / "install"
    parent.mkdir(mode=0o700)
    original = tmp_path / name
    moved = original.rename(parent / name)
    pinned.write_text(pinned.read_text().replace(str(original), str(moved)))
    approved = piccolo.runtime(tmp_path)
    session = piccolo.PiccoloSession(MODEL, out=tmp_path, approved=approved)
    monkeypatch.setattr(manager_control, "reserve", lambda _: pytest.fail("charged"))
    if change == "checkout":
        (parent / ".git").write_text("gitdir: elsewhere")
    else:
        parent.chmod(0o770)
    with pytest.raises(ValueError):
        session.invoke("Plan", Task, 10)


def test_rejects_non_executable_node(tmp_path, node_profile):
    node = tmp_path / "node"
    if os.access(node, os.X_OK):
        node.chmod(0o600)
    with pytest.raises(ValueError):
        piccolo.runtime(tmp_path)


def test_trusted_system_executable(tmp_path, node_profile):
    # Validate the pin only. Never launch the system executable as a provider.
    node = Path("/usr/bin/true").resolve()
    if not node.is_file() or node.stat().st_uid != 0:
        pytest.skip("requires a root-owned system executable")
    out = tmp_path / "state"
    out.mkdir(mode=0o700)
    profile(out, tmp_path / "generation", node, 1234)
    assert piccolo.runtime(out)["node"] == str(node)


def test_rejects_invalid_inputs_and_output(tmp_path, pinned, monkeypatch):
    charges = []
    monkeypatch.setattr(manager_control, "reserve", charges.append)
    session = piccolo.PiccoloSession(
        MODEL, out=tmp_path, approved=piccolo.runtime(tmp_path)
    )
    for model in [None, 1, "", "active", "local/model", "-option", "m" * 129]:
        assert not piccolo.valid_model(model)
    for timeout in [0, -1, float("nan"), float("inf")]:
        with pytest.raises(ValueError):
            session.invoke("Plan", Task, timeout)
    assert not charges

    replies = ['{"x":1,"x":2}', '{"x":"PRIVATE_REPLY"}', "not JSON"]

    def execute(argv, env, root, prompt, timeout):
        (root / "observed").write_text(MODEL)
        return test_pi.encode(test_pi.stream(MODEL, replies.pop()))

    monkeypatch.setattr(loopback, "execute", execute)
    for _ in range(len(replies)):
        with pytest.raises(ValueError) as error:
            session.invoke("Plan", Task, 10)
        assert "PRIVATE_REPLY" not in str(error.value)
    assert charges == ["planner"] * 3

    def expire(*args):
        raise subprocess.TimeoutExpired("piccolo", 10)

    monkeypatch.setattr(loopback, "execute", expire)
    with pytest.raises(subprocess.TimeoutExpired):
        session.invoke("Plan", Task, 10)
    assert charges == ["planner"] * 4


@pytest.mark.skipif(
    not os.getenv("FACTORY_TEST_PICCOLO_GENERATION"),
    reason="requires installed Piccolo",
)
def test_installed(tmp_path, monkeypatch, pi_endpoint):
    """Use an installed generation with the synthetic loopback SSE fixture only."""
    generation = Path(os.environ["FACTORY_TEST_PICCOLO_GENERATION"])
    node = Path(os.environ["FACTORY_TEST_PICCOLO_NODE"])
    port = (tmp_path / "state/pi/plain.toml").read_text().split("=")[1]
    profile(tmp_path, generation, node, port)
    exercise(
        tmp_path, monkeypatch, lambda reply: monkeypatch.setattr(test_pi, "PASS", reply)
    )
    assert len(pi_endpoint) == 3 and all(not call.get("tools") for call in pi_endpoint)
    session = piccolo.PiccoloSession(
        "redirected", out=tmp_path, approved=piccolo.runtime(tmp_path)
    )
    with pytest.raises((ValueError, RuntimeError)):
        session.invoke("Review", ReviewResult, 20)
