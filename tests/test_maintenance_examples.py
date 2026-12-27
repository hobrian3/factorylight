import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from software_factory.maintenance import examples
from software_factory.workspace import git

METRICS = examples.Example(
    identity="empty-metrics",
    file="guide.md",
    heading="## Metrics",
    expected={"live": {"completed": 0}, "replay": {"matches": 0}},
)
STATUS = examples.Example(
    identity="empty-status", file="guide.md", heading="## Status", expected=[]
)
GUIDE = "## Metrics\n\n```sh\nfactory metrics\n```\n## Status\n\n```sh\nfactory status --json\n```\n"


def commit(repo, text=GUIDE):
    if text is not None:
        (repo / "guide.md").write_text(text)
    git(repo, "add", ".")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "guide",
    )
    return git(repo, "rev-parse", "HEAD").decode().strip()


def check(repo, revision, *cases):
    return examples.run(repo, revision, SimpleNamespace(examples=cases))


@pytest.mark.parametrize(
    "change",
    [
        {"identity": "shell"},
        {"file": "../sample.md"},
        {"file": "/tmp/file.md"},
        {"heading": "not a heading"},
        {"command": ["sh"]},
        {"image": "other"},
        {"expected": {}},
        {"expected": []},
    ],
)
def test_policy_has_no_runtime_controls(change):
    with pytest.raises(ValidationError):
        examples.Example.model_validate({**METRICS.model_dump(), **change})


@pytest.mark.parametrize(
    "text",
    [
        GUIDE.replace("metrics", "metrics; echo SYNTHETIC_SECRET"),
        GUIDE.replace("factory metrics", "factory metrics\nrm -f marker"),
        GUIDE.replace("## Metrics", "## Metrics\n## Other"),
        GUIDE + GUIDE,
        "<!--\n" + GUIDE + "-->\n",
        "````text\n" + GUIDE + "````\n",
        GUIDE.replace("```sh", "<!--\n```sh", 1).replace("## Status", "-->\n## Status"),
        GUIDE.replace("## Status", "```sh\necho unsafe\n```\n## Status"),
    ],
)
def test_never_execute_changed_snippets(repo, monkeypatch, text):
    monkeypatch.setattr(
        examples, "_execute", lambda *_: pytest.fail("unexpected execution")
    )
    revision = commit(repo, text)
    (repo / "guide.md").write_text(GUIDE)
    assert check(repo, revision, METRICS) == [
        {
            "identity": "empty-metrics",
            "file": "guide.md",
            "heading": "## Metrics",
            "status": "failed",
            "reason": "snippet_mismatch",
        }
    ]


def test_empty_comparison_base_cannot_select_head_examples(repo, monkeypatch):
    from software_factory.maintenance import inspect_revision, rules

    policy = repo / rules.CONFIG
    policy.parent.mkdir(exist_ok=True)
    policy.write_text(
        'version=1\n[[examples]]\nidentity="empty-status"\nfile="guide.md"\nheading="## Status"\n'
    )
    revision = commit(repo)
    monkeypatch.setattr(examples, "run", lambda *_: pytest.fail("unexpected execution"))
    result = inspect_revision(repo, revision, "", examples=True)
    assert result["status"] == "unverified"
    assert result["reason"] == ["missing_history_policy_or_analysis"]


def test_blob_limits_and_missing_file(repo, monkeypatch):
    monkeypatch.setattr(
        examples, "_execute", lambda *_: pytest.fail("unexpected execution")
    )
    assert check(repo, "HEAD", METRICS)[0]["reason"] == "missing_file"
    large = commit(repo, GUIDE + "x" * 256000)
    assert check(repo, large, METRICS)[0]["status"] == "unverified"
    path = repo / "guide.md"
    path.unlink()
    path.symlink_to("README.md")
    assert check(repo, commit(repo, None), METRICS)[0]["reason"] == "unsupported_file"


