import hashlib
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from test_drafts import OPTIONS, TARGET
from test_drafts import remote as remote
from test_maintenance import commit

from software_factory import issue_delivery, issue_intake
from software_factory import pr_description as pr
from software_factory.execution import drafts

PLAN = dict(
    host="github.com",
    target="sample/project",
    base="main",
    parent="b" * 40,
    candidate="a" * 64,
)
CHANGE = dict(
    audience="queue operators",
    before="Empty queues hid totals.",
    after="They now show zero.",
    why="Operators can distinguish an empty queue from a missing report.",
)
CHECK = dict(
    expected="Zero jobs",
    check="Run factory status on an empty queue",
    source="local",
    result="passed",
    observation="The count was zero.",
    evidence="Empty queue assertion",
)
VERIFY = f"""## How to verify

Creation snapshot for candidate `{PLAN["candidate"]}`. See GitHub checks for the current head.

| Expected behavior | Check or test case | Result and evidence |
| --- | --- | --- |
| Zero jobs | Run factory status on an empty queue | local passed: The count was zero. Evidence: Empty queue assertion |"""
SMALL = (
    """## What changes for users

For queue operators: Empty queues hid totals. They now show zero.

Operators can distinguish an empty queue from a missing report.

"""
    + VERIFY
)


def approve(path, plan=PLAN, **extra):
    values = dict(approved=True, change=CHANGE, checks=[CHECK])
    values.update({k: plan[k] for k in PLAN}, **extra)
    file = path / "pr-description.json"
    file.write_text(json.dumps(values))
    file.chmod(0o600)
    return file


def preview(tmp_path, **kwargs):
    run = SimpleNamespace(path=tmp_path, report=dict(repo=tmp_path))
    approve(tmp_path, **kwargs)
    return pr.describe(run, PLAN, ["PRIVATE"], issue=kwargs.get("issue"))[0]


def test_small_and_linked(tmp_path):
    assert preview(tmp_path) == SMALL
    assert preview(tmp_path, issue=7) == "Closes #7\n\n" + SMALL


def test_refactor(tmp_path):
    assert (
        preview(
            tmp_path,
            change=None,
            internal="One counter replaces two. Queue results stay the same.",
        )
        == "## What changes for users\n\nOne counter replaces two. Queue results stay the same.\n\n"
        + VERIFY
    )


def test_breaking_cli(tmp_path):
    body = preview(
        tmp_path,
        action="Replace the old flag.",
        migration="Use --total instead of --count.",
        risks="Older scripts stop.",
        rollback="Restore the previous binary and flag.",
    )
    assert (
        body
        == SMALL.replace(
            VERIFY,
            "Action required — Replace the old flag.\n\nMigration — Use --total instead of --count.\n\n"
            + VERIFY,
        )
        + "\n\n## Risks and review\n\nOlder scripts stop.\n\nRollback — Restore the previous binary and flag."
    )


def test_architecture_and_partial_checks(tmp_path):
    diagram = "https://github.com/sample/project/blob/" + "a" * 40 + "/docs/queue.png"
    body = preview(
        tmp_path,
        implementation="The reader uses one transaction.",
        links={"Diagram": diagram},
        checks=[
            CHECK,
            {
                **CHECK,
                "source": "simulated",
                "result": "failed",
                "observation": "No count.",
            },
            {**CHECK, "source": "hosted", "head": "b" * 40},
            dict(
                expected="Stable count",
                check="Read twice",
                source="hosted",
                result="pending",
            ),
            dict(
                expected="Readable",
                check="Review layout",
                source="human",
                result="untested",
            ),
        ],
        review="Check reader isolation.",
    )
    assert (
        body
        == SMALL.replace(
            VERIFY,
            f"Implementation — The reader uses one transaction.\n\n[Diagram]({diagram})\n\n"
            + VERIFY,
        )
        + """
| Zero jobs | Run factory status on an empty queue | simulated failed: No count. Evidence: Empty queue assertion |
| Zero jobs | Run factory status on an empty queue | hosted passed on earlier head bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb only: The count was zero. Evidence: Empty queue assertion |
| Stable count | Read twice | hosted pending |
| Readable | Review layout | human untested |

## Risks and review

Check reader isolation."""
    )


@pytest.mark.parametrize(
    "text",
    [
        "Ping @team",
        "See https://example.invalid",
        "See example.org",
        "See [here](x)",
        "Look <!-- hidden -->",
        "Read /tmp/key",
        "Read C:\\private",
        "API key: abc",
        "Closes #3",
        "Resolves this",
        "Output\nPRIVATE",
        "Hidden\u202e",
        "ghp_example",
        "Debug: PRIVATE",
        "INFO: PRIVATE",
        "2026-01-01 PRIVATE",
        "See `ls`",
        "TBD",
        "Traceback (most recent call last)",
    ],
)
def test_reject_private_text(tmp_path, text):
    with pytest.raises(ValueError, match="^Check private") as caught:
        preview(tmp_path, review=text)
    assert text not in str(caught.value)


