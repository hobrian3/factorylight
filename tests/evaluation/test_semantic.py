import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from software_factory.evaluation import semantic
from software_factory.maintenance import rules


@pytest.fixture
def sample(repo, tmp_path, monkeypatch):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(semantic.updates, "offline", lambda: False)
    approval = tmp_path / "approval.toml"
    approval.write_text('agent = "codex"')
    approval.chmod(0o600)
    criteria = {
        key: dict(
            domain="architecture", requirement=f"Check boundary {key}", risk="normal"
        )
        for key in ("rule_a", "rule_b")
    }
    policy = rules.Policy(version=1, rubric=criteria)
    corpus = tmp_path / "cases.json"
    grant = semantic.rubric.Permission(
        repository="sample",
        paths=["sample.py"],
        budget=1,
        policy_sha256="1" * 64,
        corpus=str(corpus),
        agent="codex",
        model="test",
        timeout=30,
        triggers=["evaluation"],
    )
    cases = []
    reviews = []
    for index, rule in enumerate([*criteria, None, None]):
        text = f"private source {index}"
        label = dict(
            file="sample.py",
            line=1,
            rule=rule,
            severity="high",
            mechanism="secret mechanism",
            consequence="secret consequence",
        )
        cases.append(dict(files={"sample.py": text}, expected=label if rule else None))
        finding = dict(
            rule=rule,
            file="sample.py",
            line=1,
            severity="high",
            category="architecture",
            description="boundary violation",
            impact="The SECRET CONSEQUENCE follows",
            evidence=text,
            expected=criteria[rule]["requirement"] if rule else "none",
            observed="The SECRET MECHANISM occurs",
            confidence="high",
            recommendation="Remove the dependency",
            suggested_test="Check the graph",
        )
        reviews.append(
            dict(
                schema_version=1,
                verdict="changes_requested" if rule else "passed",
                summary="private assessment",
                findings=[finding] if rule else [],
            )
        )

    def save():
        corpus.write_text(json.dumps(cases))
        corpus.chmod(0o600)
        grant.corpus_sha256 = semantic.rubric.sha(corpus.read_bytes())

    save()
    monkeypatch.setattr(semantic.rubric, "load", lambda *args: (policy, grant))
    provider = Mock()
    provider.return_value.usage = {"input_tokens": 5, "debug": "private provider data"}
    monkeypatch.setattr(semantic, "LIVE_REVIEWERS", {"codex": provider})
    call = provider.return_value.review
    call.side_effect = [json.dumps(r).encode() for r in reviews] * 2
    options = dict(
        out=tmp_path / "state",
        repeat=2,
        live=True,
        model="test",
        max_calls=8,
        agent="codex",
        approval=approval,
    )
    return SimpleNamespace(
        options=options,
        call=call,
        provider=provider,
        cases=cases,
        reviews=reviews,
        grant=grant,
        save=save,
    )


def test_live_metrics_and_private_receipt(sample):
    result = semantic.experiment(**sample.options)
    assert result["qualification"] == "met"
    metrics = result["metrics"]
    assert metrics["usage"]["input_tokens"] == 40
    assert metrics["candidate"]["tp"] == metrics["candidate"]["tn"] == 4
    assert metrics["finding"]["severity_accuracy"] == metrics["consistency"] == 1
    assert sample.call.call_count == 8
    for invocation in sample.call.call_args_list:
        request, timeout = invocation.args
        assert timeout == 30
        assert "secret" not in request.model_dump_json().lower()
        assert request.verification["trigger"] == "evaluation"
    directory = Path(result["directory"])
    assert directory.is_absolute() and directory.stat().st_mode & 0o777 == 0o700
    assert json.loads((directory / "report.json").read_text()) == result
    for text in (
        "private source",
        "private assessment",
        "private provider data",
        "sample.py",
    ):
        assert text not in json.dumps(result)
    assert "secret" not in json.dumps(result).lower()
    pin = directory / "calibration.json"
    assert pin.stat().st_mode & 0o777 == 0o600
    assert json.loads(pin.read_text()) == {
        key: result[key]
        for key in ("identity", "execution_type", "quality", "qualification", "metrics")
    }


