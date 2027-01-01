"""Offline App protocol tests. No GitHub, operator key or network required."""

import base64
import hashlib
import json
import os
import ssl
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from software_factory import host_github as host

SHA = "a" * 40
PREFIX = "repos/example/project/"
TOKEN = "ghs_synthetic-token"
PROBE = "ghs_metadata-only"
READ = dict.fromkeys(
    "actions administration checks contents metadata pull_requests statuses actions_variables".split(),
    "read",
)


@pytest.fixture(scope="module")
def rsa(tmp_path_factory):
    key = tmp_path_factory.mktemp("app") / "key"
    subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True)
    return key.read_bytes()


@pytest.fixture
def ctx(tmp_path, rsa):
    path = tmp_path / "key"
    path.write_bytes(rsa)
    path.chmod(0o600)
    return SimpleNamespace(
        repo="example/project",
        repository_id=9,
        app_id=42,
        app_slug="pilot",
        installation_id=123,
        key=str(path),
        key_sha256=hashlib.sha256(rsa).hexdigest(),
        ref="refs/heads/main",
    )


class Response:
    def __init__(self, content, status=200, **headers):
        self.status, self.content, self.headers = status, content, headers

    def getheader(self, key, default=None):
        return self.headers.get(key, default)

    def read(self, limit):
        if isinstance(self.content, Exception):
            raise self.content
        return json.dumps(self.content).encode()[:limit]


@pytest.fixture
def api(monkeypatch):
    repo = {"id": 9, "full_name": "example/project"}
    mock = SimpleNamespace(
        calls=[],
        responses=[],
        app=dict(id=42, slug="pilot"),
        installation=dict(
            id=123,
            app_id=42,
            app_slug="pilot",
            suspended_at=None,
            repository_selection="selected",
            permissions=READ
            | dict(contents="write", pull_requests="write", issues="read"),
        ),
        probe=dict(token=PROBE, repository_selection="selected"),
        installation_scope=dict(total_count=1, repositories=[repo]),
        issued=dict(token=TOKEN, repository_selection="selected", repositories=[repo]),
        scope=dict(total_count=1, repositories=[repo]),
    )

    mock.contexts = []

    class Connection:
        def __init__(self, domain, timeout, context):
            mock.contexts.append(context)
            assert (
                domain == "api.github.com"
                and 0 < timeout <= 30
                and context.check_hostname
            )

        def request(self, method, path, body, headers):
            payload = json.loads(body) if body else None
            mock.calls.append((method, path, payload, headers))
            if path == "/app":
                self.response = Response(mock.app)
            elif path == "/repos/example/project/installation":
                self.response = Response(mock.installation)
            elif path == "/app/installations/123/access_tokens":
                assert method == "POST"
                if "repository_ids" in payload:
                    assert payload["repository_ids"] == [9]
                    issued = mock.issued
                else:
                    assert payload == {"permissions": {"metadata": "read"}}
                    issued = mock.probe
                self.response = Response(
                    dict(permissions=payload["permissions"]) | issued, 201
                )
            elif path == "/installation/repositories?per_page=2":
                assert method == "GET"
                if headers["Authorization"] == "Bearer " + PROBE:
                    self.response = Response(mock.installation_scope)
                else:
                    assert headers["Authorization"] == "Bearer " + TOKEN
                    self.response = Response(mock.scope)
            else:
                assert headers["Authorization"] == "Bearer " + TOKEN
                self.response = mock.responses.pop(0)

        def getresponse(self):
            return self.response

        def close(self):
            pass

    monkeypatch.delenv("FACTORY_OFFLINE", raising=False)
    monkeypatch.delenv("UV_OFFLINE", raising=False)
    monkeypatch.setenv("GH_TOKEN", "unrelated")
    monkeypatch.setattr(host.http.client, "HTTPSConnection", Connection)
    return mock


@pytest.mark.parametrize("flag", ["FACTORY_OFFLINE", "UV_OFFLINE"])
def test_offline_blocks_new_and_existing_clients(api, ctx, monkeypatch, flag):
    client = host.Client(ctx)
    monkeypatch.setenv(flag, "1")
    with pytest.raises(host.Error, match="offline"):
        client.list_page(1)
    with pytest.raises(host.Error, match="offline"):
        host.Client(ctx)
    assert len(api.calls) == 6


