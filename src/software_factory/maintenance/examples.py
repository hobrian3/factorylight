"""Compare approved Markdown to fixed commands. Never run the inspected tree."""

import json
import math
import os
import re
import selectors
import subprocess
import time
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from ..models import Model
from ..workspace import git
from .architecture import _markdown

IMAGE = "software-factory-examples:local"
COMMANDS = {"empty-metrics": ["metrics"], "empty-status": ["status", "--json"]}


class Example(Model):
    identity: Literal["empty-metrics", "empty-status"]
    file: str = Field(max_length=300, pattern=r"^[a-zA-Z0-9_./-]+\.md$")
    heading: str = Field(max_length=240, pattern=r"^#{1,6} [^\r\n]+$")
    expected: dict[str, JsonValue] | list[JsonValue] | None = None

    @model_validator(mode="after")
    def approved(self):
        if set(self.file.split("/")) & {"", ".", "..", ".git"}:
            raise ValueError("Expected a repository-relative Markdown path")
        if self.expected is not None:
            if self.identity == "empty-metrics":
                if not isinstance(self.expected, dict) or not self.expected:
                    raise ValueError("Expected a nonempty metrics object")
            elif not isinstance(self.expected, list):
                raise ValueError("Expected a status array")
        return self


def _matches(document, example):
    # Require a unique heading and one complete, literal shell fence.
    lines = document.split("\n")
    if lines.count(example.heading) != 1:
        return False
    index = lines.index(example.heading)
    if not any(
        n == index + 1 and text == example.heading for n, text in _markdown(document)
    ):
        return False
    section = []
    for line in lines[index + 1 :]:
        if "<!--" in line:
            return False
        if re.match(r"^ {0,3}#{1,6}(?:\s|$)", line):
            break
        section.append(line)
    fences = [i for i, line in enumerate(section) if re.match(r"^\s*(```|~~~)", line)]
    if len(fences) != 2:
        return False
    start, end = fences
    return section[start : end + 1] == [
        "```sh",
        "factory " + " ".join(COMMANDS[example.identity]),
        "```",
    ]


def _docker(*args, **options):
    return subprocess.Popen(
        ["docker", "--host=unix:///var/run/docker.sock", *args],
        env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **options,
    )


def _capture(*args):
    deadline = time.monotonic() + 15
    output = bytearray()
    with _docker(*args, stdout=subprocess.PIPE) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while selector.select(deadline - time.monotonic()):
                    chunk = os.read(process.stdout.fileno(), 8192)
                    if not chunk:
                        return process.wait(timeout=deadline - time.monotonic()), output
                    output.extend(chunk)
                    if len(output) > 65536:
                        raise ValueError("output_limit")
                    if time.monotonic() >= deadline:
                        break
                raise subprocess.TimeoutExpired(args, 15)
        finally:
            if process.poll() is None:
                process.kill()


def _image():
    code, raw = _capture(
        "image",
        "inspect",
        "--format",
        '{{.Id}} {{json (index .Config "Volumes")}}',
        IMAGE,
    )
    # Image-declared volumes would create writable storage outside tmpfs.
    if code or not re.fullmatch(rb"sha256:[a-f0-9]{64} (null|\{\})\n", raw):
        raise OSError("Trusted local image unavailable")
    return raw.split()[0].decode()


def _execute(identity, image_id):
    code, raw = _capture(
        "create",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--cpus=1",
        "--memory=512m",
        "--memory-swap=512m",
        "--pids-limit=64",
        "--log-driver=none",
        "--no-healthcheck",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m",
        "--workdir=/tmp",
        "--env=FACTORY_HOME=/tmp/state",
        "--env=FACTORY_UPDATE_CHECK=0",
        "--env=FACTORY_OFFLINE=1",
        "--entrypoint=/usr/local/bin/factory",
        image_id,
        *COMMANDS[identity],
    )
    if code or not re.fullmatch(rb"[0-9a-f]{64}\n", raw):
        raise OSError("Docker create unavailable")
    container = raw.decode().strip()
    try:
        return _capture("start", "--attach", container)
    finally:
        code, _ = _capture("rm", "--force", container)
        if code:
            raise OSError("Docker cleanup failed")


def _contains(value, expected):
    if type(value) is not type(expected):
        return False
    if isinstance(expected, dict) and expected:
        return all(k in value and _contains(value[k], v) for k, v in expected.items())
    return value == expected


def _snippet(repo, revision, example):
    try:
        entry = git(
            repo,
            "--no-replace-objects",
            "ls-tree",
            "-zl",
            "--end-of-options",
            revision,
            "--",
            example.file,
        )
        if not entry:
            return "failed", "missing_file"
        mode, kind, oid, size = entry.partition(b"\t")[0].split()
        if kind != b"blob" or mode == b"120000" or int(size) > 256000:
            return "unverified", "unsupported_file"
        text = git(
            repo, "--no-replace-objects", "cat-file", "blob", oid.decode()
        ).decode()
    except (ValueError, OSError, subprocess.SubprocessError):
        return "unverified", "unavailable_blob"
    if not _matches(text, example):
        return "failed", "snippet_mismatch"
    return None


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("invalid_json")
    return value


def _verify(example, code, output):
    from ..harness.requirements import unique_object

    if code in (125, 126, 127) or code < 0:
        return "unverified", "runtime_unavailable"
    if code:
        return "failed", "unexpected_exit"
    try:
        value = json.loads(
            output,
            object_pairs_hook=unique_object,
            parse_constant=_finite_float,
            parse_float=_finite_float,
        )
    except (ValueError, RecursionError):
        return "failed", "invalid_json"
    if example.identity == "empty-status":
        valid = value == []
    else:
        group = {"total_runs": 0, "success_rate": None, "status_counts": {}}
        valid = _contains(
            value,
            {
                "live": group,
                "scripted": group,
                "unknown": group,
                "replay": {"total_executions": 0, "agent_calls": 0},
            },
        )
    if not valid or (
        example.expected is not None and not _contains(value, example.expected)
    ):
        return "failed", "unexpected_json"
    return "passed", "matched"


def run(repo, revision, config):
    results = []
    image_id = None
    for example in config.examples:
        result = example.model_dump(exclude={"expected"})
        verdict = _snippet(repo, revision, example)
        if verdict is None:
            try:
                image_id = image_id or _image()
                result["image_id"] = image_id
                verdict = _verify(example, *_execute(example.identity, image_id))
            except subprocess.TimeoutExpired:
                verdict = "unverified", "timeout"
            except OSError:
                verdict = "unverified", "docker_or_image_unavailable"
            except ValueError:
                verdict = "failed", "output_limit"
        result["status"], result["reason"] = verdict
        results.append(result)
    return results
