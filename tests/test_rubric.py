import hashlib
import json
import tomllib
from types import SimpleNamespace

import pytest
from test_maintenance import commit, configure

from software_factory import observations, updates
from software_factory.agents.reviewer import CodexReviewer, guidance
from software_factory.maintenance import rubric, rules


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def calibration(identity):
    return dict(
        identity=identity,
        execution_type="live",
        quality="met",
        qualification="met",
        metrics=dict(
            reviews=8,
            claims_sha256="a" * 64,
            repeated_candidates=4,
            consistency=1.0,
            abstentions=0,
            execution_failures=0,
            candidate=dict(
                tp=4,
                tn=4,
                fp=0,
                fn=0,
                precision=1.0,
                recall=1.0,
                false_positive_rate=0.0,
            ),
            finding=dict(
                tp=4, fp=0, fn=0, precision=1.0, recall=1.0, severity_accuracy=1.0
            ),
        ),
    )


@pytest.fixture
def release(repo, factory, tmp_path, monkeypatch):
    configure(repo)
    policy = repo / rules.CONFIG
    grant = tmp_path / "grant.toml"
    corpus = tmp_path / "private-corpus.json"
    report = tmp_path / "private-calibration.json"
    label = dict(
        file="app.py",
        line=1,
        rule="boundaries",
        severity="high",
        mechanism="print",
        consequence="stdout",
    )
    corpus.write_text(
        json.dumps(
            [dict(files={"app.py": f"print({i})"}, expected=label) for i in range(2)]
            + [dict(files={"app.py": f"x = {i}"}, expected=None) for i in range(2)]
        )
    )
    corpus.chmod(0o600)
    calls = []
    response = dict(schema_version=1, verdict="passed", summary="Reviewed", findings=[])

    def provider(self, request, timeout):
        calls.append(request)
        return json.dumps(response).encode()

    monkeypatch.setattr(CodexReviewer, "review", provider)
    monkeypatch.setattr(updates, "offline", lambda: False)

    def invoke(code=0):
        return json.loads(
            factory(
                "maintenance",
                "release",
                "v2.0.0",
                "--repo",
                repo,
                "--revision",
                "HEAD",
                "--json",
                "--review-policy",
                grant,
                code=code,
            )
        )

    def prepare(risk="normal"):
        with policy.open("a") as stream:
            stream.write(
                "\n[rubric.boundaries]\ndomain='architecture'\n"
                f"requirement='Keep stdout writes outside run'\nrisk='{risk}'\n"
            )
        (repo / "processor.py").write_text("def run(limit=1):\n    print(0)\n")
        (repo / "README.md").write_text("excluded repository content")
        commit(repo)
        fields = dict(
            repository=observations.repository_id(repo),
            paths=["processor.py"],
            triggers=["release"],
            agent="codex",
            model="mock-model",
            budget=1,
            timeout=20,
            policy_sha256=sha(policy),
            corpus=str(corpus),
            corpus_sha256=sha(corpus),
            calibration=str(report),
            calibration_sha256="0" * 64,
            adjudicated_sha256="a" * 64,
        )

        def authorize():
            grant.write_text(
                "".join(f"{k}={json.dumps(v)}\n" for k, v in fields.items())
            )
            grant.chmod(0o600)

        authorize()
        permission = rubric.Permission.model_validate(tomllib.loads(grant.read_text()))
        config, _ = rules.policy(repo, "HEAD")
        data = calibration(rubric.identity(config, permission))

        def save():
            report.write_text(json.dumps(data))
            report.chmod(0o600)
            fields["calibration_sha256"] = sha(report)
            authorize()

        save()
        return SimpleNamespace(
            calls=calls,
            invoke=invoke,
            response=response,
            grant=grant,
            policy=policy,
            fields=fields,
            authorize=authorize,
            corpus=corpus,
            report=report,
            data=data,
            save=save,
        )

    return prepare


@pytest.mark.parametrize(
    ("risk", "status"), [("normal", "passed"), ("high", "unverified")]
)
def test_qualified_receipt_and_scope(release, risk, status):
    case = release(risk)
    first = case.invoke()
    second = case.invoke()
    assert first["review_status"] == second["review_status"] == status
    assert ("human_review_required" in first["reason"]) == (risk == "high")
    assert first["review"]["verdict"] == "passed"
    assert first["review"] == second["review"]
    (request,) = case.calls
    assert list(request.candidate) == ["processor.py"]
    prompt = guidance(request) + request.model_dump_json()
    assert "Keep stdout writes outside run" in prompt
    assert "excluded repository content" not in prompt
    assert '"corpus"' not in prompt and '"calibration"' not in prompt
    for private in (
        str(case.report.parent),
        "repeated_candidates",
        "private-corpus.json",
    ):
        assert private not in prompt and private not in json.dumps(first)
    case.grant.unlink()
    revoked = case.invoke()
    assert revoked["review_status"] == "unverified" and "review" not in revoked
    assert len(case.calls) == 1


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "stale_report",
        "stale_corpus",
        "missing_model",
        "changed_model",
        "missing_adjudication",
        "changed_adjudication",
        "changed_policy",
    ],
)
def test_unqualified_never_calls_reviewer(release, repo, fault):
    case = release()
    if fault == "missing":
        case.report.unlink()
    elif fault == "stale_report":
        case.report.write_text(case.report.read_text() + "\n")
    elif fault == "stale_corpus":
        case.corpus.write_text("[]\n")
    elif fault == "missing_adjudication":
        del case.fields["adjudicated_sha256"]
        case.authorize()
    elif fault == "changed_adjudication":
        case.fields["adjudicated_sha256"] = "b" * 64
        case.authorize()
    elif fault == "missing_model":
        del case.fields["model"]
        case.authorize()
    elif fault == "changed_model":
        case.fields["model"] = "other-model"
        case.authorize()
    elif fault == "changed_policy":
        with case.policy.open("a") as stream:
            stream.write("# changed raw bytes\n")
        commit(repo)
    result = case.invoke()
    assert result["status"] == "reported" and result["review_status"] == "unverified"
    assert not case.calls and "review" not in result