@pytest.mark.parametrize(
    ("case", "code", "output", "reason"),
    [
        (METRICS, 0, b"{}", "unexpected_json"),
        (STATUS, 0, b'[{"run_id":"SYNTHETIC_SECRET"}]', "unexpected_json"),
        (STATUS, 0, b"[]\nSYNTHETIC_SECRET", "invalid_json"),
        (STATUS, 3, b"[]", "unexpected_exit"),
    ],
)
def test_exit_and_json_are_independent(repo, monkeypatch, case, code, output, reason):
    monkeypatch.setattr(examples, "_image", lambda: "sha256:" + "a" * 64)
    monkeypatch.setattr(examples, "_execute", lambda *_: (code, output))
    (result,) = check(repo, commit(repo), case)
    assert (result["status"], result["reason"]) == ("failed", reason)
    assert "SYNTHETIC_SECRET" not in str(result)


@pytest.mark.parametrize(
    "field",
    [
        b'"total_runs":42',
        b'"extra":NaN',
        b'"extra":Infinity',
        b'"extra":-Infinity',
        b'"extra":1e999',
    ],
)
def test_metrics_require_unambiguous_json(field):
    group = {"total_runs": 0, "success_rate": None, "status_counts": {}, "completed": 0}
    metrics = {
        "live": group,
        "scripted": group,
        "unknown": group,
        "replay": {"total_executions": 0, "agent_calls": 0, "matches": 0},
    }
    output = bytearray(json.dumps(metrics).encode())
    assert examples._verify(METRICS, 0, output) == ("passed", "matched")
    invalid = output.replace(b'"total_runs"', field + b',"total_runs"', 1)
    assert examples._verify(METRICS, 0, invalid) == ("failed", "invalid_json")


def test_prerequisite_and_timeout_are_unverified(repo, monkeypatch):
    revision = commit(repo)
    monkeypatch.setattr(examples, "_capture", lambda *_: (1, b"missing image"))
    assert check(repo, revision, STATUS)[0]["status"] == "unverified"
    calls = []

    def timeout(*args):
        calls.append(args)
        if args[0] == "image":
            return 0, b"sha256:" + b"b" * 64 + b" null\n"
        if args[0] == "create":
            return 0, b"a" * 64 + b"\n"
        if args[0] == "start":
            raise subprocess.TimeoutExpired(args, 15)
        return 0, b""

    monkeypatch.setattr(examples, "_capture", timeout)
    (result,) = check(repo, revision, STATUS)
    assert (result["status"], result["reason"]) == ("unverified", "timeout")
    assert calls[-1] == ("rm", "--force", "a" * 64)


@pytest.mark.docker
def test_installed_examples_in_empty_containers(repo, monkeypatch):
    secret = "SYNTHETIC_SECRET"
    monkeypatch.setenv("OPENAI_API_KEY", secret)
    monkeypatch.setenv("DOCKER_HOST", "tcp://invalid.invalid:1")
    (repo / "factory").write_text("not an executable")
    (repo / ".env").write_text(secret)
    revision = commit(repo)
    (repo / "guide.md").write_text("not the committed guide")
    image_id = examples._image()
    capture = examples._capture

    def inspect(*args):
        if args[0] == "start":
            code, raw = capture("inspect", args[-1])
            assert code == 0 and secret not in raw.decode()
            (container,) = json.loads(raw)
            host = container["HostConfig"]
            assert host["NetworkMode"] == "none" and host["ReadonlyRootfs"]
            assert not host["Binds"] and not container["Mounts"]
            assert container["Config"]["User"] == "65534:65534"
            assert container["Config"]["Image"] == image_id
            assert "FACTORY_OFFLINE=1" in container["Config"]["Env"]
        return capture(*args)

    monkeypatch.setattr(examples, "_capture", inspect)
    wrong = METRICS.model_copy(update={"expected": {"live": {"completed": 1}}})
    results = check(repo, revision, METRICS, STATUS, wrong)
    assert [(item["status"], item["reason"]) for item in results] == [
        ("passed", "matched"),
        ("passed", "matched"),
        ("failed", "unexpected_json"),
    ]
    assert {item["image_id"] for item in results} == {image_id}
    assert not Path(os.environ["FACTORY_HOME"]).exists()
