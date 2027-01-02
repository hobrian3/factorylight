import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest

from software_factory import manager_control
from software_factory.agents import loopback, pi, process
from software_factory.agents.reviewer import ReviewInput
from software_factory.agents.roles import REVIEWERS
from software_factory.execution import drafts
from software_factory.issue_delivery import Grant, resolve
from software_factory.review_result import ReviewResult

PASS = dict(schema_version=1, verdict="passed", summary="Reviewed", findings=[])
BINDING = dict(agent="pi", model="physical-test", profile="plain")


def stream(model, text):
    message = dict(
        role="assistant",
        content=[dict(type="text", text=text)],
        provider="factory-local",
        model=model,
        stopReason="stop",
    )
    messages = [dict(role="system"), dict(role="user"), message]
    return (
        [dict(type=k) for k in ("session", "agent_start", "turn_start")]
        + [dict(type="message_end", message=m) for m in messages]
        + [
            dict(type="turn_end", message=message, toolResults=[]),
            dict(type="agent_end", messages=messages, willRetry=False),
            dict(type="agent_settled", aborted=False),
        ]
    )


def encode(events):
    return b"\n".join(json.dumps(e).encode() for e in events)


@pytest.mark.parametrize(
    "bad",
    [
        "truncated",
        "tool",
        "retry",
        "model",
        "extra",
        "aborted",
        "malformed",
        "oversized",
    ],
)
def test_stream(bad):
    events = stream("physical-test", json.dumps(PASS))
    assert loopback.response(encode(events), "physical-test") == (
        json.dumps(PASS).encode(),
        None,
    )
    if bad == "truncated":
        events.pop()
    if bad == "tool":
        events[-3]["toolResults"] = [1]
    if bad == "retry":
        events[-2]["willRetry"] = True
    if bad == "model":
        events[-3]["message"]["model"] = "another"
    if bad == "extra":
        events.insert(5, events[5])
    if bad == "aborted":
        events[-1]["aborted"] = True
    if bad == "malformed":
        events[3] = {}
    if bad == "oversized":
        events *= 500
    with pytest.raises(ValueError):
        loopback.response(encode(events), "physical-test")


def grant(**kwargs):
    return Grant(
        host="github.com",
        target="a/b",
        repository_id=10,
        base="trunk",
        checkout="checkout",
        state="state",
        verification="approved",
        allowed_paths=["a.py"],
        acceptance_criteria=["ok"],
        **kwargs,
    )


def test_profile():
    for role in ("planner", "implementer"):
        with pytest.raises(ValueError):
            grant(agents={role: BINDING})
    for change in [
        dict(profile=None),
        dict(profile="unknown"),
        dict(model="active"),
        dict(model="local/active"),
        dict(model=None),
        dict(model=1),
        dict(model=""),
        dict(model="-option"),
        dict(command="pi"),
    ]:
        with pytest.raises(ValueError):
            grant(agents={"reviewer": BINDING | change})
    g = grant(
        agents={"reviewer": BINDING},
        issue_agents={"11": {"reviewer": {"agent": "codex"}}},
    )
    assert resolve(g, 11).reviewer.model_dump() == {"agent": "codex", "model": None}
    assert resolve(g, 10).reviewer.model_dump() == BINDING


def test_issue_override_is_local_even_with_publication_enabled():
    policy = grant(
        publish=True,
        merge=True,
        agents={"planner": {"agent": "copilot", "model": "plan"}},
        issue_agents={"11": {"reviewer": BINDING}},
    )
    default = resolve(policy, 10)
    local = resolve(policy, 11)
    assert default.local_reason is None
    assert local.planner == default.planner and local.implementer == default.implementer
    assert local.reviewer.model_dump() == BINDING
    assert local.local_reason == "Local Pi review only. Publication prohibited"
    assert REVIEWERS[local.reviewer.agent] is pi.PiReviewer
    assert all(
        role.model == "legacy" and role.agent == "codex"
        for _, role in resolve(grant(model="legacy"), 11)
    )


@pytest.mark.parametrize(
    "override",
    [
        {"planner": BINDING},
        {"implementer": BINDING},
        {"reviewer": {"agent": "pi", "model": "plain"}},
        {"reviewer": BINDING | {"model": "a" * 129}},
        {"reviewer": BINDING | {"agent": "codex"}},
    ],
)
def test_invalid_issue_override(override):
    with pytest.raises(ValueError):
        grant(issue_agents={"11": override})