@pytest.mark.parametrize(
    "change",
    [
        {"execution_type": "scripted"},
        {"identity": "f" * 64},
        {"qualification": "unverified"},
        {"quality": "below_threshold"},
        {"metrics": {"claims_sha256": "b" * 64}},
        {"metrics": {"consistency": 0.5}},
        {"metrics": {"consistency": 0.95}},
        {"metrics": {"consistency": float("inf")}},
        {"metrics": {"repeated_candidates": -1}},
        {"metrics": {"repeated_candidates": 3}},
        {"metrics": {"reviews": 7}},
        {"metrics": {"reviews": 4}},
        {"metrics": {"reviews": 44}},
        {"metrics": {"abstentions": False}},
        {"metrics": {"abstentions": 1}},
        {"metrics": {"execution_failures": 1}},
    ],
)
def test_pinned_but_invalid_calibration(release, change):
    case = release()
    if "metrics" in change:
        case.data["metrics"].update(change["metrics"])
    else:
        case.data.update(change)
    case.save()
    result = case.invoke()
    assert result["review_status"] == "unverified" and not case.calls


@pytest.mark.parametrize(
    ("group", "change"),
    [
        ("candidate", {"tp": 3, "tn": 5}),  # Same total, wrong control count.
        ("candidate", {"tn": 0}),
        ("candidate", {"fp": False}),
        ("candidate", {"precision": float("nan")}),
        ("candidate", {"recall": 0.95}),
        ("candidate", {"false_positive_rate": 0.01}),
        ("finding", {"tp": 0}),
        ("finding", {"fp": -1}),
        ("finding", {"fp": 1}),
        ("finding", {"fn": 1}),
        ("finding", {"severity_accuracy": 0.99}),
        ("finding", {"recall": True}),
    ],
)
def test_inconsistent_receipt_never_authorizes_review(release, group, change):
    case = release()
    case.data["metrics"][group].update(change)
    case.save()
    result = case.invoke()
    assert result["review_status"] == "unverified" and not case.calls


def finding():
    return dict(
        rule="boundaries",
        file="processor.py",
        line=2,
        severity="critical",
        category="architecture",
        expected="No direct print",
        observed="Direct print",
        evidence="print(0)",
        impact="Unexpected stdout",
        description="Writes to stdout",
        recommendation="Return the value",
        suggested_test="Check captured stdout",
    )


def test_exact_evidence_is_advisory(release):
    case = release()
    case.response.update(verdict="changes_requested", findings=[finding()])
    result = case.invoke()
    assert (
        result["status"] == "reported"
        and result["review_status"] == "changes_requested"
    )
    (item,) = [item for item in result["findings"] if item["source"] == "reviewer"]
    assert item["severity"] == "advisory" and item["reviewer_severity"] == "critical"
    assert item["criterion"] == "boundaries" and item["evidence"] == "print(0)"
    assert item["expected"] == "No direct print" and item["observed"] == "Direct print"


@pytest.mark.parametrize(
    "change",
    [
        {"rule": None},
        {"rule": "other"},
        {"category": "requirements"},
        {"expected": None},
        {"observed": None},
        {"impact": None},
        {"evidence": "print"},
        {"evidence": "print(1)"},
        {"line": 1},
        {"line": 3},
        {"file": "README.md", "line": 1, "evidence": "excluded repository content"},
    ],
)
def test_unsupported_claim_has_no_authority(release, change):
    case = release()
    item = finding() | change
    case.response.update(
        verdict="changes_requested",
        findings=[{k: v for k, v in item.items() if v is not None}],
    )
    result = case.invoke()
    assert len(case.calls) == 1
    assert result["status"] == "reported" and result["review_status"] == "unverified"
    assert not result["findings"]


def test_calibration_revoked_before_dispatch(release, monkeypatch):
    case = release()
    original = rubric.request

    def withdraw(context, head, criteria, trigger):
        if trigger == "release":
            case.report.unlink()
        return original(context, head, criteria, trigger)

    monkeypatch.setattr(rubric, "request", withdraw)
    assert case.invoke()["review_status"] == "unverified"
    assert not case.calls


def test_effective_prompt_invalidates_calibration(release, monkeypatch):
    case = release()
    monkeypatch.setattr(rubric.reviewer, "guidance", lambda request: "different")
    assert case.invoke()["review_status"] == "unverified"
    assert not case.calls


def test_revoked_during_review_discards_response(release, monkeypatch):
    case = release()

    def revoke(self, request, timeout):
        case.calls.append(request)
        case.grant.unlink()
        return json.dumps(case.response).encode()

    monkeypatch.setattr(CodexReviewer, "review", revoke)
    result = case.invoke()
    assert len(case.calls) == 1
    assert result["review_status"] == "unverified" and "review" not in result


def test_pass_cannot_clear_static_failure(release, repo):
    case = release()
    (repo / "Guide.md").write_text("`demo run`\n| `demo run --limit` | `2` |\n")
    commit(repo)
    result = case.invoke(code=1)
    assert len(case.calls) == 1 and result["status"] == "failed"
    assert "DOC_DEFAULT" in {item["rule"] for item in result["findings"]}
