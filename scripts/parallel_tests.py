"""Run the full contributor suite in disposable clones of a clean, trusted HEAD."""

import argparse
import json
import os
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Only audited files may overlap. Keep new files and daemon-wide fixtures serial.
# Approximate longest first. Alternate direction on each row to balance the work.
PARALLEL = """
issue_delivery cleanup evaluation/test_corpus parallel evaluation/test_benchmark
requirements integrity replay bundle improvements queue copilot onboarding
comparison drafts evidence traceability findings continuous evidence_source
maintenance issue_revalidation issue_approval git_review updates pi issue_intake
metrics documentation factory execution_benchmark skills evidence_rules base_images
""".split()


def assignments(workers):
    groups = {}
    for i, name in enumerate(PARALLEL):
        row, column = divmod(i, workers)
        path = name if "/" in name else f"test_{name}"
        groups[f"tests/{path}.py"] = column if row % 2 else workers - 1 - column
    return groups


class Shard:
    def __init__(self, index, workers):
        self.index = index
        self.workers = workers
        self.passed = []
        self.skipped = []

    def pytest_collection_modifyitems(self, config, items):
        self.inventory = [item.nodeid for item in items]
        groups = assignments(self.workers)
        review = 0
        selected, deselected = [], []
        for item in items:
            path = item.nodeid.partition("::")[0]
            if path == "tests/evaluation/test_review.py":
                group = review % self.workers
                review += 1
            else:
                group = groups.get(path, -1)
            (selected if group == self.index else deselected).append(item)
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)

    def pytest_collectreport(self, report):
        if report.skipped:
            self.skipped.append(report.nodeid)

    def pytest_runtest_logreport(self, report):
        if report.skipped:
            self.skipped.append(report.nodeid)
        elif report.when == "call" and report.passed:
            self.passed.append(report.nodeid)


def verify(inventory, passed, shards):
    counts = Counter(passed)
    for collected, results in shards:
        if collected != inventory:
            raise SystemExit("Test collection differs between clones.")
        counts.update(results)
    if len(set(inventory)) != len(inventory) or counts != Counter(inventory):
        raise SystemExit("Missing, skipped or duplicate test results.")


def clean_head(root):
    overrides = {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    }
    if overrides.intersection(os.environ):
        raise SystemExit("Unset Git repository overrides before creating test clones.")
    if subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=all"], cwd=root
    ):
        raise SystemExit(
            "Commit changes first or run pytest directly in this checkout."
        )
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=(2, 3, 4), default=4)
    workers = parser.parse_args().workers
    if os.environ.get("PYTEST_ADDOPTS"):
        raise SystemExit("Unset PYTEST_ADDOPTS to run the full suite.")
    head = clean_head(ROOT)
    with tempfile.TemporaryDirectory(prefix="factory-tests-") as tmp:

        def execute(index):
            checkout = Path(tmp) / str(index)
            subprocess.run(
                [
                    "git",
                    "clone",
                    "-q",
                    "--no-checkout",
                    "--no-hardlinks",
                    str(ROOT),
                    str(checkout),
                ],
                check=True,
            )
            subprocess.run(
                ["git", "checkout", "-q", "--detach", head], cwd=checkout, check=True
            )
            env = os.environ.copy()
            for key in ("UV_PROJECT_ENVIRONMENT", "PYTHONPATH", "VIRTUAL_ENV"):
                env.pop(key, None)
            output = Path(tmp) / f"{index}.json"
            subprocess.run(
                [
                    "uv",
                    "run",
                    "--locked",
                    "--offline",
                    "python",
                    "-c",
                    "from scripts.parallel_tests import worker; worker()",
                    str(index),
                    str(workers),
                    str(output),
                ],
                cwd=checkout,
                env=env,
                check=True,
            )
            return json.loads(output.read_text())

        inventory, passed = execute(-1)
        with ThreadPoolExecutor(workers) as pool:
            verify(inventory, passed, pool.map(execute, range(workers)))
        print(f"{len(inventory)} distinct tests passed at {head}")


def worker():
    import sys

    import pytest

    index, workers, output = sys.argv[1:]
    shard = Shard(int(index), int(workers))
    status = pytest.main(["-q", "--tb=short"], plugins=[shard])
    if status:
        raise SystemExit(status)
    if shard.skipped:
        raise SystemExit(f"Skipped during collection or execution: {shard.skipped}")
    Path(output).write_text(json.dumps([shard.inventory, shard.passed]))


if __name__ == "__main__":
    run()
