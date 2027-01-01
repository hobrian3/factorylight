"""Headless, tool-free roles from an operator-pinned Piccolo generation."""

import hashlib
import json
import math
import os
import stat
import subprocess
import time
import tomllib
from pathlib import Path

from ..github import read_private
from ..harness.requirements import unique_object
from . import loopback
from .base import StructuredImplementation
from .reviewer import StructuredReview

VERSION = "0.28.0"


def _bundle_digest(bundle):
    """Match Piccolo install.py's generation digest, including modes and links."""
    result = hashlib.sha256()

    def add(path):
        info = path.lstat()
        if info.st_uid != os.getuid():
            raise ValueError
        if stat.S_ISLNK(info.st_mode):
            if not path.resolve(strict=True).is_relative_to(bundle):
                raise ValueError
            kind, payload = b"link", os.readlink(path).encode()
        elif stat.S_ISDIR(info.st_mode):
            kind, payload = b"dir", b""
        elif stat.S_ISREG(info.st_mode):
            kind, payload = b"file", path.read_bytes()
        else:
            raise ValueError
        result.update(kind + b"\0" + str(path.relative_to(bundle)).encode() + b"\0")
        result.update(str(stat.S_IMODE(info.st_mode)).encode() + b"\0")
        result.update(payload)
        result.update(b"\0")
        if kind == b"dir":
            for child in sorted(path.iterdir()):
                add(child)

    add(bundle)
    return result.hexdigest()


def _check_ancestors(path):
    for parent in path.parents:
        if parent.name == ".git" or (parent / ".git").exists():
            raise ValueError
        info = parent.stat()
        # Root-owned sticky directories such as /tmp protect private children.
        sticky = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if info.st_uid not in (0, os.getuid()) or (info.st_mode & 0o022 and not sticky):
            raise ValueError


def runtime(out: Path) -> dict:
    """Return serializable approval evidence without loading user settings."""
    try:
        profile = out / "piccolo/plain.toml"
        settings = tomllib.loads(read_private(profile) or "")
        if set(settings) != {
            "generation",
            "node",
            "port",
            "bundle_sha256",
            "node_sha256",
        }:
            raise ValueError
        generation = Path(settings["generation"])
        node = Path(settings["node"])
        port = settings["port"]
        bundle = generation / "bundle"
        package = bundle / "node_modules" / loopback.PACKAGE
        cli = package / "dist/bundle/cli.js"
        if (
            profile.parent.is_symlink()
            or type(port) is not int
            or not 1 <= port <= 65535
            or generation.resolve(strict=True) != generation
            or generation.stat().st_uid != os.getuid()
            or generation.stat().st_mode & 0o077
            or node.resolve(strict=True) != node
            or not node.is_file()
            or not os.access(node, os.X_OK)
            or node.stat().st_uid not in (0, os.getuid())
            or node.stat().st_mode & 0o7022
            or cli.resolve(strict=True) != cli
            or not cli.is_file()
        ):
            raise ValueError
        _check_ancestors(node)
        _check_ancestors(cli)
        manifest = json.loads(
            read_private(generation / "runtime.json") or "",
            object_pairs_hook=unique_object,
        )
        app = json.loads((bundle / "package.json").read_bytes())
        engine = json.loads((package / "package.json").read_bytes())
        if (
            manifest["source"]["version"] != VERSION
            or manifest["source"]["dirty"] is not False
            or app["name"] != "piccolo"
            or app["version"] != VERSION
            or engine["name"] != loopback.PACKAGE
            or engine["version"] != loopback.VERSION
            or engine["piConfig"] != {"name": "piccolo", "configDir": ".piccolo"}
            or manifest["hashes"]["bundle"] != settings["bundle_sha256"]
            or _bundle_digest(bundle) != settings["bundle_sha256"]
        ):
            raise ValueError
        with node.open("rb") as stream:
            if (
                hashlib.file_digest(stream, "sha256").hexdigest()
                != settings["node_sha256"]
            ):
                raise ValueError
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        raise ValueError(
            f"Check private piccolo/plain.toml, Node and pinned Piccolo {VERSION} generation"
        ) from None
    return dict(
        generation=str(generation),
        node=str(node),
        cli=str(cli),
        port=port,
        runtime_version=VERSION,
        runtime_sha256=settings["bundle_sha256"],
        node_sha256=settings["node_sha256"],
        profile_sha256=hashlib.sha256(
            json.dumps(settings, sort_keys=True).encode()
        ).hexdigest(),
    )


def valid_model(model):
    return isinstance(model, str) and loopback.valid_model(model)


class PiccoloSession(loopback.LoopbackSession):
    role = "planner"

    def invoke(self, prompt, contract, timeout):
        self.observed_model = self.usage = None
        if not math.isfinite(timeout) or timeout <= 0 or not valid_model(self.model):
            raise ValueError("Invalid Piccolo timeout or model")
        deadline = time.monotonic() + timeout
        current = runtime(self.out)
        if current != self.approved:
            raise ValueError("Piccolo approval changed")
        schema = json.dumps(contract.model_json_schema())
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("piccolo", timeout)
        text = self._run(
            Path(current["node"]),
            Path(current["cli"]),
            current["port"],
            "Return one JSON object only. No tools.",
            f"Output schema: {schema}\n{prompt}",
            remaining,
        )
        try:
            contract.model_validate_json(text)
        except (ValueError, RecursionError):
            raise ValueError("Invalid Piccolo response") from None
        return text


class Piccolo(PiccoloSession, StructuredImplementation):
    role = "implementer"

    @property
    def version(self):
        return VERSION


class PiccoloReviewer(PiccoloSession, StructuredReview):
    role = "reviewer"