@pytest.mark.parametrize(
    "report",
    [
        {"review_agent": "pi"},
        {"review_profile": "plain"},
        {"reviews": [{"provider": "pi"}]},
    ],
)
def test_local_evidence_blocks_publication(report, tmp_path):
    with pytest.raises(
        ValueError, match="Local Pi reviews cannot authorize publication"
    ):
        drafts.candidate(SimpleNamespace(report=report), tmp_path)


def test_registered_review_dispatch(tmp_path, monkeypatch):
    model = "X" * 128
    binding = resolve(
        grant(agents={"reviewer": BINDING | {"model": model}}), 1
    ).reviewer
    approved = {"runtime_version": "1.10.0"}
    node, cli = tmp_path / "node", tmp_path / "cli.js"
    monkeypatch.setattr(pi, "runtime", lambda out: (node, cli, 65535, approved))
    calls = []
    monkeypatch.setattr(manager_control, "reserve", calls.append)

    def execute(argv, env, root, prompt, timeout):
        assert calls == ["reviewer"]
        assert argv[0] == node and argv[3] == cli
        assert argv[argv.index("--model") + 1] == model
        assert {
            "--offline",
            "--no-tools",
            "--no-session",
            "--no-mcp",
            "--no-context-files",
            "--no-extensions",
        } <= set(argv)
        assert env == dict(
            HOME=str(root),
            TMPDIR=str(root),
            PATH=str(node.parent),
            PI_OFFLINE="1",
            FACTORY_MODEL=model,
            FACTORY_COMPLETION="http://127.0.0.1:65535/v1/chat/completions",
        )
        assert timeout == 7 and prompt.endswith(b'\n{"test":true}')
        calls.append(root)
        (root / "observed").write_text(model)
        events = stream(model, json.dumps(PASS))
        events[-3]["message"]["usage"] = dict(input=5, output=2, cacheRead=3)
        return encode(events)

    monkeypatch.setattr(loopback, "execute", execute)
    adapter = REVIEWERS[binding.agent]
    request = SimpleNamespace(model_dump_json=lambda: '{"test":true}')
    with pytest.raises(ValueError, match="Pi approval changed"):
        adapter(model, out=tmp_path, approved={}).review(request, 7)
    assert not calls
    reviewer = adapter(binding.model, out=tmp_path, approved=approved)
    assert reviewer.review(request, 7) == json.dumps(PASS).encode()
    assert reviewer.observed_model == model
    assert reviewer.usage == dict(
        input_tokens=5, output_tokens=2, cached_input_tokens=3
    )
    assert not calls[1].exists()


@pytest.mark.parametrize("reply", ['{"x":1,"x":2}', "not JSON: PRIVATE_REPLY"])
def test_invalid_loopback_reply(tmp_path, monkeypatch, reply):
    model = BINDING["model"]
    charges = []
    monkeypatch.setattr(manager_control, "reserve", charges.append)
    monkeypatch.setattr(pi, "runtime", lambda out: (tmp_path, tmp_path, 1234, {}))

    def execute(argv, env, root, prompt, timeout):
        (root / "observed").write_text(model)
        return encode(stream(model, reply))

    monkeypatch.setattr(loopback, "execute", execute)
    reviewer = pi.PiReviewer(model, out=tmp_path, approved={})
    with pytest.raises(ValueError) as error:
        reviewer.review(SimpleNamespace(model_dump_json=lambda: "{}"), 10)
    assert "PRIVATE_REPLY" not in str(error.value)
    assert charges == ["reviewer"]


def test_cancellation(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired):
        process.execute(
            [sys.executable, "-c", "import time;time.sleep(30)"], {}, tmp_path, b"", 0.1
        )
    with pytest.raises(RuntimeError):
        process.execute(
            [sys.executable, "-c", "raise SystemExit(2)"], {}, tmp_path, b"", 3
        )


