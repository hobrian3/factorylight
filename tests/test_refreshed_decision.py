"""Bind offline action evidence to the reviewed tree, not its predecessor."""

import json
from types import SimpleNamespace

import pytest

from software_factory import decisions, issue_delivery, observations, workspace
from software_factory.decision_rules import Gate, Snapshot
from software_factory.execution import drafts


@pytest.mark.parametrize(
    "action,equal_tree", [("refresh", False), ("merge", False), ("merge", True)]
)
def test_current_refresh_receipt_and_head(
    action, equal_tree, tmp_path, monkeypatch, repo
):
    linked = tmp_path / "other-checkout"
    clone = tmp_path / "other-repository"
    workspace.git(repo, "worktree", "add", "--detach", str(linked))
    workspace.git(repo, "clone", "--local", str(repo), str(clone))
    db = decisions.connect(tmp_path)
    issue_delivery.schema(db)
    old, new, base = (c * 40 for c in "abc")
    before, after, grant, revision, manifest = (c * 64 for c in "12345")
    if equal_tree:
        after = before
    original = "f" * 40
    publication = tmp_path / "issue-publication.json"
    publication.write_text(
        json.dumps(
            dict(
                status="submitted",
                number=7,
                commit=old,
                plan=dict(
                    candidate=before,
                    parent=original,
                    host="github.com",
                    repository_id=5,
                ),
            )
        )
    )
    head = old if action == "refresh" else new
    run_id = "a" * 32
    key = ["github.com", 5, 6]
    run = SimpleNamespace(
        path=tmp_path,
        report=dict(
            intake=key,
            issue_grant=dict(
                repo=str(repo), checkout=observations.repository_id(repo), digest=grant
            ),
        ),
        _saved="{}",
    )
    local = dict(
        attempt=1,
        execution_type="live",
        manifest_sha256=manifest,
        candidate_sha256=before,
        patch_sha256="7" * 64,
        base_commit=original,
    )
    monkeypatch.setattr(decisions.evidence, "verified_source", lambda *a: (run, local))
    monkeypatch.setattr(
        drafts,
        "verified",
        lambda run: (
            None,
            dict(execution_type="live", provider="codex", review_id=run_id),
        ),
    )
    record = dict(
        base=base,
        previous=old,
        original_base=original,
        patch_sha256=local["patch_sha256"],
        expected=new,
        head=new if action == "merge" else None,
        candidate=after,
        tree="e" * 40,
        grant_hash=grant,
        manifest_sha256=manifest,
        verification=dict(status="passed"),
        review=dict(verdict="passed"),
    )
    with db:
        db.execute(
            "INSERT INTO issue_deliveries (host, repository, issue, revision, grant_hash, run, head, pr, candidate) VALUES (?,?,?,?,?,?,?,7,?)",
            (
                *key,
                revision,
                grant,
                run_id,
                head,
                after if action == "merge" else before,
            ),
        )
        db.execute(
            "INSERT INTO issue_refreshes VALUES (?,?)", (run_id, json.dumps(record))
        )
        db.execute("CREATE TEMP TABLE tasks (id, status, report)")
        db.execute("INSERT INTO tasks VALUES (?, 'passed', '{}')", (run_id,))
    snapshot = Snapshot(
        action=action,
        valid_until="2030-01-01T00:00:00Z",
        binding=dict(
            repository_id=observations.repository_id(linked),
            issue=6,
            revision=revision,
            base=base,
            grant_sha256=grant,
            policy_sha256=grant,
            pr=7,
            head=head,
            attempt=1,
            run_id=run_id,
            candidate_sha256=after,
        ),
    )

    def read():
        return decisions.candidate(
            tmp_path, db, None, None, Gate(action=action), snapshot, None
        )

    rows, _ = read()
    source = rows[0]["source"]
    assert source["candidate_sha256"] == after and source["base_commit"] == base
    assert source["original_manifest_sha256"] == manifest
    assert source["verification_sha256"] == decisions.digest(
        json.dumps(record["verification"]).encode()
    )
    snapshot.binding.repository_id = observations.repository_id(clone)
    with pytest.raises(decisions.Blocked, match="repository_changed"):
        read()
    snapshot.binding.repository_id = observations.repository_id(repo)
    snapshot.binding.head = "d" * 40
    with pytest.raises(decisions.Blocked, match="pr_changed"):
        read()
    snapshot.binding.head = head
    if action == "merge":
        with db:
            db.execute("DELETE FROM issue_refreshes WHERE run=?", (run_id,))
        snapshot.binding.candidate_sha256 = before
        snapshot.binding.base = original
        with pytest.raises(
            decisions.Blocked,
            match="publication_changed" if equal_tree else "candidate_changed",
        ):
            read()
        with db:
            db.execute("UPDATE issue_deliveries SET head=?,candidate=?", (old, before))
        snapshot.binding.head = old
        assert read()[0][0]["reason"] == "verified_manifest"
    else:
        repo.rename(tmp_path / "displaced")
        clone.rename(repo)
        snapshot.binding.repository_id = observations.repository_id(repo)
        with pytest.raises(decisions.Blocked, match="repository_changed"):
            read()
    db.close()
