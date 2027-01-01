"""Offline, synthetic GitHub CLI report and exact merge transport checks."""

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from software_factory import host_github as host

TOKEN = b"gho_synthetic"
EXACT = (7, "a" * 40)


@pytest.fixture
def reader(monkeypatch):
    ctx = SimpleNamespace(
        repo="example/project",
        repository_id=9,
        ref="refs/heads/main",
        gh_login="operator",
        gh_user_id=1,
        app_id=0,
        installation_id=0,
        app_slug="",
        key="",
        key_sha256="",
    )
    monkeypatch.delenv("FACTORY_OFFLINE", raising=False)
    monkeypatch.delenv("UV_OFFLINE", raising=False)
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR", "GH_HOST", "GH_DEBUG"):
        monkeypatch.setenv(name, "unrelated")
    run = Mock(return_value=SimpleNamespace(stdout=TOKEN + b"\n"))
    monkeypatch.setattr(host.subprocess, "run", run)
    connection = Mock()
    monkeypatch.setattr(host.http.client, "HTTPSConnection", connection)
    response = connection.return_value.getresponse.return_value
    response.status = 200
    response.getheader.return_value = None
    response.read.return_value = b'{"login":"operator","id":1}'
    return ctx, run, connection, response


def test_pinned_login_and_scoped_reads(reader, capsys):
    ctx, run, connection, response = reader
    client = host.Client(ctx)
    run.assert_called_once()
    assert run.call_args.args == (
        ["/usr/bin/gh", "auth", "token", "--hostname", "github.com"],
    )
    options = run.call_args.kwargs
    assert set(options["env"]) <= {
        "HOME",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_RUNTIME_DIR",
    }
    assert options["stdout"] == subprocess.PIPE
    assert options["stdin"] == options["stderr"] == subprocess.DEVNULL
    assert options["check"] and options["timeout"] > 0
    response.read.return_value = b'{"id":9}'
    assert client.get("") == {"id": 9}
    response.read.return_value = b"[]"
    assert client.list_page(1) == ([], None)
    response.read.return_value = (
        b'{"data":{"repository":{"databaseId":9,"pullRequest":{}}}}'
    )
    assert client.review(7) == {}
    response.read.return_value = b'{"data":{"repository":{"databaseId":9,"owner":{"__typename":"User"},"ref":{}}}}'
    assert client.branch_rule("main") == {}
    calls = connection.return_value.request.call_args_list
    assert [call.args[:2] for call in calls] == [
        ("GET", "/user"),
        ("GET", "/repos/example/project"),
        (
            "GET",
            "/repos/example/project/pulls?state=open&sort=created&direction=asc&per_page=100&page=1",
        ),
        ("POST", "/graphql"),
        ("POST", "/graphql"),
    ]
    assert all(c.args == ("api.github.com",) for c in connection.call_args_list)
    assert all(c.args[3]["Authorization"] == "Bearer " + TOKEN.decode() for c in calls)
    assert TOKEN.decode() not in repr(capsys.readouterr()) + repr(client)


@pytest.mark.parametrize(
    "login,uid", [("other", 1), ("operator", 2), ("operator", True)]
)
@pytest.mark.parametrize("write", [False, True])
def test_identity_mismatch(reader, login, uid, write):
    ctx, _, connection, response = reader
    ctx.gh_merge = write
    response.read.return_value = json.dumps(dict(login=login, id=uid)).encode()
    with pytest.raises(host.InvalidIdentity):
        host.Client(ctx, write=write, exact=EXACT if write else None)
    assert connection.call_count == 1


@pytest.mark.parametrize(
    "failure",
    [
        b"",
        b"two\nlines",
        b"\xff",
        OSError(TOKEN),
        subprocess.TimeoutExpired("gh", 10, output=TOKEN),
    ],
)
def test_no_fallback_or_disclosure(reader, failure, capsys):
    ctx, run, connection, _ = reader
    if isinstance(failure, bytes):
        run.return_value.stdout = failure
    else:
        run.side_effect = failure
    with pytest.raises(host.InvalidIdentity) as error:
        host.Client(ctx)
    connection.assert_not_called()
    assert TOKEN.decode() not in repr(capsys.readouterr()) + str(error.value)


