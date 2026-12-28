"""One-shot deterministic stale-base evidence. Never grants delivery authority."""

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import issue_delivery as delivery
from . import observations, replay, workspace
from .artifacts import write


def portable(run, *, maintenance_selection=None):
    manifest, _ = delivery.drafts.verified(run)
    original = copy.deepcopy(run.report)
    # Only PR refresh can replace this baseline, after rechecking the mapping.
    if maintenance_selection is not None:
        evidence = manifest["original"].get("maintenance")
        delivery.require(
            evidence
            and original.get("maintenance_selection") == maintenance_selection
            and [evidence["repository"], evidence["policy"]] == maintenance_selection
            and evidence["base"] == manifest["base_commit"],
            "Missing or changed maintenance approval",
        )
        # Replay must not treat the prior tree's maintenance result as portable.
        outcome = manifest["original"].copy()
        del outcome["maintenance"]
        manifest = {**manifest, "original": outcome}
    # Original-baseline policies cannot be silently transplanted to a new base.
    delivery.require(
        not manifest.get("requirements")
        and not original.get("review_probes")
        and not manifest["original"].get("maintenance")
        and not manifest["original"].get("test_integrity"),
        "Baseline-bound evidence requires human revalidation",
    )
    return manifest, original


def reconstruct(folder, out, policy, claim, base, run, manifest, task=None):
    root = (
        out / "issue-bases" / observations.digest((claim["host"], claim["repository"]))
    )
    delivery.require(
        not root.is_symlink() and root.resolve().is_relative_to(out.resolve()),
        "Untrusted mirror location",
    )
    delivery.fetch(root, policy, base)
    workspace.git(root, "merge-base", "--is-ancestor", claim["base"], base)
    source = folder / "source"
    workspace.snapshot(root, source, base)
    before = workspace.context(source, task) if task else None
    patch = replay.read_checked(
        run.path / "change.patch", manifest["artifacts"]["change.patch"]
    )
    patch_path = folder / "change.patch"
    patch_path.write_bytes(patch)
    # No three-way merge, conflict resolution, regeneration or new proposal.
    workspace.git(source, "apply", "--index", str(patch_path))
    workspace.prepare_source(source, manifest.get("file_mode", 0o644))
    snapshot = {
        **manifest,
        "repo": str(root),
        "base_commit": base,
        "candidate_sha256": replay.tree_hash(source),
    }
    return snapshot, source, before, patch


def revalidate(db, out, repo, path, policy, claim, run):
    key = (claim["host"], claim["repository"], claim["issue"])
    receipt = run.path / "issue-revalidation.json"
    delivery.require(policy.revalidate_stale, "Stale-base revalidation disabled")
    delivery.require(
        claim["phase"] in ("queued", "verified", "published", "pending"),
        "Held or uncertain delivery requires human revalidation",
    )
    delivery.require(not receipt.exists(), "Automatic revalidation already reserved")
    manifest, original = portable(run)
    base = delivery.head(policy)
    delivery.require(base != claim["base"], "Base did not advance")
    current = {**claim, "base": base}
    if claim["pr"]:
        # Reconstruct the published branch from the original run, not the new base.
        request, _ = delivery.publication_plan(run, policy)

    def authorize():
        delivery.require(
            delivery.status(db, key) == claim
            and delivery.Run.load(out, db, claim["run"]).report == original,
            "Delivery evidence changed during revalidation",
        )
        delivery.validate(repo, path, out, policy, current)
        if claim["pr"]:
            state = json.loads((run.path / "issue-publication.json").read_text())
            delivery.require(
                state["status"] == "submitted"
                and state["number"] == claim["pr"]
                and state["commit"] == claim["head"]
                and state["plan"] == request,
                "Publication receipt identity changed",
            )
            pr = delivery.github.api(
                f"repos/{policy.target}/pulls/{claim['pr']}", host=policy.host
            )
            delivery.check_pr_identity(policy, claim, pr, request)
            delivery.require(
                pr["state"] == "open"
                and pr["draft"] is False
                and not {"hold", "factory-hold"}.intersection(
                    label["name"].lower() for label in pr["labels"]
                ),
                "PR identity or authorization changed",
            )
        delivery.drafts.verified(run)

    authorize()
    record = dict(
        version=1,
        status="reserved",
        run=run.path.name,
        original_base=claim["base"],
        refreshed_base=base,
        patch_sha256=original["patch_sha256"],
        manifest_sha256=original["manifest_sha256"],
        grant_hash=claim["grant_hash"],
        publication_authorized=False,
        review_inherited=False,
    )
    # Exclusive creation consumes the only automatic attempt, including a crash.
    with receipt.open("x") as stream:
        json.dump(record, stream, sort_keys=True)
    receipt.chmod(0o600)
    delivery.save(
        db, key, "held", "Automatic revalidation reserved. Human review required"
    )
    claim = delivery.status(db, key)
    current = {**claim, "base": base}
    try:
        authorize()
        with TemporaryDirectory() as temp:
            snapshot, *_ = reconstruct(
                Path(temp), out, policy, claim, base, run, manifest
            )
            authorize()
            result = replay.verify_snapshot(run, snapshot, run, manifest, replay=True)
            authorize()
        record.update(
            status="passed" if result["status"] == "passed" else "failed",
            candidate_sha256=snapshot["candidate_sha256"],
            verification=result,
        )
        write(receipt, record)
        delivery.save(
            db,
            key,
            "held",
            "Refreshed-base checks "
            + record["status"]
            + ". Fresh human review required. PR unchanged",
        )
    except BaseException:
        record["status"] = "blocked"
        write(receipt, record)
        delivery.save(
            db,
            key,
            "held",
            "Revalidation interrupted or blocked. Inspect private evidence",
        )
        raise
