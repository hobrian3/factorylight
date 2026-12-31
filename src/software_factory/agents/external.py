"""Pinned, operator-trusted JSON adapters. A private cwd is not a sandbox."""

import hashlib
import json
import math
import os
import re
import signal
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import manager_control
from ..harness.requirements import unique_object
from .base import StructuredImplementation
from .pi import execute
from .reviewer import StructuredReview

_ROLES = ("planner", "implementer", "reviewer")


def _check_path(path, repo, *, private=False):
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or (repo is not None and path.is_relative_to(Path(repo).resolve(strict=True)))
    ):
        raise ValueError("Unsafe external adapter path")
    if repo is not None and (Path(repo) / ".git").exists():
        from ..issue_delivery import external

        external(repo, path)
    uid = os.getuid()
    for parent in path.parents:
        if parent.name == ".git" or (parent / ".git").exists():
            raise ValueError("Keep adapters outside Git checkouts")
        info = parent.stat()
        # Allow a root-owned sticky ancestor such as /tmp, not a shared install.
        sticky = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if info.st_uid not in (0, uid) or (info.st_mode & 0o022 and not sticky):
            raise ValueError("Unsafe external adapter directory")
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid not in (0, uid)
        or info.st_mode & 0o7022
    ):
        raise ValueError("Unsafe external adapter file")
    if private:
        directory = path.parent.stat()
        if (
            directory.st_uid != uid
            or directory.st_mode & 0o077
            or info.st_uid != uid
            or info.st_mode & 0o077
            or info.st_size > 16384
        ):
            raise ValueError("Use a private adapter directory and manifest")
    elif not os.access(path, os.X_OK):
        raise ValueError("External adapter is not executable")


def _reject_constant(value):
    raise ValueError("Non-finite JSON constant")


def _object(raw):
    result = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=unique_object,
        parse_constant=_reject_constant,
    )
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    return result


def _load(model, role, repo=None, destination=None):
    match = isinstance(model, str) and re.fullmatch(
        r"([A-Za-z0-9][A-Za-z0-9_-]{0,63})@([a-f0-9]{64})", model
    )
    if not match or role not in _ROLES:
        raise ValueError("Expected an external adapter ID@manifest-sha256 and role")
    name, pin = match.groups()
    home = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    manifest = home / "software-factory" / "adapters" / f"{name}.json"
    try:
        _check_path(manifest, repo, private=True)
        raw = manifest.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError
        config = _object(raw)
        roles = config.get("roles")
        if (
            set(config) != {"executable", "sha256", "roles"}
            or not isinstance(roles, list)
            or role not in roles
            or not all(item in _ROLES for item in roles)
            or len(set(roles)) != len(roles)
            or not isinstance(config["executable"], str)
            or not isinstance(config["sha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", config["sha256"])
        ):
            raise ValueError
        executable = Path(config["executable"])
        _check_path(executable, repo)
        with executable.open("rb") as source:
            if destination is None:
                digest = hashlib.file_digest(source, "sha256")
            else:
                # Dispatch only the checked bytes, even if the install changes.
                digest = hashlib.sha256()
                with destination.open("xb") as target:
                    while chunk := source.read(65536):
                        digest.update(chunk)
                        target.write(chunk)
                destination.chmod(0o700)
        if digest.hexdigest() != config["sha256"]:
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise ValueError("Invalid or unapproved external adapter") from None
    return pin


def validate(model, role, repo=None):
    """Check the role and both pins. Supply the target repo at admission."""
    return _load(model, role, repo)


def _terminate(signum, frame):
    # Unwind execute() so its finally block kills the adapter's process group.
    raise SystemExit(128 + signum)


class ExternalSession:
    role = "planner"
    usage = None

    def __init__(self, model):
        self.model = model

    @property
    def version(self):
        return validate(self.model, self.role)

    def invoke(self, prompt, contract, timeout):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Invalid external adapter timeout")
        request = json.dumps(
            dict(role=self.role, prompt=prompt, schema=contract.model_json_schema()),
            allow_nan=False,
        ).encode()
        with TemporaryDirectory(dir="/tmp") as tmp:
            adapter = Path(tmp) / "adapter"
            _load(self.model, self.role, destination=adapter)
            env = dict(HOME=tmp, TMPDIR=tmp, PATH="/usr/bin:/bin")
            manager_control.reserve(self.role)
            previous = None
            if manager_control.managed():
                previous = signal.signal(signal.SIGTERM, _terminate)
            try:
                raw = execute([adapter], env, tmp, request, timeout)
            except subprocess.TimeoutExpired:
                raise subprocess.TimeoutExpired("external adapter", timeout) from None
            except (RuntimeError, ValueError):
                raise RuntimeError("External adapter failed") from None
            finally:
                if previous is not None:
                    signal.signal(signal.SIGTERM, previous)
        try:
            _object(raw)
            contract.model_validate_json(raw)
        except (ValueError, RecursionError):
            raise ValueError("Invalid external adapter response") from None
        return raw


class ExternalAgent(ExternalSession, StructuredImplementation):
    role = "implementer"


class ExternalReviewer(ExternalSession, StructuredReview):
    role = "reviewer"