@pytest.mark.parametrize("redirect", [False, True])
def test_private_claims_never_target_checkout(sample, repo, tmp_path, redirect):
    out = repo / "receipts"
    if redirect:
        out = tmp_path / "external"
        out.mkdir()
        (out / "evaluations").symlink_to(repo, target_is_directory=True)
    with pytest.raises(ValueError, match="outside all linked checkouts"):
        semantic.experiment(**dict(sample.options, out=out))
    assert not list(repo.rglob("claims.json"))
    sample.provider.assert_not_called()


def test_calibration_replays_generated_claims_without_provider(sample, repo):
    # A complete run can legitimately exceed the small grant file limit.
    sample.reviews[0]["findings"][0]["observed"] += "x" * 500
    sample.call.side_effect = [json.dumps(r).encode() for r in sample.reviews] * 10
    result = semantic.experiment(**dict(sample.options, repeat=10, max_calls=40))
    directory = Path(result["directory"])
    assert (directory / "claims.json").stat().st_size > 16384
    grant = sample.grant
    policy, _ = semantic.rubric.load(repo, "")
    receipt = directory / "calibration.json"
    grant.calibration = str(receipt)
    grant.calibration_sha256 = semantic.rubric.sha(receipt.read_bytes())
    grant.adjudicated_sha256 = result["metrics"]["claims_sha256"]
    assert (
        semantic.rubric.calibrated(repo, policy, grant.policy_sha256, grant)
        == result["identity"]
    )
    assert sample.call.call_count == 40


def test_live_overlap_requires_separate_adjudication_evidence(sample):
    sample.reviews[0]["findings"][0]["observed"] = "No secret mechanism"
    sample.call.side_effect = [json.dumps(r).encode() for r in sample.reviews] * 2
    sample.provider.return_value.usage = {"cost_usd": 1e308}
    result = semantic.experiment(**sample.options)
    # The mechanical overlap score cannot detect negation. Preserve the claim for
    # independent review, not as a semantic proof or a public diagnostic.
    assert result["metrics"]["candidate"]["tp"] == 4
    assert result["metrics"]["usage"]["cost_usd"] is None
    path = Path(result["directory"]) / "claims.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert result["metrics"]["claims_sha256"] == semantic.rubric.sha(path.read_bytes())
    assert (
        json.loads(path.read_bytes())[0]["findings"][0]["observed"]
        == "No secret mechanism"
    )
    assert "secret" not in json.dumps(result, allow_nan=False)


def test_approval_parsed_from_rechecked_bytes(sample, monkeypatch):
    def load(repo, permission):
        assert permission == sample.options["approval"].read_text()
        raise ValueError("denied")

    monkeypatch.setattr(semantic.rubric, "load", load)
    with pytest.raises(ValueError, match="denied"):
        semantic.experiment(**sample.options)
    sample.provider.assert_not_called()


def test_scripted_controls_and_replay(sample, tmp_path):
    options = dict(sample.options, live=False, model=None, max_calls=None)
    control = semantic.experiment(**options)
    assert control["metrics"]["candidate"]["fn"] == 4
    assert control["qualification"] == "unverified"
    path = tmp_path / "responses.json"
    path.write_text(json.dumps(sample.reviews))
    path.chmod(0o600)
    replay = semantic.experiment(**options, responses=path)
    assert replay["metrics"]["candidate"]["tp"] == 4
    assert replay["quality"] == "met"
    assert replay["execution_type"] == "scripted"
    assert replay["qualification"] == "unverified"
    with pytest.raises(ValueError):
        semantic.experiment(**sample.options, responses=path)
    path.write_text("[]")
    with pytest.raises(ValueError):
        semantic.experiment(**options, responses=path)
    sample.provider.assert_not_called()