@pytest.fixture
def pi_endpoint(tmp_path, monkeypatch):
    root = tmp_path / "state/pi"
    root.parent.mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(data)
            result = PASS
            if "left.py" in json.dumps(data) and "test_integrity" in json.dumps(data):
                result = PASS | {
                    "findings": [
                        dict(
                            file="left.py",
                            line=1,
                            severity="low",
                            category="maintainability",
                            description="Unexplained value",
                            evidence="value=1",
                            recommendation="Document the switch",
                            suggested_test="Exercise both switch states",
                        )
                    ]
                }
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in [
                ({"role": "assistant", "content": json.dumps(result)}, None),
                ({}, "stop"),
            ]:
                event = dict(
                    id="test",
                    object="chat.completion.chunk",
                    created=1,
                    model="wrong" if data["model"] == "redirected" else data["model"],
                    choices=[dict(delta=delta, finish_reason=reason, index=0)],
                )
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = root / "plain.toml"
    settings.write_text(f"port={server.server_port}")
    settings.chmod(0o600)
    if source := os.getenv("FACTORY_TEST_PI_ROOT"):
        shutil.copytree(
            Path(source) / "node_modules", root / "node_modules", symlinks=True
        )
    else:
        package = root / "node_modules" / pi.PACKAGE
        (package / "dist/bundle").mkdir(parents=True)
        (package / "package.json").write_text(
            json.dumps(dict(name=pi.PACKAGE, version=pi.VERSION))
        )
        # Workers inherit PATH, not process-local mocks. Keep the launcher off /tmp.
        stub = Path(__file__).parent / "pi-stub"
        monkeypatch.setenv("PATH", str(stub), prepend=os.pathsep)
        assert shutil.which("node") == str(stub / "node")
        wire = package / "dist/bundle/cli.js"
        wire.with_suffix(".js.python").write_text(sys.executable + "\n")
        wire.write_text(
            """import sys,json,os,urllib.request
assert '--no-tools' in sys.argv and '--no-session' in sys.argv and '--no-extensions' in sys.argv
model=sys.argv[sys.argv.index('--model')+1]
payload=json.dumps(dict(model=model,messages=[sys.stdin.read()])).encode()
with urllib.request.urlopen(os.environ["FACTORY_COMPLETION"],data=payload,timeout=3) as r:
    reply=json.loads(r.readline()[6:])
    open("observed","w").write(reply["model"])
    text=reply['choices'][0]['delta']['content']
"""
            + __import__("inspect").getsource(stream)
            + "\nfor e in stream(model,text):print(json.dumps(e))\n"
        )
    try:
        yield calls
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_pi_wire(tmp_path, pi_endpoint, monkeypatch):
    out = tmp_path / "state"
    assert out.stat().st_mode & 0o077 == 0
    monkeypatch.setenv("UNRELATED_MARKER", "PRIVATE_MARKER_123")
    approved = pi.runtime(out)[3]
    reviewer = pi.PiReviewer("physical-test", out=out, approved=approved)
    request = ReviewInput(
        task=None,
        base_commit="a",
        patch_sha256="b",
        diff="test-only",
        original={},
        candidate={},
        verification={"status": "passed"},
    )
    assert (
        ReviewResult.model_validate_json(reviewer.review(request, 15)).verdict
        == "passed"
    )
    assert reviewer.observed_model == "physical-test"
    with pytest.raises((ValueError, RuntimeError)):
        pi.PiReviewer("redirected", out=out, approved=approved).review(request, 15)
    assert pi_endpoint.pop()["model"] == "redirected"
    (out / "pi/plain.toml").write_text("port=1")
    with pytest.raises(ValueError):
        reviewer.review(request, 10)
    assert (
        len(pi_endpoint) == 1
        and pi_endpoint[0]["model"] == "physical-test"
        and not pi_endpoint[0].get("tools")
    )
    assert "PRIVATE_MARKER_123" not in json.dumps(pi_endpoint)


def test_other_wire_format(monkeypatch):
    class Other:
        usage = None

        def __init__(self, model):
            pass

        def review(self, request, timeout):
            result = {"accepted": False}
            return json.dumps(
                PASS
                | {
                    "verdict": "passed"
                    if result["accepted"]
                    else "insufficient_evidence"
                }
            ).encode()

    monkeypatch.setitem(REVIEWERS, "other", Other)
    assert (
        grant(agents={"reviewer": {"agent": "other"}}).agents.reviewer.agent == "other"
    )
    assert (
        ReviewResult.model_validate_json(
            REVIEWERS["other"](None).review(None, 1)
        ).verdict
        == "insufficient_evidence"
    )
