import shutil
import tomllib
from pathlib import Path

import pytest
from rich.text import Text
from typer import testing
from typer.main import get_command

from software_factory.cli import app
from software_factory.workspace import git

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/events"


@pytest.fixture(scope="session")
def _repo_template(tmp_path_factory):
    target = shutil.copytree(
        EXAMPLE / "repo", tmp_path_factory.mktemp("baseline") / "repo"
    )
    git(target, "init")
    git(target, "add", ".")
    git(
        target,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "baseline",
    )
    return target


@pytest.fixture
def repo(tmp_path, _repo_template):
    # Copy the full .git directory too. Never share objects or refs between tests.
    target = shutil.copytree(_repo_template, tmp_path / "target")
    # The copied index still describes the template's inodes and timestamps.
    git(target, "update-index", "--refresh")
    return target


@pytest.fixture
def example():
    return EXAMPLE


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    # Direct CliRunner calls and installer receipts also need isolated defaults.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "state"))


@pytest.fixture(scope="session")
def _factory_command():
    return get_command(app)


@pytest.fixture
def factory(_factory_command):
    def invoke(*args, code=0):
        # Reuse only the fixed command tree. Each call still parses its own
        # arguments and gets a fresh runner, context and output streams.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                testing,
                "_get_command",
                lambda target: (
                    _factory_command if target is app else get_command(target)
                ),
            )
            result = testing.CliRunner().invoke(app, list(map(str, args)))
        assert result.exit_code == code, (result.output, result.exception)
        # Typer highlights individual flag fragments on GitHub Actions.
        if code == 2 and "\x1b[" in result.output:
            return Text.from_ansi(result.output).plain
        return result.output

    return invoke


@pytest.fixture
def self_image():
    project = tomllib.loads((EXAMPLE.parents[1] / "pyproject.toml").read_text())[
        "project"
    ]
    return "software-factory-self:" + project["version"]
