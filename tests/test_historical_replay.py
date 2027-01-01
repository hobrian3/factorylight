"""Synthetic historical evidence. No provider, Git checkout or Docker daemon needed."""

import hashlib
import json
from contextlib import closing
from unittest.mock import Mock

import pytest

from software_factory import replay
from software_factory.agents.roles import REVIEWERS
from software_factory.artifacts import Run, connect
from software_factory.harness import config


@pytest.fixture
def pi_history(tmp_path, example, monkeypatch):
    out = tmp_path / "state"
    spans = example.parent / "spans"
    source = tmp_path / "source"
    source.mkdir()
    runtime = dict(
        runtime_version="1.10.0",
        node_sha256="a" * 64,
        runtime_sha256="b" * 64,
        profile_sha256="c" * 64,
    )
    review = dict(
        provider="pi",
        model="physical-test",
        observed_model="physical-test",
        profile="plain",
        standalone=False,
        attempt=1,
        status="completed",
        verdict="passed",
        **runtime,
    )
    result = dict(
        number=1,
        status="passed",
        exit_code=0,
        patch_sha256=hashlib.sha256(b"").hexdigest(),
    )
    with closing(connect(out)) as db:
        run = Run(out, db)
        run.enqueue(
            (spans / "task.toml").read_bytes(),
            (spans / "verification.toml").read_bytes(),
            b"",
            extra_inputs={"cases.json": (spans / "cases.json").read_bytes()},
            repo=str(source),
            base_commit="d" * 40,
            image_id="fixed",
            runtime_images={"data": "fixed"},
            capability="data",
        )
        attempt = run.path / "attempts/001"
        attempt.mkdir(parents=True)
        (run.path / "change.patch").touch()
        (attempt / "change.patch").touch()
        (attempt / "verification.json").write_text(json.dumps(result))
        monkeypatch.setattr(replay, "tree_hash", lambda root: "e" * 64)
        replay.record(run, source, result)
        run.finish(
            "passed",
            attempts=[result],
            review_agent="pi",
            review_model=review["model"],
            review_profile=review["profile"],
            review_runtime=runtime,
            reviews=[review],
        )

    def forbidden(*args, **kwargs):
        pytest.fail("Historical evidence must not launch a reviewer")

    for name in REVIEWERS:
        monkeypatch.setitem(REVIEWERS, name, forbidden)
    monkeypatch.setattr(
        replay.workspace, "snapshot", lambda repo, root, base: root.mkdir()
    )
    monkeypatch.setattr(replay, "image_id", lambda image: "fixed")
    monkeypatch.setattr(config, "image_id", lambda image: "fixed")
    verifier = Mock(return_value=dict(status="passed", exit_code=0, duration_seconds=1))
    monkeypatch.setattr(replay.harness, "verify_candidate", verifier)
    return run.path, review, runtime, verifier


def test_inspect_and_replay_historical_pi_review(factory, pi_history):
    path, review, runtime, verifier = pi_history
    before = (path / "report.json").read_bytes()
    original = factory("inspect", path.name)
    report = json.loads(original)
    assert report["review_agent"] == "pi"
    assert report["review_model"] == review["model"]
    assert report["review_profile"] == review["profile"]
    assert report["review_runtime"] == runtime
    assert report["reviews"] == [review]
    replayed = json.loads(factory("replay", path.name))
    verifier.assert_called_once()
    assert verifier.call_args.kwargs == {"replay": True}
    assert replayed["matches"] and replayed["original"] == replayed["replayed"]
    assert factory("inspect", path.name) == original
    assert (path / "report.json").read_bytes() == before


@pytest.mark.parametrize("drift", ["harness", "verifier_sha256", "python"])
def test_historical_pi_review_does_not_override_drift(
    factory, pi_history, monkeypatch, drift
):
    path, _, _, verifier = pi_history
    if drift == "harness":
        monkeypatch.setattr(replay.harness, "fingerprint", lambda: "0" * 64)
        error = "Harness environment mismatch"
    else:
        current = {**replay.environment(), drift: "changed"}
        monkeypatch.setattr(replay, "environment", lambda: current)
        error = f"Environment mismatch: {drift}"
    assert error in factory("replay", path.name, code=2)
    verifier.assert_not_called()
    assert json.loads(factory("inspect", path.name))["review_agent"] == "pi"
