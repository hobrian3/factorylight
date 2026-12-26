import copy
import hashlib
import json
import os
from contextlib import closing

import pytest

from software_factory import replay
from software_factory.artifacts import Run, connect, write
from software_factory.evidence_source import private, read, source
from software_factory.workspace import git


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def recorded(tmp_path, repo, example):
    run = Run(tmp_path / "state")
    run.enqueue(
        (example / "task.toml").read_bytes(),
        (example / "verification.toml").read_bytes(),
        (example / "acceptance/test_events.py").read_bytes(),
        local=True,
        repo=str(repo),
        base_commit=git(repo, "rev-parse", "HEAD").decode().strip(),
        execution_type="verification",
        mode="independent",
    )
    patch = b""
    result = dict(
        number=1,
        status="passed",
        exit_code=0,
        checks={"passed": 1},
        patch_sha256=sha(patch),
    )
    folder = run.path / "attempts/001"
    folder.mkdir(parents=True)
    (folder / "change.patch").write_bytes(patch)
    (run.path / "change.patch").write_bytes(patch)
    write(folder / "verification.json", dict(result, output="private diagnostics"))
    run.report.update(image_id="fixed", patch_attempt=1, patch_sha256=sha(patch))
    run.report["attempts"].append(result)
    replay.record(run, repo, result)
    run.finish("passed")
    return run


def rewrite_manifest(run, change):
    path = run.path / "manifest.json"
    manifest = json.loads(path.read_bytes())
    change(manifest)
    write(path, manifest)
    run.report["manifest_sha256"] = sha(path.read_bytes())


def test_standalone_manifest_candidate_and_allowlist(recorded, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Source executed candidate verification")

    monkeypatch.setattr("software_factory.verification.verify_candidate", forbidden)
    assert "candidate_sha256" not in recorded.report
    result = source(recorded)
    assert set(result) == {
        "run_id",
        "repository_id",
        "attempt",
        "manifest_sha256",
        "candidate_sha256",
        "patch_sha256",
        "base_commit",
        "execution_type",
        "status",
        "local_check_classification",
    }
    assert result["status"] == "passed"
    assert result["local_check_classification"] == "independent"
    assert "private diagnostics" not in json.dumps(result)
    assert str(recorded.path) not in json.dumps(result)


@pytest.mark.parametrize("status", ["failed", "verifying", "queued", "cancelled"])
def test_reject_incomplete_or_failed(recorded, status):
    recorded.report["status"] = status
    with pytest.raises(ValueError, match="^source_not_passed$"):
        source(recorded)


@pytest.mark.parametrize(
    "field",
    [
        "candidate_sha256",
        "patch_sha256",
        "base_commit",
        "task_sha256",
        "verification_sha256",
        "tests_sha256",
        "patch_attempt",
    ],
)
def test_report_binding(recorded, field):
    recorded.report[field] = "changed"
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


def test_reject_earlier_attempt(recorded):
    later = copy.deepcopy(recorded.report["attempts"][0])
    later["number"] = 2
    recorded.report["attempts"].append(later)
    recorded.report["patch_attempt"] = 2
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


def test_reject_saved_verification_disagreement(recorded):
    recorded.report["attempts"][0]["duration_seconds"] = 999
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


@pytest.mark.parametrize(
    "name",
    [
        "manifest.json",
        "change.patch",
        "attempts/001/change.patch",
        "attempts/001/verification.json",
        "acceptance.py",
        "verification.toml",
    ],
)
def test_reject_tampered_or_missing_artifact(recorded, name):
    path = recorded.path / name
    path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)
    path.unlink()
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


@pytest.mark.parametrize(
    "name",
    ["../outside", "/outside", "attempts/../outside", "attempts//outside", "./outside"],
)
def test_reject_escape_before_replay(recorded, name, monkeypatch):
    rewrite_manifest(recorded, lambda m: m["artifacts"].update({name: sha(b"secret")}))
    monkeypatch.setattr(
        replay,
        "recorded_manifest",
        lambda *_: pytest.fail("Unsafe manifest reached replay"),
    )
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


@pytest.mark.parametrize("name", ["manifest.json", "change.patch", "attempts"])
def test_reject_symlink_substitution(recorded, tmp_path, name, monkeypatch):
    path = recorded.path / name
    outside = tmp_path / "outside"
    path.rename(outside)
    path.symlink_to(outside, target_is_directory=outside.is_dir())
    monkeypatch.setattr(
        replay, "recorded_manifest", lambda *_: pytest.fail("Symlink reached replay")
    )
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


def test_replay_reads_snapshot_after_substitution(recorded, tmp_path, monkeypatch):
    original = replay.recorded_manifest

    def swap(snapshot):
        path = recorded.path / "change.patch"
        path.unlink()
        path.symlink_to(tmp_path / "missing")
        return original(snapshot)

    monkeypatch.setattr(replay, "recorded_manifest", swap)
    assert source(recorded)["status"] == "passed"


@pytest.mark.parametrize("value", [None, [], 7, "bad"])
def test_reject_malformed_manifest(recorded, value):
    path = recorded.path / "manifest.json"
    write(path, value)
    recorded.report["manifest_sha256"] = sha(path.read_bytes())
    with pytest.raises(ValueError, match="^source_invalid_evidence$"):
        source(recorded)


def test_safe_reader_permissions_and_limit(tmp_path):
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    path = folder / "input.json"
    path.write_bytes(b"12345")
    path.chmod(0o600)
    assert read(path, protected=True, limit=5) == b"12345"
    with pytest.raises(ValueError, match="^input_too_large$"):
        read(path, limit=4)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="^unsafe_permissions$"):
        read(path, protected=True)
    path.chmod(0o600)
    folder.chmod(0o755)
    with pytest.raises(ValueError, match="^unsafe_permissions$"):
        read(path, protected=True)
    with pytest.raises(ValueError, match="^unsafe_path$"):
        read(folder / ".." / "private" / "input.json")


