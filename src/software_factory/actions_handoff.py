"""Offline, operator-signed issue publication evidence for the Actions controller."""

import base64
import hashlib
import json
import re
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from . import github, issue_intake
from .downstream_proof import Hold

PREFIX = "factorylight-actions-v1:"


def _require(ok):
    if not ok:
        raise ValueError("Missing or inconsistent worker evidence")


def _openssl(*args, data=b""):
    return subprocess.run(
        ["openssl", *args], input=data, capture_output=True, check=True, timeout=10
    ).stdout


def _publication(out, run_id, db):
    from . import issue_delivery as delivery
    from . import manager_delivery
    from .artifacts import Run

    _require(re.fullmatch("[a-f0-9]{32}", run_id))
    run = Run.load(out, db, run_id)
    r = run.report
    _require(r["run_id"] == run_id and run.path.resolve() == out / run_id)
    guard = r["issue_grant"]
    raw = github.read_private(Path(guard["path"]))
    _require(
        raw and hashlib.sha256(raw.encode()).hexdigest() == guard["actions_policy"]
    )
    p = delivery.Grant.model_validate(tomllib.loads(raw))
    _require(
        p.actions
        and not p.paused
        and Path(p.state) == out
        and p.checkout == guard["checkout"]
    )
    delivery.actions_owner(p)
    d = delivery.status(db, r["intake"])
    _require(
        d
        and r["intake"] == ["github.com", p.repository_id, d["issue"]]
        and d["run"] == run_id
        and d["phase"] == "published"
        and not d["merged"]
        and d["grant_hash"] == guard["digest"]
        and d["revision"] == guard["revision"]
        and d["number"] == guard["number"]
        and guard["actor"] in p.maintainers
        and guard.get("manual_merge") is False
        and d["candidate"] == r["candidate_sha256"]
        and d["base"] == r["base_commit"]
        and not (run.path / "issue-revalidation.json").exists()
    )
    delivery.check_roles(p, d, r)
    # Reconstruct the reviewed tree from the recorded patch and verified manifest.
    plan, changes = delivery.publication_plan(run, p)
    delivery.ordinary_paths(p, changes)
    request = json.loads(
        (run.path / "manager-request.json").read_text(),
        object_pairs_hook=manager_delivery.unique_object,
    )
    _require(request["action"] == "create" and request["pr"] is None)
    manager_delivery.created_here(
        run,
        plan,
        dict(
            request,
            pr=d["pr"],
            head=d["head"],
            registration=f"github.com:{p.repository_id}",
            host=p.host,
            target=p.target,
            repository_id=p.repository_id,
            base_ref=p.base,
            issue_id=d["issue"],
            issue_number=d["number"],
            revision=d["revision"],
            grant_sha256=d["grant_hash"],
            run=run_id,
            branch=plan["branch"],
            patch_sha256=r["patch_sha256"],
            manifest_sha256=r["manifest_sha256"],
        ),
    )
    return dict(
        repo=p.target,
        repository=p.repository_id,
        branch=p.base,
        pr=d["pr"],
        head=d["head"],
        base=d["base"],
        tree=plan["tree"],
        run=run_id,
        candidate=d["candidate"],
        issue=d["issue"],
        number=d["number"],
        revision=d["revision"],
        actor=guard["actor"],
        label=p.authorization_label,
        grant=d["grant_hash"],
        body_sha256=request["body_sha256"],
    )


def export(out: Path, run_id: str, private_key: Path) -> str:
    """Return one PR comment. Never contact GitHub or place a key in the run."""
    from . import manager
    from .evidence import readonly

    with closing(readonly(out)) as db:
        db.execute("BEGIN")
        record = _publication(out, run_id, db)
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    message = PREFIX.encode() + base64.b64encode(raw)
    manager.private(private_key)
    _require(private_key.is_file() and not private_key.is_relative_to(out))
    _check_rsa(_openssl("rsa", "-in", private_key, "-passin", "pass:", "-pubout"))
    signature = _openssl(
        "dgst", "-sha256", "-sign", private_key, "-passin", "pass:", data=message
    )
    return message.decode() + ":" + base64.b64encode(signature).decode()


def _check_rsa(public):
    description = _openssl("rsa", "-pubin", "-text", "-noout", data=public)
    _require(re.match(rb"Public-Key: \((2048|3072|4096) bit\)", description))


