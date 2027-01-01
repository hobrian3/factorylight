"""Opt-in Pi JSON reviewer for one operator-controlled loopback endpoint."""

import hashlib
import json
import shutil
import tomllib
from pathlib import Path

from ..github import read_private
from ..review_result import ReviewResult
from .loopback import PACKAGE, VERSION, LoopbackSession, valid_model
from .reviewer import GUIDANCE


def runtime(out):
    folder = out / "pi"
    package = folder / "node_modules" / PACKAGE
    cli = package / "dist/bundle/cli.js"
    try:
        settings = tomllib.loads(read_private(folder / "plain.toml") or "")
        if (
            set(settings) != {"port"}
            or type(settings["port"]) is not int
            or not 1 <= settings["port"] <= 65535
        ):
            raise ValueError
        node = Path(shutil.which("node") or "").resolve(strict=True)
        metadata = json.loads((package / "package.json").read_bytes())
        if (
            metadata["name"] != PACKAGE
            or metadata["version"] != VERSION
            or not cli.is_file()
            or cli.resolve() != cli
        ):
            raise ValueError
        digest = hashlib.sha256()
        for path in sorted(cli.parent.rglob("*")):
            if path.is_file():
                digest.update(
                    str(path.relative_to(package)).encode()
                    + b"\0"
                    + hashlib.sha256(path.read_bytes()).digest()
                )
        with node.open("rb") as stream:
            node_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(
            "Check private pi/plain.toml, Node and pinned Pi 1.10.0 installation"
        ) from None
    return (
        node,
        cli,
        settings["port"],
        dict(
            runtime_version=VERSION,
            node_sha256=node_sha,
            runtime_sha256=digest.hexdigest(),
            profile_sha256=hashlib.sha256(
                json.dumps(settings, sort_keys=True).encode()
            ).hexdigest(),
        ),
    )


class PiReviewer(LoopbackSession):
    role = "reviewer"

    def review(self, request, timeout):
        node, cli, port, current = runtime(self.out)
        if current != self.approved or not valid_model(self.model):
            raise ValueError("Pi approval changed")
        prompt = (
            GUIDANCE
            + json.dumps(ReviewResult.model_json_schema())
            + "\n"
            + request.model_dump_json()
        )
        return self._run(
            node, cli, port, "Return one JSON review only.", prompt, timeout
        )
