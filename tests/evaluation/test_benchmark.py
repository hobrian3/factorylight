import json
from dataclasses import replace
from pathlib import Path

import pytest

from software_factory import evaluation
from software_factory.agents import LIVE_AGENTS, ScriptedAgent
from software_factory.agents.reviewer import (
    LIVE_REVIEWERS,
    ReviewInput,
    ScriptedReviewer,
)
from software_factory.agents.roles import ROLES
from software_factory.evaluation import CASES, benchmark
from software_factory.execution.review import review_once
from software_factory.test_quality import flags
from software_factory.workspace import git


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args):
        pytest.fail("Unexpected live provider")

    for adapter in LIVE_AGENTS.values():
        monkeypatch.setattr(adapter, "propose", unexpected)
    for adapter in LIVE_REVIEWERS.values():
        monkeypatch.setattr(adapter, "review", unexpected)


def test_budget_without_execution(factory, tmp_path):
    catalog = json.loads(factory("eval", "list"))
    assert len(catalog["scenarios"]) >= 10 and "boundary" in catalog["scenarios"]
    pilot = json.loads(factory("eval", "compare"))
    assert catalog["configs"] == ["one-shot", "repair", "review"]
    assert pilot["version"] == 2 and pilot["execution_type"] == "plan"
    assert pilot["max_calls"] == 7
    assert [
        (c["config"], c["implementation_calls_max"], c["review_calls_max"])
        for c in pilot["configurations"]
    ] == [
        ("one-shot", 1, 0),
        ("repair", 2, 0),
        ("review", 2, 2),
    ]
    smoke = json.loads(
        factory(
            "eval",
            "compare",
            "--configs",
            "one-shot,review",
            "--max-retries",
            0,
            "--agent",
            "copilot",
            "--agent-model",
            "implementation",
            "--review-agent",
            "copilot",
            "--review-model",
            "independent",
        )
    )
    assert smoke["max_calls"] == 3
    first, reviewed = smoke["configurations"]
    assert first["review_agent"] is first["review_model"] is None
    assert first["agent"] == reviewed["agent"] == reviewed["review_agent"] == "copilot"
    assert first["agent_model"] == reviewed["agent_model"] == "implementation"
    assert reviewed["review_model"] == "independent"
    default = json.loads(
        factory("eval", "compare", "--configs", "review", "--agent", "copilot")
    )
    (pair,) = default["configurations"]
    assert (pair["agent"], pair["review_agent"]) == ("copilot", "codex")
    full = json.loads(factory("eval", "compare", "--suite", "regression"))
    assert full["max_calls"] == 7 * len(CASES)
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--live", "--agent", "codex"],
        ["--live", "--agent", "codex", "--max-calls", 6],
        ["--demo", "--live"],
        ["--configs", "review,review"],
        ["--configs", "G"],
        ["--max-calls", 7],
        ["--demo", "--agent-model", "x"],
        ["--demo", "--review-agent", "copilot"],
    ],
)
def test_budget_guards(factory, args):
    expected = (
        "--max-calls of at least"
        if "--live" in args and "--demo" not in args
        else "distinct configurations"
        if "--configs" in args
        else "Live and scripted settings"
    )
    assert expected in factory("eval", "compare", *args, code=2)


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["--live", "--max-calls", 7], "Choose --agent"),
        (["--agent", "unknown"], "Choose --agent"),
        (["--review-agent", "unknown"], "Choose --review-agent"),
        (
            ["--configs", "repair", "--review-model", "x"],
            "require the review configuration",
        ),
        (["--max-retries", 0], "zero retries"),
    ],
)
def test_invalid_selection(factory, args, error):
    assert error in factory("eval", "compare", *args, code=2)