def test_unverified_results_do_not_qualify_or_retry(sample):
    abstain = json.dumps(
        dict(sample.reviews[2], verdict="insufficient_evidence")
    ).encode()
    sample.call.side_effect = [abstain, b"{}", OSError("private error"), abstain]
    result = semantic.experiment(**dict(sample.options, repeat=1))
    assert sample.call.call_count == 4
    assert result["metrics"]["execution_failures"] == 2
    assert result["metrics"]["abstentions"] == 2
    assert result["metrics"]["candidate"]["fn"] == 1
    assert result["qualification"] == "unverified"
    assert "private error" not in json.dumps(result)


def test_wrong_severity_does_not_change_detection(sample):
    sample.reviews[0]["findings"][0]["severity"] = "low"
    sample.call.side_effect = [json.dumps(r).encode() for r in sample.reviews] * 2
    result = semantic.experiment(**sample.options)
    assert result["metrics"]["candidate"]["tp"] == 4
    assert result["metrics"]["finding"]["severity_accuracy"] == 0.5
    assert result["qualification"] == "below_threshold"


def test_recursive_response_fails_closed_even_with_other_valid_repeats(sample):
    responses = [json.dumps(r).encode() for r in sample.reviews] * 2
    responses[0] = b"[" * 5000
    sample.call.side_effect = responses
    result = semantic.experiment(**sample.options)
    assert result["metrics"]["execution_failures"] == 1
    assert result["qualification"] == "unverified"


def test_literal_matching_and_rule_consistency(sample):
    first = sample.reviews[0]["findings"][0]
    first["observed"] = "wrong mechanism"
    sample.reviews[1]["findings"][0]["impact"] = "wrong consequence"
    responses = [json.dumps(r).encode() for r in sample.reviews]
    first.update(rule="rule_b", expected="Check boundary rule_b")
    sample.call.side_effect = responses + [
        json.dumps(r).encode() for r in sample.reviews
    ]
    metrics = semantic.experiment(**sample.options)["metrics"]
    assert metrics["candidate"]["fn"] == 4
    assert metrics["consistency"] == 0.75


@pytest.mark.parametrize(
    "change",
    [
        dict(model="other"),
        dict(agent="other"),
        dict(max_calls=None),
        dict(max_calls=7),
        dict(repeat=11, max_calls=40),
        dict(repeat=0),
    ],
)
def test_unauthorized_calls(sample, change):
    with pytest.raises(ValueError):
        semantic.experiment(**(sample.options | change))
    sample.provider.assert_not_called()


def test_offline_trigger_and_revocation(sample, monkeypatch):
    monkeypatch.setattr(semantic.updates, "offline", lambda: True)
    with pytest.raises(ValueError, match="offline"):
        semantic.experiment(**sample.options)
    monkeypatch.setattr(semantic.updates, "offline", lambda: False)
    sample.grant.triggers = ["scheduled"]
    with pytest.raises(ValueError):
        semantic.experiment(**sample.options)
    sample.provider.assert_not_called()
    sample.grant.triggers = ["evaluation"]
    sample.call.side_effect = lambda *_: sample.options["approval"].write_text(
        "revoked"
    )
    with pytest.raises(ValueError, match="approval changed"):
        semantic.experiment(**sample.options)
    assert sample.call.call_count == 1
    assert not sample.options["out"].exists()


@pytest.mark.parametrize(
    "defect",
    ["duplicate", "missing_rule", "no_controls", "path", "line", "pin", "permission"],
)
def test_invalid_corpus_before_provider(sample, defect):
    cases = sample.cases
    if defect == "duplicate":
        cases[3] = cases[2]
    if defect == "missing_rule":
        cases[1]["expected"] = None
    if defect == "no_controls":
        cases[2]["expected"] = cases[3]["expected"] = cases[0]["expected"]
    if defect == "path":
        cases[3]["files"] = {"../sample.py": "private text"}
    if defect == "line":
        cases[0]["expected"]["line"] = True
    sample.save()
    if defect == "pin":
        sample.grant.corpus_sha256 = "0" * 64
    if defect == "permission":
        Path(sample.grant.corpus).chmod(0o644)
    with pytest.raises(ValueError) as exc:
        semantic.experiment(**sample.options)
    assert "secret mechanism" not in str(exc.value)
    sample.provider.assert_not_called()
