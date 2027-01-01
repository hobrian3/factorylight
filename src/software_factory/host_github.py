"""Per-sweep GitHub.com App or scoped gh credentials. No redirects or retries."""

import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import unquote

from . import downstream, updates

_READ = dict.fromkeys(
    (
        "actions",
        "administration",
        "checks",
        "contents",
        "metadata",
        "pull_requests",
        "statuses",
        "actions_variables",
    ),
    "read",
)
_OPERATIONS = {
    None: {},
    "issue-read": {"issues": "read"},
    "prepare": {"contents": "write"},
    "push": {"contents": "write"},
    "update": {"contents": "write"},
    "create": {"pull_requests": "write"},
}
_LIMIT = 16 * 1024 * 1024
_BRANCH = r"factory/[A-Za-z0-9_-][A-Za-z0-9_.-]*"
_REFRESH = ContextVar("validated_refresh_ref", default=None)


class Error(ValueError):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class AccessDenied(Error):
    """Authentication or permission failure without a quota signal."""


class InvalidIdentity(Error):
    """Invalid identity or scope evidence, unlike a transient HTTP error."""


def _has_hashed_ca(directory):
    # OpenSSL loads capath entries lazily. Probe separately so only OpenSSL's
    # hash lookup can select a directory certificate during the handshake.
    for entry in Path(directory).iterdir():
        if re.fullmatch(r"[0-9a-f]{8}\.0", entry.name) and entry.is_file():
            probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            try:
                probe.load_verify_locations(cafile=entry)
            except OSError:
                continue
            if probe.cert_store_stats()["x509_ca"]:
                return True
    return False


def _require(ok):
    if not ok:
        raise InvalidIdentity("GitHub App identity, scope or response invalid")


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def _jwt(c):
    path = c.key
    _require(os.path.isabs(path) and os.path.realpath(path) == path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as key:
        info = os.fstat(fd)
        _require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) in (0o400, 0o600)
            and 0 < info.st_size <= 65536
        )
        data = key.read(65537)
    _require(
        len(data) == info.st_size and hashlib.sha256(data).hexdigest() == c.key_sha256
    )
    now = int(time.time())
    claims = json.dumps(dict(iat=now - 60, exp=now + 540, iss=str(c.app_id)))
    message = _encode(b'{"alg":"RS256","typ":"JWT"}') + b"." + _encode(claims.encode())
    # Sign the verified bytes, never reopen the path or put the key in argv.
    with os.fdopen(os.memfd_create("app-key"), "w+b") as snapshot:
        snapshot.write(data)
        snapshot.seek(0)
        signature = subprocess.run(
            [
                "/usr/bin/openssl",
                "dgst",
                "-sha256",
                "-sign",
                f"/proc/self/fd/{snapshot.fileno()}",
                "-passin",
                "pass:",
            ],
            input=message,
            pass_fds=(snapshot.fileno(),),
            env={"OPENSSL_CONF": "/dev/null"},
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        ).stdout
    return (message + b"." + _encode(signature)).decode("ascii")


def _rate_limit(response):
    delay = response.getheader("Retry-After", "")
    reset = response.getheader("X-RateLimit-Reset", "")
    if re.fullmatch(r"[0-9]{1,10}", delay):
        return max(1, int(delay))
    if response.getheader("X-RateLimit-Remaining") == "0":
        if re.fullmatch(r"[0-9]{1,12}", reset):
            return max(1, int(reset) - int(time.time()))
        return 60
    if response.status == 429:
        return 60
    # A secondary limit can lack retry headers. Ordinary 403s must still alert.
    try:
        body = json.loads(response.read(8192))
    except (ValueError, RecursionError):
        return None
    message = body.get("message") if isinstance(body, dict) else None
    if isinstance(message, str) and any(
        marker in message.lower()
        for marker in ("secondary rate limit", "rate limit exceeded", "abuse detection")
    ):
        return 60
    return None


def _etag(value):
    _require(isinstance(value, str) and re.fullmatch(r'(?:W/)?"[!#-~]{1,256}"', value))
    return value


def _repo(rows, c):
    _require(isinstance(rows, list) and len(rows) == 1)
    repo = rows[0]
    _require(
        type(repo["id"]) is int
        and repo["id"] == c.repository_id
        and repo["full_name"].lower() == c.repo.lower()
    )


