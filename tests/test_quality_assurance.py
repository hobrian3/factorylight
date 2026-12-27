import json
from types import SimpleNamespace

import pytest

from software_factory import evaluation
from software_factory.test_quality import flags


def test_nested_helper_does_not_preserve_direct_assertion():
    base = "def test_payload(): assert payload == expected"
    source = "def test_payload():\n    def test_unused(): assert payload == expected"
    assert flags(source, baseline=base) == [
        "assertion_removed_or_changed",
        "no_meaningful_assertion",
    ]


@pytest.mark.parametrize(
    "body, expected",
    [
        ("assert proc.returncode == 2", ["exit_only_check_behavior"]),
        ("assert 0 != result.exit_code", ["exit_only_check_behavior"]),
        ("assert proc.returncode == 2; assert 'invalid' in proc.stderr", []),
        ("assert proc.returncode == 2; self.assertIn('invalid', proc.stderr)", []),
        ("assert True or actual", ["no_meaningful_assertion"]),
        ("assert actual or True", ["no_meaningful_assertion"]),
        ("assert read() != read()", []),
        ("assert process(x) == process(x)", ["no_meaningful_assertion"]),
        ("assert actual == actual", ["no_meaningful_assertion"]),
    ],
)
def test_behavior_checks(body, expected):
    assert flags("def test_result(self): " + body) == expected


@pytest.mark.parametrize(
    "codes, output, expected",
    [
        ((0, 0), "", ["surviving_defect"]),
        ((1, 1), "E   assert 1 == 2", ["fails_reference_check_specification"]),
        ((1, 5), "E   assert 1 == 2", ["test_execution_error"]),
        ((1, 0), "E       assert 1 == 2", []),
        ((1, 0), "E   AssertionError: wrong answer", []),
        (
            (1, 0),
            "E   RuntimeError: expected AssertionError",
            ["check_unexpected_test_failure"],
        ),
        (
            (1, 0),
            "E       assert 1 == 2\nE   ValueError: bad",
            ["check_unexpected_test_failure"],
        ),
        (
            (1, 0),
            "E       assert 1 == 2\nERROR test_generated.py::test_b",
            ["check_unexpected_test_failure"],
        ),
    ],
)
def test_probe_requires_assertion_evidence(
    tmp_path, monkeypatch, codes, output, expected
):
    def pairs(directory, db, repo, cases, tests):
        for defective, code in zip((True, False), codes, strict=True):
            path = directory / str(defective)
            path.mkdir()
            status = "failed" if defective else "passed"
            probe = dict(
                status="failed" if code else "passed",
                exit_code=code,
                output=output if code == 1 else "",
            )
            (path / "probe.json").write_text(json.dumps(probe))
            run = SimpleNamespace(path=path, report={"patch_sha256": "fixture"})
            yield run, cases[0], defective, status

    monkeypatch.setattr(evaluation, "setup", lambda out: (tmp_path, None))
    monkeypatch.setattr(evaluation, "pairs", pairs)
    source = tmp_path / "generated_test.py"
    source.write_text("def test_payload(): assert process(data) == expected")
    report = evaluation.validate(tmp_path, "identifiers", source)
    assert report["test_quality_flags"] == expected
    assert [r["hidden"] for r in report["rows"]] == ["failed", "passed"]
    assert [r["generated_tests"] for r in report["rows"]] == [
        "failed" if code else "passed" for code in codes
    ]