def test_registered_agents_without_matrix_changes(factory, monkeypatch, tmp_path):
    calls = []

    class SecondReviewer:
        usage = None

        def __init__(self, model):
            self.model = model

        def review(self, request, timeout):
            calls.append((self.model, request, timeout))
            return b'{"schema_version":1,"verdict":"passed","summary":"Checked","findings":[]}'

    monkeypatch.setitem(LIVE_AGENTS, "future", LIVE_AGENTS["codex"])
    # Static registration populates both tables before dispatch.
    assert LIVE_REVIEWERS.items() <= ROLES["reviewer"].items()
    monkeypatch.setitem(LIVE_REVIEWERS, "second", SecondReviewer)
    monkeypatch.setitem(ROLES["reviewer"], "second", SecondReviewer)
    plan = json.loads(
        factory(
            "eval",
            "compare",
            "--agent",
            "future",
            "--review-agent",
            "second",
            "--review-model",
            "independent",
        )
    )
    assert [(c["agent"], c["review_agent"]) for c in plan["configurations"]] == [
        ("future", None),
        ("future", None),
        ("future", "second"),
    ]
    reviewed = plan["configurations"][-1]
    request = ReviewInput(
        task=None,
        base_commit="a" * 40,
        patch_sha256="b" * 64,
        diff="-old\n+new",
        original={"sample.txt": "old"},
        candidate={"sample.txt": "new"},
        verification={},
    )
    result = review_once(
        tmp_path,
        request,
        None,
        request.model_dump(include={"base_commit", "patch_sha256"}),
        mode=reviewed["review_mode"],
        provider=reviewed["review_agent"],
        model=reviewed["review_model"],
        fixtures=None,
    )
    assert calls == [("independent", request, 300)]
    assert result["provider"] == "second" and result["verdict"] == "passed"
    assert "second" not in ROLES["planner"]
    assert "Choose --agent" in factory("eval", "compare", "--agent", "second", code=2)
    for name in ("future", "pi"):
        assert "Choose --review-agent" in factory(
            "eval", "compare", "--review-agent", name, code=2
        )


def test_credential_preflight(factory, monkeypatch, tmp_path):
    monkeypatch.setattr(benchmark.shutil, "which", lambda _: "stub")
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    result = factory(
        "eval",
        "compare",
        "--configs",
        "review",
        "--agent",
        "codex",
        "--review-agent",
        "copilot",
        "--live",
        "--max-calls",
        4,
        code=2,
    )
    assert "COPILOT_GITHUB_TOKEN" in result
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize(
    "source,flag",
    [
        ("pass", "no_tests_found"),
        ("def test_empty(): pass", "no_meaningful_assertion"),
        ("def test_empty(): assert True", "no_meaningful_assertion"),
        ("def test_empty(): assert actual == actual", "no_meaningful_assertion"),
        ("def test_skipped(): pytest.skip()", "skipped_verification"),
        ("def test_mock(): assert Mock()", "check_mocked_behavior"),
        ("def test_incomplete(", "invalid_test_source"),
    ],
)
def test_weak_checks(source, flag):
    assert flag in flags(source)


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("assert value == 2", "assert value", True),
        ("assert value; assert count", "assert count", True),
        ("assert value; assert value", "assert value", True),
        ("assert value", "assert (value), 'message'; assert count", False),
        ("assert value; assert count", "assert count; assert value", False),
    ],
)
def test_assertion_advice(before, after, expected):
    def source(body):
        return (
            f"class TestA:\n    async def test_result(self): {body}\n"
            "class TestB:\n    def test_result(self): assert value\n"
        )

    advice = flags(source(after), baseline=source(before))
    assert ("assertion_removed_or_changed" in advice) is expected


def test_conditional_assertion_change():
    base = """try:
    import optional
except ImportError:
    if enabled:
        def test_fallback():
            assert value == 2
"""
    assert flags(base.replace(" == 2", ""), baseline=base) == [
        "assertion_removed_or_changed"
    ]


def test_nested_assertion_change():
    base = """class TestOuter:
    class TestInner:
        def test_value(self):
            value = 1
            assert value == 2
"""
    assert flags(base.replace(" == 2", ""), baseline=base) == [
        "assertion_removed_or_changed"
    ]


@pytest.mark.parametrize("baseline", [b"def test_invalid(", b"\xff"])
def test_unreadable_assertion_baseline_is_advisory(baseline):
    assert flags("def test_ok(): assert value", baseline=baseline) == [
        "assertion_comparison_unavailable"
    ]


@pytest.mark.docker
def test_tests_only_patch_and_erased_assertion(factory, repo, example, tmp_path):
    check_erasure(
        factory, repo, example, tmp_path, 128_000, "assertion_removed_or_changed"
    )


@pytest.mark.docker
def test_oversized_assertion_baseline(factory, repo, example, tmp_path):
    check_erasure(
        factory, repo, example, tmp_path, 128_001, "assertion_comparison_unavailable"
    )