def _receipt(api, n, key):
    _require(key and key.startswith("-----BEGIN PUBLIC KEY-----"))
    comments = api.pages(f"issues/{n}/comments")
    bodies = [c["body"] for c in comments if c["body"].startswith(PREFIX)]
    _require(len(bodies) == 1 and len(bodies[0]) <= 8192)
    message, encoded = bodies[0].rsplit(":", 1)
    signature = base64.b64decode(encoded, validate=True)
    with TemporaryDirectory() as folder:
        public, sig = Path(folder) / "public.pem", Path(folder) / "signature"
        public.write_text(key)
        sig.write_bytes(signature)
        _check_rsa(key.encode())
        _openssl(
            "dgst",
            "-sha256",
            "-verify",
            public,
            "-signature",
            sig,
            data=message.encode(),
        )
    return json.loads(
        base64.b64decode(message[len(PREFIX) :], validate=True)
    ), hashlib.sha256(message.encode()).hexdigest()


def _approval(api, record, policy):
    """Match the autonomous issue_intake revision using the controller's bounded client."""
    from .issue_delivery import manual_merge

    n, label = record["number"], policy.worker_label
    _require(label == record["label"] and record["actor"] in policy.worker_maintainers)
    issue = api.get(f"issues/{n}")
    labels = issue_intake.names(issue["labels"])
    _require(
        issue["id"] == record["issue"]
        and issue["number"] == n
        and "pull_request" not in issue
        and issue["state"] == "open"
        and not manual_merge(issue)
        and label in labels
        and not {
            "hold",
            "factory-hold",
            *(v.lower() for v in policy.hold_labels),
        }.intersection(labels)
    )
    owner, name = api.context.repo.split("/")
    query = issue_intake.QUERY.replace("actor{login}", "actor{... on User{login}}")
    result = api.request(
        "graphql", dict(query=query, variables=dict(owner=owner, name=name, n=n))
    )
    live = result["data"]["repository"]["issue"]
    body = issue["body"] if issue["body"] is not None else ""
    _require(
        "errors" not in result
        and live["id"] == issue["node_id"]
        and live["id"]
        and live["number"] == n
        and live["state"] == "OPEN"
        and live["title"] == issue["title"]
        and live["body"] == body
        and issue_intake.names(issue_intake.complete(live["labels"])) == labels
    )
    events = issue_intake.complete(live["timelineItems"])
    _require(events and len({e["id"] for e in events}) == len(events))
    active = events[-1]
    instant = issue_intake.instant
    applied = instant(active["createdAt"])
    edited = live["lastEditedAt"]
    _require(
        active["__typename"] == "LabeledEvent"
        and active["label"]["name"].lower() == label
        and active["actor"]["login"] == record["actor"]
        and (edited is None or applied > instant(edited))
        and all(applied > instant(e["createdAt"]) for e in events[:-1])
    )
    evidence = [
        issue["id"],
        live["id"],
        n,
        live["title"],
        body,
        labels,
        edited,
        [(e["__typename"], e["id"]) for e in events],
        record["actor"],
        active["createdAt"],
    ]
    _require(
        hashlib.sha256(json.dumps(evidence).encode()).hexdigest() == record["revision"]
    )


def verify(api, pr, policy, proof):
    """Require one valid receipt and fresh GitHub authorization for a worker PR."""
    try:
        _require(
            pr["state"] == "open"
            and pr["merged"] is False
            and pr["draft"] is False
            and pr["auto_merge"] is None
        )
        record, digest = _receipt(api, pr["number"], policy.worker_public_key)
        _require(
            all(
                type(record[k]) is int and record[k] > 0
                for k in ("repository", "pr", "issue", "number")
            )
        )
        _require(
            all(
                re.fullmatch("[a-f0-9]{64}", record[k])
                for k in ("revision", "grant", "candidate")
            )
        )
        _require(
            all(
                re.fullmatch("[a-f0-9]{40}", record[k])
                for k in ("head", "tree", "base")
            )
        )
        _require(
            re.fullmatch("[a-f0-9]{32}", record["run"])
            and record["repo"] == api.context.repo.lower()
            and record["repository"]
            == api.context.repository_id
            == pr["head"]["repo"]["id"]
            == pr["base"]["repo"]["id"]
            and record["pr"] == pr["number"]
            and record["head"] == pr["head"]["sha"]
            and record["base"] == pr["base"]["sha"]
            and all(proof[k] == record[k] for k in ("pr", "head", "base") if k in proof)
            and record["branch"] == pr["base"]["ref"] == policy.base
            and pr["head"]["ref"] == f"factory/{record['run']}-{record['tree'][:12]}"
            and f"Closes #{record['number']}" in pr["body"].splitlines()
            and hashlib.sha256(pr["body"].encode()).hexdigest() == record["body_sha256"]
        )
        commit = api.get("git/commits/" + record["head"])
        _require(
            commit["sha"] == record["head"]
            and commit["tree"]["sha"] == record["tree"]
            and [p["sha"] for p in commit["parents"]] == [record["base"]]
        )
        _approval(api, record, policy)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        raise Hold(
            "blocked",
            "Check signed worker handoff and current issue authorization",
            "ownership",
        ) from exc
    proof["worker"] = dict(record, receipt=digest)