def test_safe_reader_rejects_links_and_special_files(tmp_path):
    original = tmp_path / "original"
    original.write_bytes(b"secret")
    link = tmp_path / "link"
    link.symlink_to(original)
    with pytest.raises(OSError):
        read(link)
    link.unlink()
    link.hardlink_to(original)
    with pytest.raises(ValueError, match="^unsafe_file$"):
        read(link)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="^unsafe_file$"):
        read(fifo)


def test_private_rejects_other_owner():
    class Info:
        st_uid = os.getuid() + 1
        st_mode = 0o600

    with pytest.raises(ValueError, match="^unsafe_permissions$"):
        private(Info())


def test_reject_replaced_repository(recorded, repo):
    repo.rename(repo.with_name("old-target"))
    repo.mkdir()
    git(repo, "init")
    with pytest.raises(ValueError, match="^source_repository_mismatch$"):
        source(recorded)


def test_reject_repository_substitution(recorded, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init")
    recorded.report["repo"] = str(other)
    rewrite_manifest(recorded, lambda m: m.update(repo=str(other)))
    with pytest.raises(ValueError, match="^source_repository_mismatch$"):
        source(recorded)


@pytest.mark.docker
def test_real_g1_uncommitted_local(factory, repo, tmp_path):
    (repo / "shipping.py").write_text(
        "def fee(total):\n    return 5 if total < 50 else 0\n"
    )
    profile = tmp_path / "verification.toml"
    profile.write_text("""version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "python:3.12-slim"
cases = "cases.json"
command = ["python", "-B", "-c", "import json,sys; from shipping import fee; print(fee(json.load(sys.stdin)))"]
""")
    (tmp_path / "cases.json").write_text(
        '[{"input":49,"expected":5},{"input":50,"expected":0}]'
    )
    before = git(repo, "status", "--porcelain")
    response = json.loads(
        factory("verify", "--repo", repo, "--verification", profile, "--json")
    )
    with closing(connect(tmp_path / "state")) as db:
        run = Run.load(tmp_path / "state", db, response["run_id"])
        evidence = source(run)
        assert "candidate_sha256" not in run.report
        assert evidence["local_check_classification"] == "independent"
        assert evidence["attempt"] == 1
        assert evidence["candidate_sha256"] != replay.tree_hash(repo)
    assert git(repo, "status", "--porcelain") == before


@pytest.mark.docker
def test_real_project_checks_remain_development(factory, repo, tmp_path):
    profile = tmp_path / "project.toml"
    profile.write_text("""version=1
[harness]
capabilities=["commands"]
[[harness.commands]]
name="project"
image="python:3.12-slim"
command=["python", "-c", "print('project checks only')"]
""")
    result = json.loads(
        factory(
            "verify",
            "--repo",
            repo,
            "--verification",
            profile,
            "--json",
        )
    )
    with closing(connect(tmp_path / "state")) as db:
        run = Run.load(tmp_path / "state", db, result["run_id"])
        evidence = source(run)
        assert evidence["local_check_classification"] == "development"
        assert "acceptance" not in evidence
        assert run.report["attempts"][0]["project_checks"][0]["status"] == "passed"
        run.report["mode"] = "independent"
        with pytest.raises(ValueError, match="source_invalid_evidence"):
            source(run)


@pytest.mark.docker
def test_real_g1_managed_scripted_repair(factory, repo, tmp_path):
    (repo / "shipping.py").write_text("def fee(total):\n    return 5\n")
    git(repo, "add", "shipping.py")
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "G1 baseline",
    )
    task = tmp_path / "task.toml"
    task.write_text("""id = "g1-shipping"
title = "Correct the shipping threshold"
description = "Shipping is free for totals of at least 50. Other totals cost 5."
allowed_paths = ["shipping.py"]
acceptance_criteria = ["Return 5 below 50 and 0 from 50"]
""")
    profile = tmp_path / "verification.toml"
    profile.write_text("""version = 1
[harness]
capabilities = ["data"]
[harness.data]
image = "python:3.12-slim"
cases = "cases.json"
command = ["python", "-B", "-c", "import json,sys; from shipping import fee; print(fee(json.load(sys.stdin)))"]
""")
    (tmp_path / "cases.json").write_text(
        '[{"input":49,"expected":5},{"input":50,"expected":0}]'
    )
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    for number, operator in enumerate((">", ">="), 1):
        write(
            fixtures / f"{number}.json",
            dict(
                summary="Correct shipping threshold",
                files=[
                    dict(
                        path="shipping.py",
                        content=f"def fee(total):\n    return 0 if total {operator} 50 else 5\n",
                    )
                ],
            ),
        )
    key = factory(
        "run",
        "--demo",
        "--repo",
        repo,
        "--task",
        task,
        "--verification",
        profile,
        "--fixtures",
        fixtures,
    ).split()[1]
    with closing(connect(tmp_path / "state")) as db:
        run = Run.load(tmp_path / "state", db, key)
        evidence = source(run)
        assert evidence["attempt"] == 2
        assert evidence["execution_type"] == "scripted"
        assert "local_check_classification" not in evidence
        assert run.report["attempts"][0]["status"] == "failed"
        assert evidence["candidate_sha256"] == run.report["candidate_sha256"]
        # A final passing summary cannot promote an earlier failing manifest.
        path = run.path / "attempts/001/verification.json"
        path.write_bytes(path.read_bytes() + b"tampered earlier attempt")
        assert source(run) == evidence
        run.report["status"] = "failed"
        with pytest.raises(ValueError, match="^source_not_passed$"):
            source(run)
