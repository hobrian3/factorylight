from typer.testing import CliRunner

from software_factory.cli import app
from software_factory.skills import sync


def test_skill_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cli = CliRunner()
    root = tmp_path / ".agents/skills"
    for _ in range(2):
        assert cli.invoke(app, ["skills", "install"]).exit_code == 0
    assert {p.parent.name for p in root.glob("factory-*/SKILL.md")} == {
        "factory-create-task",
        "factory-onboard-repo",
        "factory-review",
        "factory-run",
        "factory-self-improve",
        "factory-triage",
    }
    listed = cli.invoke(app, ["skills", "list"])
    assert listed.exit_code == 0 and "factory-review" in listed.output
    other = root / "factory-review"
    other.unlink()
    other.mkdir()
    (other / "mine").write_text("user")
    conflict = cli.invoke(app, ["skills", "install"])
    assert conflict.exit_code == 1 and "factory-review conflict" in conflict.output
    assert cli.invoke(app, ["skills", "uninstall"]).exit_code == 0
    assert (other / "mine").read_text() == "user"
    assert list(root.iterdir()) == [other]


def test_only_explicit_commands_link_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cli = CliRunner()
    root = tmp_path / ".agents/skills"
    assert "factory-review available" in cli.invoke(app, ["skills", "list"]).output
    assert cli.invoke(app, ["skills", "uninstall"]).exit_code == 0
    sync()  # Older updaters call this Python hook during tool validation.
    assert not root.parent.exists()

    root.mkdir(parents=True)
    custom = root / "factory-review"
    custom.symlink_to(tmp_path / "user-skill")
    link = root / "factory-run"
    for _ in range(2):
        result = cli.invoke(app, ["skills", "sync"])
        assert result.exit_code == 0 and "factory-review conflict" in result.output
        assert link.is_symlink() and (link / "SKILL.md").is_file()
        link.unlink()
    assert cli.invoke(app, ["skills", "uninstall"]).exit_code == 0
    assert custom.readlink() == tmp_path / "user-skill"
    assert list(root.iterdir()) == [custom]