def check_erasure(factory, repo, example, tmp_path, size, warning):
    (repo / "test_api.py").write_text(
        "def test_api(): assert process([]) == []\n#".ljust(size, "x")
    )
    git(repo, "add", "test_api.py")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "Checks",
    )
    task = tmp_path / "task.toml"
    task.write_text(
        (example / "task.toml")
        .read_text()
        .replace('["processor.py"]', '["processor.py","test_api.py"]')
    )
    (tmp_path / "1.json").write_text(
        json.dumps(
            dict(
                summary="tests",
                files=[dict(path="test_api.py", content="def test_api(): pass")],
            )
        )
    )
    key = factory(
        "run",
        "--repo",
        repo,
        "--task",
        task,
        "--verification",
        example / "verification.toml",
        "--demo",
        "--fixtures",
        tmp_path,
        "--max-retries",
        0,
        code=1,
    ).split()[1]
    report = json.loads(factory("inspect", key))
    attempt = report["attempts"][0]
    assert attempt["status"] == "rejected"
    assert set(attempt["test_quality_flags"]["test_api.py"]) == {
        "existing_verification_changed",
        warning,
        "no_meaningful_assertion",
    }
    assert "assert" in (repo / "test_api.py").read_text()


@pytest.mark.docker
def test_matched_repair_has_blind_context_and_replays(factory, monkeypatch):
    requests = []
    reviews = []
    propose = ScriptedAgent.propose
    review = ScriptedReviewer.review

    def record(self, request, timeout):
        requests.append(request)
        return propose(self, request, timeout)

    def inspect(self, request, timeout):
        reviews.append(request)
        return review(self, request, timeout)

    monkeypatch.setattr(ScriptedAgent, "propose", record)
    monkeypatch.setattr(ScriptedReviewer, "review", inspect)
    result = json.loads(
        factory("eval", "compare", "--configs", "one-shot,review", "--demo")
    )
    assert result["execution_type"] == "scripted"
    one, repaired = result["rows"]
    assert (
        one["base_commit"] == repaired["base_commit"]
        and one["image_id"] == repaired["image_id"]
    )
    assert one["status"] == "failed" and one["hidden"] is None
    assert repaired["agent"] == repaired["review_agent"] == "scripted"
    assert repaired["hidden"] == repaired["status"] == "passed"
    assert result["metrics"]["review"]["repair_effectiveness"] == 1
    assert len(requests) == 3 and requests[-1].feedback
    assert len(reviews) == 1
    for request in requests + reviews:
        payload = request.model_dump_json()
        for forbidden in (
            "holdout",
            "defective",
            "reference_solution",
            "value.lower()",
            '"A"',
            "expected_severity",
        ):
            assert forbidden not in payload
    directory = Path(result["directory"])
    assert git(directory / "repo", "ls-files") == b"processor.py\n"
    assert git(directory / "repo", "rev-list", "--count", "HEAD").strip() == b"1"
    assert json.loads(factory("replay", repaired["run_id"], "--out", directory))[
        "matches"
    ]
    assert len(requests) == 3 and len(reviews) == 1


PROPERTY = """from itertools import product
from processor import process

def test_exact_stable_distinct():
    for size in range(4):
        for sequence in product(("A", "a", "B"), repeat=size):
            items = list(sequence)
            assert process(items + items) == list(dict.fromkeys(items))
"""


@pytest.mark.docker
@pytest.mark.parametrize(
    "source,expected",
    [
        (PROPERTY, set()),
        (
            "from processor import process\ndef test_basic(): assert process(['a','a']) == ['a']",
            {"surviving_defect"},
        ),
        (
            "from processor import process\ndef test_wrong(): assert process(['A','a']) == ['A']",
            {"fails_reference_check_specification", "surviving_defect"},
        ),
        (
            "from unittest.mock import Mock\ndef test_mock(): assert Mock(return_value=1)()==1",
            {"check_mocked_behavior", "surviving_defect"},
        ),
    ],
)
def test_generated_quality(factory, tmp_path, source, expected):
    probe = tmp_path / "generated.py"
    probe.write_text(source)
    result = json.loads(
        factory(
            "eval",
            "run",
            "--suite",
            "identifiers",
            "--tests",
            probe,
            code=int(bool(expected)),
        )
    )
    assert set(result["test_quality_flags"]) == expected
    assert [row["hidden"] for row in result["rows"]] == ["failed", "passed"]
    if not expected:
        assert [row["generated_tests"] for row in result["rows"]] == [
            "failed",
            "passed",
        ]


@pytest.mark.docker
def test_crash_is_not_a_calibrated_defect(tmp_path, monkeypatch):
    original = next(c for c in CASES if c.name == "identifiers")
    # The seeded lower() call raises on the invalid calibration input.
    monkeypatch.setattr(
        evaluation, "CASES", (replace(original, hidden=([1], [1], [])),)
    )
    with pytest.raises(RuntimeError, match="Verification infrastructure failed"):
        evaluation.validate(tmp_path, "regression", None)
    assert not list(tmp_path.rglob("validation.json"))
