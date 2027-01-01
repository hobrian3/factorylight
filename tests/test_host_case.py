"""Linked issue names must not weaken exact PR repository identity."""

from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from software_factory import downstream, host_policy, host_registry, manager


@pytest.fixture
def register(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    key = tmp_path / "fixture"
    key.touch(mode=0o600)
    key.write_text("Not a key")

    def invoke(target, *flags):
        return CliRunner().invoke(
            manager.app,
            [
                "register-pr",
                target,
                "--repository-id",
                "99",
                "--base",
                "main",
                "--app-id",
                "11",
                "--installation-id",
                "12",
                "--app-slug",
                "fixture",
                "--controller",
                "local",
                "--pin",
                "a" * 40,
                "--key",
                str(key),
                *flags,
            ],
        )

    return invoke


def test_mixed_case_link_is_unsupported(register):
    with manager.command() as db:
        db.execute(
            "INSERT INTO repos(key,target,paths) VALUES('github.com:99','acme/widget','[]')"
        )
    result = register("Acme/Widget", "--managed")
    assert result.exit_code == 2
    assert "Mixed-case repository names are unsupported" in result.output
    with manager.registry() as db:
        assert host_registry.find(db, "acme/widget") is None

    # A lowercase local registration must not accept a mixed-case remote.
    assert register("acme/widget", "--managed").exit_code == 0
    with manager.registry() as db:
        context = host_registry.context(host_registry.get(db, "acme/widget"))
    api = SimpleNamespace(
        context=context,
        request=lambda path: {"total_count": 1, "repositories": [{"id": 99}]},
        get=lambda path: {
            "id": 99,
            "full_name": "Acme/Widget",
            "default_branch": "main",
            "allow_merge_commit": True,
            "archived": False,
        },
    )
    with pytest.raises(downstream.Hold, match="Check repository"):
        host_policy.authority(api, {})


def test_unlinked_registration_preserves_case(register):
    assert register("Acme/Widget").exit_code == 0
    with manager.registry() as db:
        row = host_registry.get(db, "Acme/Widget")
        assert host_registry.context(row).repo == "Acme/Widget"
        with pytest.raises(ValueError, match="exact registration name"):
            host_registry.get(db, "acme/widget")