def test_no_credential_access_for_offline_or_wrong_scope(reader, monkeypatch):
    ctx, run, connection, _ = reader
    for options in (
        {"write": True},
        {"operation": "issue-read"},
        {"operation": "push"},
    ):
        with pytest.raises(host.InvalidIdentity):
            host.Client(ctx, **options)
    for field, value in (("app_id", 1), ("key", "/key"), ("gh_user_id", True)):
        with pytest.raises(host.InvalidIdentity):
            host.Client(SimpleNamespace(**(vars(ctx) | {field: value})))
    p = SimpleNamespace(host="github.com", target=ctx.repo, base="main")
    with pytest.raises(host.InvalidIdentity):
        host.remote_git(ctx, None, p, "fetch", "--no-tags", ctx.ref)
    monkeypatch.setenv("FACTORY_OFFLINE", "1")
    with pytest.raises(host.Error, match="offline"):
        host.Client(ctx)
    run.assert_not_called()
    connection.assert_not_called()


def test_exact_merge_requires_explicit_scope_before_authentication(reader):
    ctx, run, connection, _ = reader
    with pytest.raises(host.InvalidIdentity):
        host.Client(ctx, write=True, exact=EXACT)
    for flag in (False, 1, "true"):
        ctx.gh_merge = flag
        with pytest.raises(host.InvalidIdentity):
            host.Client(ctx, write=True, exact=EXACT)
    ctx.gh_merge = True
    with pytest.raises(host.InvalidIdentity):
        host.Client(ctx, exact=EXACT)
    for operation in ("issue-read", "prepare", "push", "update", "create"):
        with pytest.raises(host.InvalidIdentity):
            host.Client(ctx, write=True, exact=EXACT, operation=operation)
    for exact in (
        None,
        (),
        (7,),
        (*EXACT, 1),
        list(EXACT),
        (True, EXACT[1]),
        (0, EXACT[1]),
        (-1, EXACT[1]),
        ("7", EXACT[1]),
        (7, None),
        (7, "0" * 40),
        (7, "A" * 40),
        (7, "a" * 39),
    ):
        with pytest.raises(host.InvalidIdentity):
            host.Client(ctx, write=True, exact=exact)
    run.assert_not_called()
    connection.assert_not_called()


def test_exact_merge_only_once(reader):
    ctx, _, connection, response = reader
    ctx.gh_merge = True
    client = host.Client(ctx, write=True, exact=EXACT)
    path = client.prefix + "/pulls/7/merge"
    payload = {"sha": EXACT[1], "merge_method": "merge"}
    for route, body, method in (
        (path, payload, "POST"),
        (path, payload | {"sha": "b" * 40}, "PUT"),
        (path, payload | {"merge_method": "squash"}, "PUT"),
        (path, payload | {"extra": True}, "PUT"),
        (path + "?x=1", payload, "PUT"),
        (client.prefix + "/pulls/8/merge", payload, "PUT"),
        ("repos/other/project/pulls/7/merge", payload, "PUT"),
        (client.prefix + "/git/refs", {"sha": EXACT[1]}, "POST"),
    ):
        with pytest.raises(host.InvalidIdentity):
            client.request(route, body, method=method)
    response.read.return_value = b'{"merged":true}'
    assert client.merge(*EXACT) == {"merged": True}
    with pytest.raises(host.InvalidIdentity):
        client.merge(*EXACT)
    response.read.return_value = b'{"id":9}'
    assert client.get("") == {"id": 9}
    calls = connection.return_value.request.call_args_list
    assert [call.args[:2] for call in calls] == [
        ("GET", "/user"),
        ("PUT", "/" + path),
        ("GET", "/" + client.prefix),
    ]
    assert json.loads(calls[1].args[2]) == payload


def test_unknown_merge_outcome_consumes_write(reader):
    ctx, _, connection, response = reader
    ctx.gh_merge = True
    client = host.Client(ctx, write=True, exact=EXACT)
    response.read.side_effect = TimeoutError()
    with pytest.raises(host.Error, match="transport"):
        client.merge(*EXACT)
    with pytest.raises(host.InvalidIdentity):
        client.merge(*EXACT)
    assert connection.call_count == 2


def test_no_writes_or_unscoped_reads(reader):
    ctx, _, connection, _ = reader
    client = host.Client(ctx)
    for path in (
        "repos/other/project",
        "installation/repositories?per_page=2",
        client.prefix + "/%2e%2e/other",
    ):
        with pytest.raises(host.InvalidIdentity):
            client.request(path)
    with pytest.raises(host.Error):
        client.merge(1, "a" * 40)
    with pytest.raises(host.Error):
        client.request(client.prefix + "/issues", {})
    for query in ("mutation{write}", "query($owner:String!){viewer{login}}"):
        with pytest.raises(host.InvalidIdentity):
            client.request(
                "graphql",
                dict(query=query, variables=dict(owner="example", name="project")),
            )
    assert connection.call_count == 1
