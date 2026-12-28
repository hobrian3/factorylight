import json

import pytest
from test_requirements import commit, report
from test_requirements import delivery as delivery

SMOKE_TEST = """import subprocess
import unittest


class SmokeTest(unittest.TestCase):
    def test_empty(self):
        output = subprocess.check_output(["python", "-B", "exporter.py"], input=b"[]")
        self.assertEqual(output.strip(), b"[]")
"""

PROJECT_TEST = """import json
import subprocess
import unittest


class ExportTest(unittest.TestCase):
    def test_same_trace(self):
        spans = [{"trace_id": "x", "span_id": name} for name in ("b", "a")]
        output = subprocess.check_output(
            ["python", "-B", "exporter.py"], input=json.dumps(spans).encode()
        )
        self.assertEqual(json.loads(output), spans)
"""


@pytest.mark.docker
def test_project_test_cannot_override_parent_link(factory, delivery, tmp_path):
    repo, task = delivery[3], delivery[5]
    (repo / "test_smoke.py").write_text(SMOKE_TEST)
    commit(repo)
    task.write_text(
        task.read_text().replace('["exporter.py"]', '["exporter.py", "test_export.py"]')
    )
    profile = task.with_name("verification.toml")
    profile.write_text(
        profile.read_text().replace('["data"]', '["commands", "data"]')
        + """
[[harness.commands]]
name = "project"
image = "python:3.12-slim"
command = ["python", "-B", "-m", "unittest", "discover"]
"""
    )
    for fixture in (task.parent / "fixtures").glob("*.json"):
        proposal = json.loads(fixture.read_text())
        proposal["files"].append(dict(path="test_export.py", content=PROJECT_TEST))
        fixture.write_text(json.dumps(proposal))

    protected = (profile, task.parent / "cases.json", delivery[-1])
    approved = {path: path.read_bytes() for path in protected}
    factory(*delivery, "--max-retries", "1")
    assert all(path.read_bytes() == content for path, content in approved.items())
    run = report(factory)
    attempts = tmp_path / "state" / run["run_id"] / "attempts"
    bad, fixed = run["attempts"]
    assert [bad["status"], fixed["status"]] == ["failed", "passed"]
    assert run["status"] == "passed"
    for number, attempt in enumerate((bad, fixed), 1):
        patch = (attempts / f"{number:03d}" / "change.patch").read_text()
        assert "+    def test_same_trace(self):" in patch
        project, data = attempt["project_checks"]
        assert project["name"] == "project" and project["status"] == "passed"
        assert data["name"] == "data" and data["status"] == attempt["status"]
        assert data["checks"]["cases"] == {
            "distinct-spans": "passed",
            "parent-link": attempt["status"],
        }