@pytest.mark.parametrize(
    "bad",
    [
        dict(candidate="other"),
        dict(parent="other"),
        dict(host="other"),
        dict(target="other"),
        dict(approved=False),
        dict(approved=1),
        dict(extra="private"),
        dict(checks=[]),
        dict(change=None),
        dict(links={"Diagram": "https://example.org/x"}),
        dict(checks=[{**CHECK, "evidence": None}]),
        dict(checks=[{**CHECK, "result": "untested"}]),
        dict(checks=[{**CHECK, "source": "hosted"}]),
    ],
)
def test_reject_invalid_facts(tmp_path, bad):
    with pytest.raises(ValueError, match="^Check private"):
        preview(tmp_path, **bad)


def test_only_operator_private_approval(tmp_path):
    run = SimpleNamespace(path=tmp_path, report=dict(repo=tmp_path))
    file = approve(tmp_path)
    file.chmod(0o644)
    with pytest.raises(ValueError, match="^Check private"):
        pr.describe(run, PLAN, [])
    file.chmod(0o600)
    file.symlink_to(file.rename(tmp_path / "other"))
    with pytest.raises(ValueError, match="^Check private"):
        pr.describe(run, PLAN, [])


def test_only_pinned_base_template(repo, tmp_path):
    file = repo / ".github/pull_request_template.md"
    file.parent.mkdir(exist_ok=True)
    file.write_text(
        "## Impact\n## Evidence\n| Goal | Test | Observation |\n## Decisions\n<!--\n## PRIVATE\n-->\n"
    )
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    plan = dict(PLAN, parent=commit(repo))
    file.write_text("## Candidate\n## Private\n## Closes #7\n")
    commit(repo)
    run = SimpleNamespace(path=tmp_path, report=dict(repo=repo))
    approve(tmp_path, plan, template_sha256=digest, review="Check the totals.")
    body, notice = pr.describe(run, plan, [])
    assert not notice
    assert (
        body
        == SMALL.replace("What changes for users", "Impact")
        .replace("How to verify", "Evidence")
        .replace(pr.TABLE, "| Goal | Test | Observation |")
        + "\n\n## Decisions\n\nCheck the totals."
    )
    approve(
        tmp_path, plan, template_sha256=hashlib.sha256(file.read_bytes()).hexdigest()
    )
    with pytest.raises(ValueError, match="^Check private"):
        pr.describe(run, plan, [])


def test_issue_preview_uses_local_route(tmp_path, monkeypatch):
    with closing(sqlite3.connect(":memory:")) as db:
        issue_intake.inbox(db)
        issue_delivery.schema(db)
        db.execute(
            "INSERT INTO intake_targets VALUES('github.com','sample/project',1,'main')"
        )
        db.execute(
            "INSERT INTO issue_deliveries(host,repository,issue,run,base,number) VALUES('github.com',1,50,'abc',?,7)",
            (PLAN["parent"],),
        )
        run = SimpleNamespace(
            path=tmp_path,
            db=db,
            report=dict(repo=tmp_path, run_id="abc", intake=["github.com", 1, 50]),
        )
        monkeypatch.setattr(drafts, "candidate", lambda *_: (dict(PLAN), ["PRIVATE"]))
        monkeypatch.setattr(
            drafts.github, "api", lambda *_: pytest.fail("external call")
        )
        approve(tmp_path, issue=7)
        target = dict(target=PLAN["target"], base="main")
        assert drafts.draft(run, preview=target)["body"] == "Closes #7\n\n" + SMALL
        approve(tmp_path, issue=50)
        with pytest.raises(ValueError, match="^Check private"):
            drafts.draft(run, preview=target)
        with pytest.raises(ValueError, match="destination"):
            drafts.draft(run, preview=dict(target="other/repo", base="main"))


def test_legacy_linked(tmp_path, example):
    (tmp_path / "task.toml").write_bytes((example / "task.toml").read_bytes())
    run = SimpleNamespace(
        path=tmp_path, report=dict(run_id="abc", attempts=[{"output": "PRIVATE"}])
    )
    body, notice = pr.describe(run, PLAN, ["PRIVATE"], issue=7)
    assert notice == pr.MISSING
    assert body == (
        "Closes #7\n\nApproved scope: 1 files. "
        f"{len(pr.Task.load(example / 'task.toml').acceptance_criteria)} requirements. "
        "Independent verification and enforced review passed. Repairs: 0.\n\n"
        "Run abc · Candidate " + PLAN["candidate"]
    )