def _gh_token():
    if updates.offline():
        raise Error("GitHub access disabled in offline mode")
    # Use the active login, never a token or alternate gh config from the environment.
    keys = ("HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
    try:
        raw = subprocess.run(
            ["/usr/bin/gh", "auth", "token", "--hostname", "github.com"],
            env={key: os.environ[key] for key in keys if key in os.environ},
            cwd="/",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        ).stdout.removesuffix(b"\n")
        if re.fullmatch(rb"[A-Za-z0-9_.-]{1,1024}", raw):
            return raw.decode("ascii")
    except (OSError, subprocess.SubprocessError):
        pass
    raise InvalidIdentity("GitHub CLI authentication failed")


# A user token can see other repositories. Accept only the two GraphQL queries.
_REVIEW = """query($owner:String!,$name:String!,$n:Int!){
          repository(owner:$owner,name:$name){databaseId pullRequest(number:$n){
          headRefOid baseRefOid reviewDecision reviewThreads(first:100){pageInfo{hasNextPage} nodes{isResolved}}}}}"""


def _valid_sha(sha):
    return (
        isinstance(sha, str) and sha != "0" * 40 and re.fullmatch("[0-9a-f]{40}", sha)
    )


class Client(downstream.GitHub):
    def __init__(self, context, *, write=False, operation=None, exact=None):
        try:
            _require(
                type(write) is bool
                and operation in _OPERATIONS
                and not (write and operation)
            )
            _require(
                re.fullmatch(r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9_.-]+", context.repo)
            )
            _require(type(context.repository_id) is int and context.repository_id > 0)
            super().__init__(context)
            self._operation = operation
            self._merge = write
            self._gh = bool(getattr(context, "gh_login", ""))
            _require(exact is None or (self._gh and write))
            if self._gh:
                _require(operation is None)
                if write:
                    _require(
                        getattr(context, "gh_merge", False) is True
                        and type(exact) is tuple
                        and len(exact) == 2
                        and type(exact[0]) is int
                        and exact[0] > 0
                        and _valid_sha(exact[1])
                    )
                    self._exact = exact
                    self._merge_once = Lock()
                self._token = self._authenticate_gh()
                return
            _require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", context.app_slug))
            for value in (context.app_id, context.installation_id):
                _require(type(value) is int and value > 0)
            permissions = _READ | (
                {"contents": "write"} if write else _OPERATIONS[operation]
            )
            self._token = self._authenticate(permissions)
        except Error:
            raise
        except (
            OSError,
            ValueError,
            AttributeError,
            TypeError,
            KeyError,
            subprocess.SubprocessError,
        ):
            raise InvalidIdentity("GitHub App authentication failed") from None

    def _authenticate_gh(self):
        c = self.context
        _require(
            c.app_slug == c.key == c.key_sha256 == ""
            and type(c.app_id) is type(c.installation_id) is int
            and c.app_id == c.installation_id == 0
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", c.gh_login)
            and type(c.gh_user_id) is int
            and c.gh_user_id > 0
        )
        token = _gh_token()
        user, _ = self._send(token, "GET", "user")
        if not (
            isinstance(user, dict)
            and user.get("login") == c.gh_login
            and type(user.get("id")) is int
            and user["id"] == c.gh_user_id
        ):
            raise InvalidIdentity("GitHub CLI login does not match registration")
        return token

    def _authenticate(self, permissions):
        c = self.context
        jwt = _jwt(c)
        app, _ = self._send(jwt, "GET", "app")
        _require(
            type(app["id"]) is int
            and app["id"] == c.app_id
            and app["slug"] == c.app_slug
        )
        installation, _ = self._send(jwt, "GET", self.prefix + "/installation")
        _require(
            type(installation["id"]) is int
            and installation["id"] == c.installation_id
            and type(installation["app_id"]) is int
            and installation["app_id"] == c.app_id
            and installation["app_slug"] == c.app_slug
            and installation["suspended_at"] is None
            and installation["repository_selection"] == "selected"
        )
        grants = installation["permissions"]
        ceiling = _READ | {
            "issues": "read",
            "contents": "write",
            "pull_requests": "write",
        }
        _require(
            all(
                name in ceiling and level in ("read", ceiling[name])
                for name, level in grants.items()
            )
        )
        _require(
            all(grants[name] in (level, "write") for name, level in permissions.items())
        )
        # A repository-filtered token cannot reveal other selected repositories.
        self._verified_token(jwt, permissions={"metadata": "read"})
        return self._verified_token(
            jwt, permissions=permissions, repository_ids=[c.repository_id]
        )

    def _verified_token(self, jwt, **payload):
        c = self.context
        issued, _ = self._send(
            jwt, "POST", f"app/installations/{c.installation_id}/access_tokens", payload
        )
        _require(
            issued["permissions"] == payload["permissions"]
            and issued["repository_selection"] == "selected"
        )
        if "repositories" in issued:
            _repo(issued["repositories"], c)
        token = issued["token"]
        _require(re.fullmatch(r"ghs_[A-Za-z0-9_.-]+", token))
        scope, _ = self._send(token, "GET", "installation/repositories?per_page=2")
        _require(type(scope["total_count"]) is int and scope["total_count"] == 1)
        _repo(scope["repositories"], c)
        return token

    @cached_property
    def _tls(self):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        # Use compiled system paths, never SSL_CERT_FILE or SSL_CERT_DIR.
        paths = ssl.get_default_verify_paths()
        cafile, capath = paths.openssl_cafile, paths.openssl_capath
        try:
            if cafile and os.path.isabs(cafile) and os.path.isfile(cafile):
                tls.load_verify_locations(cafile=cafile)
            has_dir = capath and os.path.isabs(capath) and os.path.isdir(capath)
            if has_dir:
                tls.load_verify_locations(capath=capath)
            if tls.cert_store_stats()["x509_ca"] or (
                has_dir and _has_hashed_ca(capath)
            ):
                return tls
        except OSError:
            pass
        raise Error("GitHub TLS: check the system CA bundle or hashed CA directory")

    def _send(self, token, method, path, payload=None, etag=None):
        if updates.offline():
            raise Error("GitHub access disabled in offline mode")
        remaining = self.deadline - time.monotonic()
        if self.calls >= 400 or remaining <= 0:
            raise Error("GitHub request budget exhausted")
        self.calls += 1
        headers = {
            "Authorization": "Bearer " + token,
            "User-Agent": "FactoryLight",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if etag is not None:
            headers["If-None-Match"] = _etag(etag)
        try:
            body = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                body = json.dumps(payload, allow_nan=False).encode()
            conn = http.client.HTTPSConnection(
                "api.github.com", timeout=min(30, remaining), context=self._tls
            )
            try:
                conn.request(method, "/" + path, body, headers)
                response = conn.getresponse()
                if response.status in (401, 403, 429):
                    delay = None if response.status == 401 else _rate_limit(response)
                    if delay is None:
                        raise AccessDenied("GitHub access denied")
                    raise Error("GitHub rate limited", delay)
                if response.status == 304 and etag is not None:
                    return None, _etag(response.getheader("ETag", etag))
                if response.status not in (200, 201):
                    raise Error("GitHub request failed")
                raw = response.read(_LIMIT + 1)
                _require(len(raw) <= _LIMIT and time.monotonic() < self.deadline)
                result = json.loads(raw)
                _require(isinstance(result, (list, dict)))
                return result, response.getheader("ETag")
            finally:
                conn.close()
        except Error:
            raise
        except ssl.SSLCertVerificationError:
            raise Error(
                "GitHub TLS certificate verification failed: check the system CA "
                "trust, certificate chain and clock"
            ) from None
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            RecursionError,
            OverflowError,
        ):
            raise Error("GitHub transport or response failure") from None

    def list_page(self, page, etag=None):
        _require(type(page) is int and page > 0)
        path = f"{self.prefix}/pulls?state=open&sort=created&direction=asc&per_page=100&page={page}"
        rows, tag = self._send(self._token, "GET", path, etag=etag)
        if rows is not None:
            _require(
                isinstance(rows, list)
                and len(rows) <= 100
                and all(isinstance(row, dict) for row in rows)
            )
        return rows, _etag(tag) if tag is not None else None

    def request(self, path, payload=None, *, method="POST"):
        if payload is None:
            _require(method in ("GET", "POST") and isinstance(path, str))
            _require(
                path == self.prefix
                or path.startswith(self.prefix + "/")
                or (not self._gh and path == "installation/repositories?per_page=2")
            )
            route = unquote(path.partition("?")[0])
            _require(
                "\\" not in route
                and "%" not in route
                and not {".", ".."}.intersection(route.split("/"))
            )
            method = "GET"
        elif path == "graphql":
            _require(method == "POST" and isinstance(payload, dict))
            query, variables = payload.get("query"), payload.get("variables")
            _require(
                isinstance(query, str)
                and query.startswith("query(")
                and "mutation" not in query.lower()
            )
            _require(
                isinstance(variables, dict)
                and [variables.get("owner"), variables.get("name")]
                == self.context.repo.split("/")
            )
            if self._gh:
                n = variables.get("n")
                _require(
                    payload
                    == downstream.branch_rule_request(
                        self.context.repo, self.context.ref.removeprefix("refs/heads/")
                    )
                    or (
                        query == _REVIEW
                        and set(payload) == {"query", "variables"}
                        and set(variables) == {"owner", "name", "n"}
                        and type(n) is int
                        and n > 0
                    )
                )
        else:
            _require(
                isinstance(path, str)
                and path.startswith(self.prefix + "/")
                and isinstance(payload, dict)
            )
            self._authorize(method, path[len(self.prefix) + 1 :], payload)
        return self._send(self._token, method, path, payload)[0]

    def _authorize(self, method, route, payload):
        sha = payload.get("sha")
        valid_sha = _valid_sha(sha)
        if self._merge:
            _require(
                method == "PUT"
                and re.fullmatch(r"pulls/[1-9][0-9]*/merge", route)
                and valid_sha
                and payload == {"sha": sha, "merge_method": "merge"}
            )
            _require(self.calls <= 396 and self.deadline - time.monotonic() > 120)
            if self._gh:
                number, head = self._exact
                _require(route == f"pulls/{number}/merge" and sha == head)
                # Consume before transmission, even if the outcome is unknown.
                _require(self._merge_once.acquire(blocking=False))
            return
        if self._operation == "prepare":
            _require(method == "POST" and route in ("git/trees", "git/commits"))
        elif self._operation == "push":
            ref = payload.get("ref")
            _require(
                method == "POST"
                and route == "git/refs"
                and valid_sha
                and set(payload) == {"ref", "sha"}
                and isinstance(ref, str)
                and ref != self.context.ref
                and re.fullmatch("refs/heads/" + _BRANCH, ref)
            )
        elif self._operation == "update":
            _require(
                method == "PATCH"
                and route != "git/" + self.context.ref
                and re.fullmatch("git/refs/heads/" + _BRANCH, route)
                and valid_sha
                and payload.get("force", False) is False
                and set(payload) <= {"sha", "force"}
            )
        elif self._operation == "create":
            head = payload.get("head")
            _require(
                method == "POST"
                and route == "pulls"
                and isinstance(head, str)
                and re.fullmatch(_BRANCH, head)
                and payload.get("base") == self.context.ref.removeprefix("refs/heads/")
            )
        else:
            raise Error("GitHub client is read-only")


@contextmanager
def refresh_ref(target, ref):
    """Bind only the validated publication branch during issue_refresh.evaluate."""
    _require(re.fullmatch("refs/heads/" + _BRANCH, ref))
    token = _REFRESH.set((target, ref))
    try:
        yield
    finally:
        _REFRESH.reset(token)


def remote_git(context, root, p, action, option, refspec, *, before_push=None):
    """Use only the linked object database, never its config, hooks or helpers."""
    _require(
        not getattr(context, "gh_login", "")
        and p.host == "github.com"
        and p.target == context.repo
        and context.ref == "refs/heads/" + p.base
    )
    if action == "fetch":
        _require(
            option == "--no-tags"
            and (refspec == context.ref or _REFRESH.get() == (p.target, refspec))
            and re.fullmatch(r"refs/heads/[A-Za-z0-9_./-]+", refspec)
        )
    else:
        head, _, ref = refspec.partition(":")
        lease, _, previous = option.partition(":")
        _require(
            action == "push"
            and callable(before_push)
            and _REFRESH.get() is None
            and ref != context.ref
            and re.fullmatch("refs/heads/" + _BRANCH, ref)
            and lease == "--force-with-lease=" + ref
        )
        _require(
            all(
                re.fullmatch("[0-9a-f]{40}", sha) and sha != "0" * 40
                for sha in (head, previous)
            )
        )
    gitdir = Path(root).absolute() / ".git"
    objects = gitdir / "objects"
    _require(objects.is_dir() and objects.resolve() == objects)
    client = Client(context, operation="update" if action == "push" else None)
    auth = base64.b64encode(b"x-access-token:" + client._token.encode("ascii"))
    env = {
        "PATH": "/usr/bin:/bin",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "https",
    }
    # A private bare repository prevents local URL rewrites or extra pushes.
    with (
        TemporaryDirectory(dir=gitdir) as temp,
        os.fdopen(os.memfd_create("git-auth"), "wb") as config,
    ):

        def run(*args):
            subprocess.run(
                ["/usr/bin/git", *args],
                cwd=temp,
                env=env.copy(),
                pass_fds=(config.fileno(),),
                check=True,
                timeout=120,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        if updates.offline():
            raise Error("GitHub access disabled in offline mode")
        run("init", "--bare", "--template=")
        config.write(
            b'[http "https://github.com/"]\n\textraHeader = Authorization: Basic '
            + auth
            + b"\n"
        )
        config.flush()
        env["GIT_CONFIG_GLOBAL"] = f"/proc/self/fd/{config.fileno()}"
        env["GIT_OBJECT_DIRECTORY"] = str(objects)
        if action == "push":
            before_push()
        run(
            "-c",
            "http.followRedirects=false",
            "-c",
            "core.hooksPath=/dev/null",
            action,
            option,
            f"https://github.com/{p.target}.git",
            refspec,
        )
        if action == "fetch":
            os.replace(Path(temp) / "FETCH_HEAD", gitdir / "FETCH_HEAD")