def test_tls_trust_store_loaded_once_per_client(api, ctx):
    host.Client(ctx)
    first = set(api.contexts)
    assert len(api.contexts) > 1 and len(first) == 1
    api.contexts.clear()
    host.Client(ctx)
    assert len(set(api.contexts)) == 1 and first.isdisjoint(api.contexts)


@pytest.fixture
def corporate_ca(tmp_path, ctx):
    cert = tmp_path / "corporate.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-new",
            "-x509",
            "-key",
            ctx.key,
            "-out",
            str(cert),
            "-subj",
            "/CN=Corporate proxy",
            "-addext",
            "basicConstraints=CA:TRUE",
            "-addext",
            "subjectAltName=DNS:api.github.com",
        ],
        check=True,
    )
    directory = tmp_path / "certs"
    directory.mkdir()
    (directory / cert.name).symlink_to(cert)
    subprocess.run(["openssl", "rehash", directory], check=True)
    return cert, directory


def _handshake(tls, cert, key, hostname):
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = tls.wrap_bio(incoming, outgoing, server_hostname=hostname)
    peer = server.wrap_bio(outgoing, incoming, server_side=True)
    for _ in range(5):
        for endpoint in (client, peer):
            try:
                endpoint.do_handshake()
            except ssl.SSLWantReadError:
                continue
            if endpoint is client:
                return
    pytest.fail("TLS handshake did not complete")


@pytest.mark.parametrize("store", ["file", "directory"])
def test_system_ca_sources(api, ctx, monkeypatch, corporate_ca, tmp_path, store):
    cert, directory = corporate_ca
    missing = tmp_path / "missing"
    monkeypatch.setenv("SSL_CERT_FILE", str(missing))
    monkeypatch.setenv("SSL_CERT_DIR", str(missing))
    paths = ssl.get_default_verify_paths()._replace(
        openssl_cafile=str(cert if store == "file" else missing),
        openssl_capath=str(directory if store == "directory" else missing),
    )
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    tls = host.Client(ctx)._tls
    assert tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED
    _handshake(tls, cert, ctx.key, "api.github.com")
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(tls, cert, ctx.key, "wrong.example")


@pytest.mark.parametrize(
    "store", ["missing", "empty", "unhashed", "bad_hash", "bad_file"]
)
def test_no_system_ca_rejects_environment_trust(
    api, ctx, monkeypatch, corporate_ca, tmp_path, store
):
    cert, directory = corporate_ca
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setenv("SSL_CERT_DIR", str(directory))
    bundle, hashes = tmp_path / "bundle", tmp_path / "hashes"
    if store != "missing":
        hashes.mkdir()
    if store == "unhashed":
        (hashes / cert.name).symlink_to(cert)
    if store == "bad_hash":
        (hashes / "01234567.0").write_text("not a certificate")
    if store == "bad_file":
        bundle.write_text("not a certificate")
    paths = ssl.get_default_verify_paths()._replace(
        openssl_cafile=str(bundle), openssl_capath=str(hashes)
    )
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    with pytest.raises(host.Error, match="system CA"):
        host.Client(ctx)
    assert not api.calls


def test_certificate_failure_diagnostic(api, ctx):
    client = host.Client(ctx)
    api.responses.append(Response(ssl.SSLCertVerificationError("private details")))
    with pytest.raises(host.Error, match="TLS certificate verification") as exc:
        client.list_page(1)
    assert "private details" not in str(exc.value)


