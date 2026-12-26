import pytest

from software_factory import improvements


@pytest.mark.parametrize("command", ["list", "inspect", "implement"])
def test_improvements_help_exits_successfully(factory, command):
    output = factory("improvements", command, "--help")
    assert "Usage:" in output
    assert "Independent verification unavailable" not in output


@pytest.mark.parametrize("args", [("inspect",), ("list", "--unknown")])
def test_improvements_usage_errors(factory, args):
    output = factory("improvements", *args, code=2)
    assert "Usage:" in output
    assert "Independent verification unavailable" not in output


def test_improvements_runtime_error_stays_private(factory, monkeypatch):
    def fail(db, root):
        raise RuntimeError("private detail")

    monkeypatch.setattr(improvements, "refresh", fail)
    output = factory("improvements", "list", code=2)
    assert "Independent verification unavailable" in output
    assert "private detail" not in output
