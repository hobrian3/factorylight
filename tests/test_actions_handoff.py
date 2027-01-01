import hashlib
import json
import sqlite3
import subprocess
from contextlib import closing
from types import SimpleNamespace

import pytest
from issue_fixture import evidence

from software_factory import actions_handoff as handoff
from software_factory import github, issue_intake, manager
from software_factory import issue_delivery as delivery
from software_factory.downstream_proof import Hold

RUN = "a" * 32
BASE, HEAD, TREE = "b" * 40, "c" * 40, "d" * 40
CANDIDATE, GRANT = "e" * 64, "f" * 64
REPO = "sample/project"
BRANCH = f"factory/{RUN}-{TREE[:12]}"


def grant(out):
    return dict(
        host="github.com",
        target=REPO,
        repository_id=99,
        base="trunk",
        checkout="example",
        state=str(out),
        verification="verification.toml",
        allowed_paths=["data.py"],
        acceptance_criteria=["Check value"],
        maintainers=["maintainer"],
        execute=True,
        publish=True,
        actions=True,
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(merge=True),
        dict(autonomous=True),
        dict(publish=False),
        dict(refresh_stale=True),
        dict(revalidate_stale=True),
        dict(maintainers=[]),
        dict(actions="true"),
    ],
)
def test_exclusive_worker(tmp_path, change):
    with pytest.raises(ValueError):
        delivery.Grant.model_validate(grant(tmp_path) | change)


@pytest.fixture(scope="module")
def signing_key(tmp_path_factory):
    key = tmp_path_factory.mktemp("operator") / "worker.pem"
    subprocess.run(["openssl", "genrsa", "-out", key, "2048"], check=True)
    key.chmod(0o600)
    return key, subprocess.check_output(
        ["openssl", "rsa", "-in", key, "-pubout"], text=True
    )


class Client:
    context = SimpleNamespace(repo=REPO, repository_id=99)

    def __init__(self):
        self.issue = dict(
            id=81,
            node_id="I_81",
            number=1,
            state="open",
            title="First",
            body="PRIVATE_REQUEST",
            labels=[dict(name="factory")],
        )
        self.graph = evidence(self.issue)
        self.commit = dict(sha=HEAD, tree=dict(sha=TREE), parents=[dict(sha=BASE)])
        self.pr = dict(
            number=12,
            body="Closes #1",
            head=dict(sha=HEAD, ref=BRANCH, repo=dict(id=99)),
            base=dict(sha=BASE, ref="trunk", repo=dict(id=99)),
            state="open",
            merged=False,
            draft=False,
            auto_merge=None,
        )

    def pages(self, path):
        assert path == f"issues/{self.pr['number']}/comments"
        return self.comments

    def get(self, path):
        return {"issues/1": self.issue, f"git/commits/{HEAD}": self.commit}[path]

    def request(self, path, payload, **kwargs):
        assert path == "graphql" and "actor{... on User{login}}" in payload["query"]
        assert payload["variables"] == dict(owner="sample", name="project", n=1)
        return self.graph