def test_verified_jwt_and_scope(api, ctx, tmp_path):
    client = host.Client(ctx)
    assert client.calls == 6
    assert api.calls[2][2] == {"permissions": {"metadata": "read"}}
    assert api.calls[4][2] == dict(repository_ids=[9], permissions=READ)
    jwt = api.calls[0][3]["Authorization"].removeprefix("Bearer ")
    header, claims, signature = jwt.split(".")
    assert json.loads(base64.urlsafe_b64decode(header + "=="))["alg"] == "RS256"
    data = json.loads(base64.urlsafe_b64decode(claims + "=="))
    assert data["iss"] == "42" and data["exp"] - data["iat"] == 600
    sig = tmp_path / "sig"
    sig.write_bytes(base64.urlsafe_b64decode(signature + "=="))
    subprocess.run(
        ["openssl", "dgst", "-sha256", "-prverify", ctx.key, "-signature", sig],
        input=f"{header}.{claims}".encode(),
        check=True,
    )
    assert [call[3]["Authorization"] for call in api.calls] == ["Bearer " + jwt] * 3 + [
        "Bearer " + PROBE,
        "Bearer " + jwt,
        "Bearer " + TOKEN,
    ]
    api.app["slug"] = "replacement"
    with pytest.raises(host.Error):
        host.Client(ctx)
    assert len(api.calls) == 7


@pytest.mark.parametrize("change", ["symlink", "mode", "pin", "invalid", "hardlink"])
def test_private_key(ctx, api, change):
    path = Path(ctx.key)
    if change == "symlink":
        other = path.rename(path.with_suffix(".old"))
        path.symlink_to(other)
    elif change == "mode":
        path.chmod(0o640)
    elif change == "pin":
        ctx.key_sha256 = "0" * 64
    elif change == "invalid":
        path.write_bytes(b"private-data")
        ctx.key_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        os.link(path, path.with_suffix(".link"))
    with pytest.raises(host.Error) as exc:
        host.Client(ctx)
    assert not api.calls and ctx.key not in str(exc.value)


@pytest.mark.parametrize(
    ("where", "changes"),
    [
        ("app", dict(id=43)),
        ("installation", dict(app_id=9)),
        ("installation", dict(id=9)),
        ("installation", dict(suspended_at="now")),
        ("installation", dict(repository_selection="all")),
        ("installation", dict(permissions=READ | {"secrets": "read"})),
        ("probe", dict(permissions=READ)),
        ("probe", dict(permissions={"metadata": "read", "contents": "write"})),
        ("probe", dict(repository_selection="all")),
        ("installation_scope", dict(total_count=True)),
        ("installation_scope", dict(total_count=2)),
        (
            "installation_scope",
            dict(repositories=[dict(id=99, full_name="example/project")]),
        ),
        ("issued", dict(permissions=READ | {"contents": "write"})),
        ("issued", dict(permissions={})),
        ("issued", dict(token="ghp_other")),
        ("issued", dict(repositories=[])),
        ("scope", dict(total_count=2)),
        ("scope", dict(repositories=[dict(id=9, full_name="other/name")])),
        ("scope", dict(repositories=[dict(id=99, full_name="example/project")])),
    ],
)
def test_reject_wrong_scope(ctx, api, where, changes):
    getattr(api, where).update(changes)
    with pytest.raises(host.Error):
        host.Client(ctx)


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"write": True},
        *[{"operation": op} for op in ("prepare", "push", "update", "create")],
    ],
)
def test_selected_installation_expanded_after_report(ctx, api, options):
    host.Client(ctx)
    api.calls.clear()
    api.installation_scope = dict(
        total_count=2,
        repositories=[
            *api.scope["repositories"],
            dict(id=10, full_name="example/other"),
        ],
    )
    with pytest.raises(host.Error):
        host.Client(ctx, **options)
    assert len(api.calls) == 4
    assert api.calls[2][2] == {"permissions": {"metadata": "read"}}
    assert api.calls[3][3]["Authorization"] == "Bearer " + PROBE


def test_conditional_list(ctx, api):
    client = host.Client(ctx)
    tag = 'W/"rev"'
    api.responses += [
        Response([{"number": 1}], ETag=tag),
        Response(None, 304),
        Response(None, 304),
        Response([{}] * 101),
    ]
    assert client.list_page(2) == ([{"number": 1}], tag)
    assert api.calls[-1][1].endswith(
        "pulls?state=open&sort=created&direction=asc&per_page=100&page=2"
    )
    assert client.list_page(2, tag) == (None, tag)
    assert api.calls[-1][3]["If-None-Match"] == tag
    for page, etag in (
        (1, None),
        (1, None),
        (True, None),
        (0, None),
        (1, '"x"\r\nevil: yes'),
    ):
        with pytest.raises(host.Error):
            client.list_page(page, etag)
    assert len(api.calls) == 10