@pytest.mark.parametrize("issue", [None, 7], ids=["draft", "issue"])
@pytest.mark.parametrize(
    "blocked,expected",
    [
        ("commit", "pending"),
        ("ref", "commit_created"),
        ("pr", "branch_created"),
        ("withdraw", "branch_created"),
        ("replace", "branch_created"),
        ("remove", "branch_created"),
    ],
)
def test_publication_preflight_retry(
    tmp_path, remote, monkeypatch, issue, blocked, expected
):
    plan = dict(
        PLAN, target=TARGET, parent=remote.base, branch="factory/test", tree="c" * 40
    )
    run = SimpleNamespace(path=tmp_path, report=dict(repo=remote.repo))
    receipt = tmp_path / ("issue-publication.json" if issue else "draft.json")
    file = approve(tmp_path, plan, issue=issue)
    writes = []
    pulls = []

    def api(endpoint, payload=None, **kwargs):
        route = endpoint.removeprefix(f"repos/{TARGET}/")
        if payload is not None:
            writes.append(route)
            if route != "git/trees":
                intent = {
                    "git/commits": "commit_uncertain",
                    "git/refs": "ref_uncertain",
                    "pulls": "pr_uncertain",
                }[route]
                assert json.loads(receipt.read_text())["status"] == intent
        if route == "git/trees":
            return {"sha": plan["tree"]}
        if route.startswith("pulls?"):
            return pulls
        if route == "pulls":
            assert payload["draft"] is (issue is None)
            assert payload["body"] == ("Closes #7\n\n" if issue else "") + SMALL
            pulls.append(
                dict(
                    number=1,
                    draft=payload["draft"],
                    body=payload["body"],
                    head=dict(
                        sha=remote.commit,
                        ref=plan["branch"],
                        repo=dict(full_name=TARGET),
                    ),
                    base=dict(ref="main", sha=remote.base),
                )
            )
            raise OSError("lost response")
        result = remote(endpoint, payload, **kwargs)
        if route == "git/ref/heads/" + plan["branch"]:
            if blocked == "withdraw":
                approve(tmp_path, plan, issue=issue, approved=False)
            elif blocked == "replace":
                approve(tmp_path, plan, issue=issue, review="New facts.")
            elif blocked == "remove":
                file.unlink()
        return result

    def authorize():
        if blocked == {1: "commit", 2: "ref", 3: "pr"}.get(len(writes)):
            raise ValueError("approval pending")

    def send():
        state = json.loads(receipt.read_text())
        body = None
        if state["status"] != "pr_uncertain":
            body, _ = pr.describe(run, plan, [], issue=issue)
        drafts.submit(
            receipt,
            plan,
            [],
            state,
            authorize=authorize,
            issue_body=(body or "Closes #7") if issue else None,
            draft_body=None if issue else body,
        )

    monkeypatch.setattr(drafts.github, "api", api)
    receipt.write_text(json.dumps(dict(plan=plan, status="pending")))
    with pytest.raises(ValueError, match="approval pending|pr-description.json"):
        send()
    assert json.loads(receipt.read_text())["status"] == expected
    assert not pulls
    blocked = "restored"
    approve(tmp_path, plan, issue=issue)
    with pytest.raises(OSError, match="lost response"):
        send()
    assert json.loads(receipt.read_text())["status"] == "pr_uncertain"
    pulls[0]["body"] = "Human edit"
    approve(tmp_path, plan, issue=issue, approved=False)
    send()
    assert json.loads(receipt.read_text())["status"] == "submitted"
    assert pulls[0]["body"] == "Human edit"
    assert writes == ["git/trees"] * (2 if expected == "pending" else 1) + [
        "git/commits",
        "git/refs",
        "pulls",
    ]


def test_cli_preview_and_reconcile(factory, remote, monkeypatch, tmp_path):
    monkeypatch.setattr(drafts.updates, "offline", lambda: True)
    key = factory(*remote.args, *OPTIONS).split()[1]
    before = list(remote.calls)
    plan = json.loads(factory("draft", key))
    assert (
        plan["body"]
        == "Deterministic verification and enforced review passed. Human review required."
    )
    assert plan["description_notice"] == pr.MISSING
    file = approve(tmp_path / "state" / key, plan)
    after = json.loads(factory("draft", key))
    assert after["body"] == SMALL.replace(PLAN["candidate"], plan["candidate"])
    assert not after["description_notice"]
    assert remote.calls == before
    monkeypatch.setattr(drafts.updates, "offline", lambda: False)
    remote.fail = "pulls"
    factory("draft", key, "--submit", code=2)
    payload = remote.calls[-1][1]
    assert payload["draft"] is True and payload["body"] == after["body"]
    assert "PRIVATE" not in str(payload)
    file.unlink()
    saved = remote.prs[plan["branch"]]
    saved["body"] = "Human edit"
    start = len(remote.calls)
    assert json.loads(factory("draft", key, "--submit"))["status"] == "submitted"
    assert saved["body"] == "Human edit"
    assert not any(data for _, data in remote.calls[start:])