@pytest.fixture
def worker(tmp_path, monkeypatch, signing_key):
    key, public = signing_key
    api = Client()
    monkeypatch.setattr(manager, "database", lambda: tmp_path / "registry" / "db")
    monkeypatch.setattr(github, "api", api.request)
    revision, actor = issue_intake.approval(
        "github.com", REPO, api.issue, autonomous=True
    )
    monkeypatch.setattr(github, "api", lambda *a, **kw: pytest.fail("Online export"))
    out = tmp_path / "state"
    out.mkdir(mode=0o700)
    folder = out / RUN
    folder.mkdir(mode=0o700)
    path = tmp_path / "policy.toml"
    path.write_text("".join(f"{k}={json.dumps(v)}\n" for k, v in grant(out).items()))
    path.chmod(0o600)
    p = delivery.Grant.model_validate(grant(out))
    roles = delivery.resolve(p, 81)
    report = dict(
        run_id=RUN,
        intake=["github.com", 99, 81],
        candidate_sha256=CANDIDATE,
        patch_sha256="1" * 64,
        manifest_sha256="2" * 64,
        base_commit=BASE,
        status="passed",
        review_mode="enforced",
        execution_type="live",
        review_fixtures=None,
        attempts=[{}],
        **delivery.role_fields(roles),
        issue_grant=dict(
            path=str(path),
            checkout="example",
            digest=GRANT,
            actor=actor,
            manual_merge=False,
            revision=revision,
            number=1,
            actions_policy=hashlib.sha256(path.read_bytes()).hexdigest(),
        ),
    )
    with closing(sqlite3.connect(out / "tasks.sqlite3")) as db, db:
        delivery.schema(db)
        db.execute("CREATE TABLE tasks (id TEXT, report TEXT)")
        db.execute("INSERT INTO tasks VALUES (?, ?)", (RUN, json.dumps(report)))
        db.execute(
            """INSERT INTO issue_deliveries
            (host,repository,issue,number,revision,grant_hash,base,phase,run,candidate,pr,head,roles)
            VALUES ('github.com',99,81,1,?,?,?,'published',?,?,12,?,?)""",
            (revision, GRANT, BASE, RUN, CANDIDATE, HEAD, roles.model_dump_json()),
        )
    plan = dict(branch=BRANCH, tree=TREE, parent=BASE, candidate=CANDIDATE, live=True)
    monkeypatch.setattr(
        delivery.drafts,
        "candidate",
        lambda run, folder: (plan.copy(), [dict(path="data.py")]),
    )
    request = dict(
        action="create",
        registration="github.com:99",
        host="github.com",
        target=REPO,
        repository_id=99,
        base_ref="trunk",
        base=BASE,
        issue_id=81,
        issue_number=1,
        revision=revision,
        grant_sha256=GRANT,
        run=RUN,
        candidate=CANDIDATE,
        patch_sha256="1" * 64,
        manifest_sha256="2" * 64,
        tree=TREE,
        branch=BRANCH,
        head=HEAD,
        pr=None,
        previous=None,
        protection_sha256=None,
        body_sha256=hashlib.sha256(api.pr["body"].encode()).hexdigest(),
    )
    (folder / "manager-pr-body.json").write_text(json.dumps(dict(body=api.pr["body"])))
    (folder / "manager-request.json").write_text(json.dumps(request))
    (folder / "manager-create.json").write_text(
        json.dumps(dict(request=request, issued_at=1, expires_at=2))
    )
    receipt = folder / "issue-publication.json"
    receipt.write_text(
        json.dumps(
            dict(
                status="submitted",
                creation_confirmed=True,
                commit=HEAD,
                number=12,
                plan=dict(
                    plan,
                    host="github.com",
                    target=REPO,
                    base="trunk",
                    repository_id=99,
                    approved_at=True,
                ),
            )
        )
    )
    policy = SimpleNamespace(
        worker_public_key=public,
        worker_maintainers=["maintainer"],
        worker_label="factory",
        hold_labels=["stop"],
        base="trunk",
    )
    return SimpleNamespace(
        api=api,
        policy=policy,
        out=out,
        key=key,
        receipt=receipt,
        p=p,
        revision=revision,
        path=path,
    )


@pytest.fixture
def signed_comment(worker):
    body = handoff.export(worker.out, RUN, worker.key)
    worker.api.comments = [dict(body="discussion"), dict(body=body)]


@pytest.mark.usefixtures("signed_comment")
def test_signed_private_handoff(worker):
    proof = {}
    handoff.verify(worker.api, worker.api.pr, worker.policy, proof)
    proof = proof["worker"]
    assert proof["candidate"] == CANDIDATE and proof["revision"] == worker.revision
    assert proof["run"] == RUN and proof["issue"] == 81 and proof["pr"] == 12
    assert "PRIVATE_REQUEST" not in json.dumps(proof) and str(
        worker.out
    ) not in json.dumps(proof)


