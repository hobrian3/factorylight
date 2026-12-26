"""Digest-only provenance for external assessments, not an acceptance decision."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from . import observations, replay
from .artifacts import Run, outcome_fields
from .harness.config import Harness, parse


def private(info):
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("unsafe_permissions")


def read(path, *, protected=False, limit=256 * 1024):
    """Walk from root without following links. Check and read the same descriptor."""
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError("unsafe_path")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        if protected:
            private(os.fstat(fd))
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=fd), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("unsafe_file")
            if protected:
                private(info)
            data = file.read(limit + 1)
            if len(data) > limit:
                raise ValueError("input_too_large")
            return data
    finally:
        os.close(fd)


def _manifest(run):
    # Replay reads paths directly. Give it a private snapshot of safely opened bytes.
    # This also prevents a later symlink replacement from redirecting replay reads.
    raw = read(run.path / "manifest.json", limit=16 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != run.report["manifest_sha256"]:
        raise ValueError("source_invalid_evidence")
    manifest = json.loads(raw)
    names = manifest["artifacts"]
    for name in names:
        if name == "manifest.json" or any(
            part in ("", ".", "..") for part in name.split("/")
        ):
            raise ValueError("source_invalid_evidence")
    with TemporaryDirectory(prefix="factory-evidence-") as temporary:
        snapshot = Run(Path(temporary), report=run.report)
        snapshot.path.mkdir()
        (snapshot.path / "manifest.json").write_bytes(raw)
        for name in names:
            data = read(run.path / name, limit=16 * 1024 * 1024)
            path = snapshot.path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        checked = replay.recorded_manifest(snapshot)
        if run.report.get("mode") == "independent":
            spec = parse((snapshot.path / "verification.toml").read_bytes())
            if isinstance(spec, Harness) and not (spec.browser or spec.data):
                raise ValueError("source_invalid_evidence")
        name = f"attempts/{checked['attempt']:03d}/verification.json"
        saved = json.loads(
            replay.read_checked(snapshot.path / name, checked["artifacts"][name])
        )
        return checked, saved


def source(run: Run) -> dict:
    """Validate a loaded final passing run without executing its candidate or checks.

    Errors are fixed codes. The caller validates the run ID and uses Run.load.
    Project checks remain local evidence, never external acceptance.
    """
    report = run.report
    if report.get("status") != "passed" or not report.get("finished"):
        raise ValueError("source_not_passed")
    try:
        if (
            not re.fullmatch(r"[0-9a-f]{32}", report["run_id"])
            or report["run_id"] != run.path.name
        ):
            raise ValueError("source_invalid_evidence")
        manifest, saved = _manifest(run)
        attempts = report["attempts"]
        attempt = attempts[-1]
        number = len(attempts)
        artifacts = manifest["artifacts"]
        patch = artifacts["change.patch"]
        saved.pop("output", None)
        if (
            manifest["attempt"] != number
            or attempt["number"] != number
            or report["patch_attempt"] != number
            or attempt["status"] != "passed"
            or saved != attempt
            or outcome_fields(attempt) != manifest["original"]
            or manifest["repo"] != report["repo"]
            or manifest["base_commit"] != report["base_commit"]
            or patch != report["patch_sha256"]
            or patch != attempt["patch_sha256"]
            or patch != artifacts[f"attempts/{number:03d}/change.patch"]
            or any(
                artifacts[name] != report[field]
                for name, field in (
                    ("task.toml", "task_sha256"),
                    ("verification.toml", "verification_sha256"),
                    ("acceptance.py", "tests_sha256"),
                )
            )
            or any(
                digest != manifest["candidate_sha256"]
                for digest in (
                    report.get("candidate_sha256", manifest["candidate_sha256"]),
                    attempt.get("candidate_sha256", manifest["candidate_sha256"]),
                )
            )
            or not all(
                isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                for value in (patch, manifest["candidate_sha256"])
            )
            or report["execution_type"]
            not in ("verification", "scripted", "live", "maintenance")
        ):
            raise ValueError("source_invalid_evidence")
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RecursionError,
    ) as exc:
        raise ValueError("source_invalid_evidence") from exc
    identity = observations.repository_id(report["repo"])
    if not identity or identity != report.get("repository_id"):
        raise ValueError("source_repository_mismatch")
    result = dict(
        run_id=report["run_id"],
        repository_id=identity,
        attempt=number,
        manifest_sha256=report["manifest_sha256"],
        candidate_sha256=manifest["candidate_sha256"],
        patch_sha256=patch,
        base_commit=manifest["base_commit"],
        execution_type=report["execution_type"],
        status="passed",
    )
    if report["execution_type"] == "verification" and report.get("mode") in (
        "independent",
        "development",
    ):
        result["local_check_classification"] = report["mode"]
    return result