def test_repeated_access_denial_does_not_signal_quota(ctx, api):
    client = host.Client(ctx)
    for headers in ({}, {"X-RateLimit-Remaining": "12"}, {}):
        api.responses.append(Response({"message": TOKEN}, 403, **headers))
        with pytest.raises(host.AccessDenied) as exc:
            client.get("")
        assert TOKEN not in str(exc.value)
        assert exc.value.retry_after is None


@pytest.mark.parametrize(
    "response,delay",
    [
        (Response({}, 429), 60),
        (Response({}, 403, **{"Retry-After": "17"}), 17),
        (Response({}, 403, **{"X-RateLimit-Remaining": "0"}), 60),
        (Response({"message": "You have exceeded a secondary rate limit."}, 403), 60),
        (Response({"message": "API rate limit exceeded"}, 403), 60),
        (Response({"message": "Triggered an abuse detection mechanism."}, 403), 60),
    ],
)
def test_quota_and_secondary_limit_backoff(ctx, api, response, delay):
    client = host.Client(ctx)
    api.responses.append(response)
    with pytest.raises(host.Error) as exc:
        client.get("")
    assert exc.value.retry_after == delay


def test_budget_and_no_retry_or_redirect(ctx, api, monkeypatch):
    client = host.Client(ctx)
    monkeypatch.setattr(host.time, "time", lambda: 1000)
    for response, delay in [
        (Response(TOKEN, 307, Location="https://elsewhere.invalid"), None),
        (Response(TOKEN, 429, **{"Retry-After": "14"}), 14),
        (
            Response(
                TOKEN,
                403,
                **{"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1020"},
            ),
            20,
        ),
        (Response(TimeoutError(TOKEN)), None),
    ]:
        api.responses.append(response)
        with pytest.raises(host.Error) as exc:
            client.get("")
        assert TOKEN not in str(exc.value) and exc.value.retry_after == delay
    client.calls = 400
    with pytest.raises(host.Error):
        client.get("")
    client.calls, client.deadline = 0, 0
    with pytest.raises(host.Error):
        client.get("")
    assert len(api.calls) == 10


def test_default_reads_and_conditional_merge(ctx, api):
    client = host.Client(ctx)
    api.responses.extend(
        [
            Response({"data": {"repository": {"databaseId": 9, "pullRequest": {}}}}),
            Response({}),
        ]
    )
    assert client.review(1) == {}
    with pytest.raises(host.Error):
        client.merge(1, SHA)
    writer = host.Client(ctx, write=True)
    assert api.calls[-2][2]["permissions"] == READ | {"contents": "write"}
    for method, path, payload in [
        ("GET", "user", None),
        ("GET", PREFIX + "%2e%2e/user", None),
        ("PUT", PREFIX + "pulls/1/merge", {}),
        (
            "POST",
            "graphql",
            {
                "query": "query(){ } mutation { }",
                "variables": {"owner": "example", "name": "project"},
            },
        ),
    ]:
        with pytest.raises(host.Error):
            writer.request(path, payload, method=method)
    assert writer.merge(1, SHA) == {}
    assert api.calls[-1][:3] == (
        "PUT",
        "/" + PREFIX + "pulls/1/merge",
        dict(sha=SHA, merge_method="merge"),
    )


@pytest.mark.parametrize(
    ("operation", "permissions", "method", "route", "payload"),
    [
        ("issue-read", {"issues": "read"}, "GET", "issues/1", None),
        ("prepare", {"contents": "write"}, "POST", "git/trees", {"tree": []}),
        ("prepare", {"contents": "write"}, "POST", "git/commits", {"tree": SHA}),
        (
            "push",
            {"contents": "write"},
            "POST",
            "git/refs",
            dict(ref="refs/heads/factory/change", sha=SHA),
        ),
        (
            "update",
            {"contents": "write"},
            "PATCH",
            "git/refs/heads/factory/change",
            dict(sha=SHA, force=False),
        ),
        (
            "create",
            {"pull_requests": "write"},
            "POST",
            "pulls",
            dict(head="factory/change", base="main"),
        ),
    ],
)
def test_managed_operations(ctx, api, operation, permissions, method, route, payload):
    client = host.Client(ctx, operation=operation)
    assert api.calls[-2][2]["permissions"] == READ | permissions
    api.responses.append(Response({}))
    client.request(PREFIX + route, payload, method=method)
    assert api.calls[-1][:3] == (method, "/" + PREFIX + route, payload)
    with pytest.raises(host.Error):
        client.merge(1, SHA)
    with pytest.raises(host.Error):
        client.request(
            PREFIX + "git/refs/heads/factory/change",
            dict(sha=SHA, force=True),
            method="PATCH",
        )
    with pytest.raises(host.Error):
        client.request(PREFIX + "git/refs", dict(ref="refs/heads/main", sha=SHA))
    with pytest.raises(host.Error):
        host.Client(ctx, write=True, operation=operation)
    assert client.calls == 7