@pytest.mark.parametrize(
    "change",
    [
        "signature",
        "key",
        "removed",
        "duplicate",
        "native",
        "raced",
        "pr",
        "head",
        "tree",
        "base",
        "branch",
        "parents",
        "issue_link",
        "fork",
        "actor",
        "maintainers",
        "edited",
        "closed",
        "revoked",
        "reapplied",
        "hold",
        "truncated",
        "title",
        "app",
    ],
)
@pytest.mark.usefixtures("signed_comment")
def test_stale_or_untrusted_handoff(worker, change):
    api = worker.api
    live = api.graph["data"]["repository"]["issue"]
    event = live["timelineItems"]["nodes"][0]
    body = api.comments[-1]["body"]
    if change == "signature":
        api.comments[-1]["body"] = body[:-8] + "AAAA" + body[-4:]
    if change == "key":
        worker.policy.worker_public_key = None
    if change == "removed":
        api.comments.pop()
    if change == "duplicate":
        api.comments.append(api.comments[-1])
    if change == "native":
        api.pr["auto_merge"] = {}
    if change == "pr":
        api.pr["number"] += 1
    if change in ("head", "base"):
        api.pr[change]["sha"] = "0" * 40
    if change == "tree":
        api.commit["tree"]["sha"] = "0" * 40
    if change == "branch":
        api.pr["head"]["ref"] += "-new"
    if change == "parents":
        api.commit["parents"].append(dict(sha=HEAD))
    if change == "issue_link":
        api.pr["body"] = "Closes #10"
    if change == "fork":
        api.pr["head"]["repo"]["id"] = 98
    if change == "actor":
        event["actor"]["login"] = "other"
    if change == "maintainers":
        worker.policy.worker_maintainers.clear()
    if change == "edited":
        live["lastEditedAt"] = event["createdAt"]
    if change == "closed":
        api.issue["state"] = "closed"
    if change == "revoked":
        api.issue["labels"].clear()
    if change == "reapplied":
        event["id"] = "replacement"
    if change == "hold":
        api.issue["labels"].append(dict(name="STOP"))
    if change == "truncated":
        live["timelineItems"]["pageInfo"]["hasNextPage"] = True
    if change == "title":
        api.issue["title"] = live["title"] = "New title"
    if change == "app":
        event["actor"] = {}
    proof = {"head": "9" * 40} if change == "raced" else {}
    with pytest.raises(Hold):
        handoff.verify(api, api.pr, worker.policy, proof)
    assert "worker" not in proof


@pytest.mark.parametrize(
    "change",
    ["host", "candidate", "head", "review", "grant", "unconfirmed", "held", "consent"],
)
def test_export_refuses_changed_evidence(worker, change, monkeypatch):
    if change == "host":
        with manager.registry() as db, db:
            db.execute(
                "INSERT INTO pr_targets (target, repository_id, managed) VALUES (?,99,0)",
                (REPO,),
            )
    if change in ("candidate", "head", "held"):
        with closing(sqlite3.connect(worker.out / "tasks.sqlite3")) as db, db:
            column = "phase" if change == "held" else change
            db.execute(f"UPDATE issue_deliveries SET {column}='held'")
    if change == "review":

        def reject(*args):
            raise ValueError("Review does not approve this candidate")

        monkeypatch.setattr(delivery.drafts, "candidate", reject)
    if change == "grant":
        worker.path.write_text(worker.path.read_text() + "paused=true\n")
    if change == "consent":
        path = worker.receipt.parent / "manager-create.json"
        consent = json.loads(path.read_text())
        consent["request"]["revision"] = "3" * 64
        path.write_text(json.dumps(consent))
    if change == "unconfirmed":
        receipt = json.loads(worker.receipt.read_text())
        worker.receipt.write_text(json.dumps(dict(receipt, creation_confirmed=False)))
    with pytest.raises(ValueError):
        handoff.export(worker.out, RUN, worker.key)


def test_worker_uses_current_user_label_and_requires_manager_writes(
    worker, monkeypatch
):
    def read(path, payload=None, *, host):
        if path == "graphql":
            return worker.api.request(path, payload)
        assert path == f"repos/{REPO}/issues/1"
        return worker.api.issue

    monkeypatch.setattr(github, "api", read)
    monkeypatch.setattr(delivery.updates, "offline", lambda: False)
    monkeypatch.setattr(delivery, "same_grant", lambda *args: True)
    monkeypatch.setattr(delivery, "head", lambda p: BASE)
    monkeypatch.setattr(issue_intake, "metadata", lambda *args: (99, "trunk"))
    args = (
        None,
        worker.path,
        worker.out,
        worker.p,
        dict(number=1, issue=81, base=BASE, revision=worker.revision),
    )
    assert delivery.validate(*args)["actor"] == "maintainer"
    with pytest.raises(delivery.Hold, match="manager action grants"):
        delivery.validate(*args, writing=True)
    worker.api.graph["data"]["repository"]["issue"]["lastEditedAt"] = (
        "2026-01-02T00:00:02Z"
    )
    with pytest.raises(delivery.Hold, match="approval changed"):
        delivery.validate(*args)


