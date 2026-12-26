import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

runner = runpy.run_path(str(Path(__file__).parents[1] / "scripts/parallel_tests.py"))


@pytest.mark.parametrize("key", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"])
def test_reject_locator_before_git(monkeypatch, key, tmp_path):
    monkeypatch.setenv(key, str(tmp_path))
    with pytest.raises(SystemExit, match="repository overrides"):
        runner["clean_head"](tmp_path / "absent")


def test_untracked_test_blocks_snapshot_even_if_hidden(repo):
    assert runner["clean_head"](repo)
    subprocess.run(
        ["git", "config", "status.showUntrackedFiles", "no"], cwd=repo, check=True
    )
    (repo / "test_untracked.py").touch()
    with pytest.raises(SystemExit, match="Commit changes"):
        runner["clean_head"](repo)


@pytest.mark.parametrize("workers", [2, 3, 4])
def test_parallel_partition(workers):
    serial = [
        f"tests/{path}.py::test_case"
        for path in (
            "test_dependencies",
            "test_final_image",
            "test_harness",
            "integration/test_delivery",
            "test_new_file",
        )
    ]
    review = [f"tests/evaluation/test_review.py::test_case[{n}]" for n in range(9)]
    inventory = serial + review + ["tests/test_issue_delivery.py::test_case"]
    results = []
    for index in range(-1, workers):
        shard = runner["Shard"](index, workers)
        items = [SimpleNamespace(nodeid=node) for node in inventory]
        shard.pytest_collection_modifyitems(Mock(), items)
        for item in items:
            shard.pytest_runtest_logreport(
                SimpleNamespace(
                    when="call", passed=True, skipped=False, nodeid=item.nodeid
                )
            )
        if index == -1:
            assert shard.passed == serial
        else:
            assert set(shard.passed).intersection(review) == set(review[index::workers])
            results.append((shard.inventory, shard.passed))
    runner["verify"](inventory, serial, results)


@pytest.mark.parametrize("phase", ["collection", "teardown"])
def test_worker_rejects_skips_even_when_pytest_returns_zero(
    monkeypatch, tmp_path, phase
):
    def skipped(args, plugins):
        (shard,) = plugins
        shard.inventory = ["test_ok"]
        shard.passed = ["test_ok"]
        if phase == "collection":
            shard.pytest_collectreport(
                SimpleNamespace(skipped=True, nodeid="test_module.py")
            )
        else:
            shard.pytest_runtest_logreport(
                SimpleNamespace(skipped=True, when=phase, nodeid="test_ok")
            )
        return 0

    output = tmp_path / "results.json"
    monkeypatch.setattr("sys.argv", ["worker", "-1", "2", str(output)])
    monkeypatch.setattr(pytest, "main", skipped)
    with pytest.raises(SystemExit, match="Skipped"):
        runner["worker"]()
    assert not output.exists()


@pytest.mark.parametrize(
    ("collected", "passed"),
    [(["other"], ["a"]), (["a"], []), (["a"], ["a", "a"]), (["a"], ["other"])],
)
def test_parallel_command_rejects_collection_or_result_drift(collected, passed):
    with pytest.raises(SystemExit):
        runner["verify"](["a"], [], [(collected, passed)])