def test_missing_installation_permission_is_identity_drift(ctx, api):
    del api.installation["permissions"]["actions_variables"]
    with pytest.raises(host.InvalidIdentity):
        host.Client(ctx)
    assert len(api.calls) == 2


def test_git_lease_and_secret_channel(ctx, api, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / ".git/objects").mkdir(parents=True)
    p = SimpleNamespace(host="github.com", target=ctx.repo, base="main")
    ref = "refs/heads/factory/change"
    lease = "--force-with-lease=" + ref + ":" + "b" * 40
    spec = SHA + ":" + ref
    original = subprocess.run
    events = []

    def run(args, **kwargs):
        if args[0] != "/usr/bin/git" or "init" in args:
            return original(args, **kwargs)
        auth = base64.b64encode(b"x-access-token:" + TOKEN.encode()).decode()
        assert TOKEN not in str((args, kwargs)) and auth not in str((args, kwargs))
        assert kwargs["stderr"] == kwargs["stdout"] == subprocess.DEVNULL
        assert "http.followRedirects=false" in args
        probe = original(
            [args[0], "config", "--get-urlmatch", "http.extraHeader", args[-2]],
            **(kwargs | {"stdout": subprocess.PIPE}),
        )
        assert probe.stdout.decode().strip() == "Authorization: Basic " + auth
        if "fetch" in args:
            (Path(kwargs["cwd"]) / "FETCH_HEAD").write_text(SHA)
        events.append(args[-4:])

    monkeypatch.setattr(host.subprocess, "run", run)
    for action, option, refspec in [
        ("push", "--force", spec),
        ("push", lease, SHA + ":refs/heads/main"),
        ("fetch", "--no-tags", "refs/heads/other"),
    ]:
        with pytest.raises(host.Error):
            host.remote_git(ctx, root, p, action, option, refspec)
    assert not api.calls
    with pytest.raises(host.Error):
        host.remote_git(ctx, root, p, "push", lease, spec)

    def revoke_after_mint():
        assert api.calls and not events
        raise ValueError("Revoked")

    with pytest.raises(ValueError, match="Revoked"):
        host.remote_git(
            ctx, root, p, "push", lease, spec, before_push=revoke_after_mint
        )
    assert not events
    host.remote_git(ctx, root, p, "push", lease, spec, before_push=lambda: None)
    assert api.calls[-2][2]["permissions"] == READ | {"contents": "write"}
    host.remote_git(ctx, root, p, "fetch", "--no-tags", ctx.ref)
    assert (root / ".git/FETCH_HEAD").read_text() == SHA
    url = "https://github.com/example/project.git"
    assert events == [["push", lease, url, spec], ["fetch", "--no-tags", url, ctx.ref]]

    def fetch(branch):
        host.remote_git(ctx, root, p, "fetch", "--no-tags", branch)

    with pytest.raises(host.Error):
        fetch(ref)
    with host.refresh_ref("different/repo", ref), pytest.raises(host.Error):
        fetch(ref)
    with host.refresh_ref(p.target, ref):
        with pytest.raises(host.Error):
            fetch(ref + "-other")
        with pytest.raises(host.Error):
            host.remote_git(ctx, root, p, "push", lease, spec)
        fetch(ref)
    with pytest.raises(host.Error):
        fetch(ref)
    assert len(events) == 3 and events[-1] == ["fetch", "--no-tags", url, ref]
    assert api.calls[-2][2]["permissions"] == READ