@pytest.mark.parametrize(
    "field, instruction",
    [("title", "MANUAL merge"), ("body", "Manual merging"), ("body", "merge manually")],
)
def test_manual_issue_blocks_even_with_matching_revision(
    worker, monkeypatch, field, instruction
):
    api = worker.api
    api.issue[field] = instruction
    api.graph = evidence(api.issue)
    monkeypatch.setattr(github, "api", api.request)
    revision, actor = issue_intake.approval(
        "github.com", REPO, api.issue, autonomous=True
    )
    record = dict(number=1, issue=81, actor=actor, label="factory", revision=revision)
    with pytest.raises(ValueError, match="worker evidence"):
        handoff._approval(api, record, worker.policy)


@pytest.mark.parametrize("manual", [True, None])
def test_export_requires_explicit_nonmanual_issue(worker, manual):
    with closing(sqlite3.connect(worker.out / "tasks.sqlite3")) as db, db:
        report = json.loads(db.execute("SELECT report FROM tasks").fetchone()[0])
        if manual is None:
            del report["issue_grant"]["manual_merge"]
        else:
            report["issue_grant"]["manual_merge"] = manual
        db.execute("UPDATE tasks SET report=?", (json.dumps(report),))
    with pytest.raises(ValueError, match="worker evidence"):
        handoff.export(worker.out, RUN, worker.key)


@pytest.mark.parametrize("manual", [False, True])
def test_published_worker_never_enters_merge(worker, monkeypatch, manual):
    def read(path, *, host):
        return {
            f"repos/{REPO}/pulls/12": worker.api.pr,
            f"repos/{REPO}/git/commits/{HEAD}": worker.api.commit,
        }[path]

    monkeypatch.setattr(github, "api", read)
    issue = dict(title="Fix", body="Merge manually" if manual else "")
    monkeypatch.setattr(delivery, "validate", lambda *a, **kw: issue)
    monkeypatch.setattr(delivery, "merge_checks", lambda *a, **kw: pytest.fail("merge"))
    key = ["github.com", 99, 81]
    with closing(sqlite3.connect(worker.out / "tasks.sqlite3")) as db:
        delivery._integrate(db, worker.out, None, worker.path, worker.p, key)
        row = delivery.status(db, key)
        assert row["phase"] == ("pending" if manual else "published")
        reason = "Manual merge required" if manual else "signed Actions handoff"
        assert reason in row["reason"]


@pytest.mark.parametrize("change", [None, "tree", "parents", "sha", "open"])
def test_worker_observes_exact_merge_without_attribution(worker, monkeypatch, change):
    landed = "4" * 40
    merge = dict(
        sha=landed, tree=dict(sha=TREE), parents=[dict(sha=BASE), dict(sha=HEAD)]
    )
    worker.api.pr.update(merged=True, state="closed", merge_commit_sha=landed)
    worker.api.pr["base"]["sha"] = landed
    if change == "tree":
        merge["tree"]["sha"] = HEAD
    if change == "parents":
        merge["parents"].reverse()
    if change == "sha":
        merge["sha"] = HEAD
    if change == "open":
        worker.api.pr["state"] = "open"

    def read(path, *, host):
        return {
            f"repos/{REPO}/pulls/12": worker.api.pr,
            f"repos/{REPO}/git/commits/{HEAD}": worker.api.commit,
            f"repos/{REPO}/git/commits/{landed}": merge,
        }[path]

    monkeypatch.setattr(github, "api", read)
    key = ["github.com", 99, 81]
    with closing(sqlite3.connect(worker.out / "tasks.sqlite3")) as db:
        delivery._integrate(db, worker.out, None, worker.path, worker.p, key)
        row = delivery.status(db, key)
        if change:
            assert row["phase"] == "held" and row["merged"] is None
            return
        assert row["phase"] == "merged" and row["merged"] == landed
        assert "not attributed" in row["reason"]
        monkeypatch.setattr(github, "api", lambda *a, **kw: pytest.fail("terminal"))
        delivery._integrate(db, worker.out, None, worker.path, worker.p, key)
