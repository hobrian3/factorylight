"""Exercise the foreground maintenance poll against persistent private state."""

import json
from types import SimpleNamespace

import pytest
from test_maintenance import commit, configure, grant

from software_factory import observations
from software_factory.maintenance import schedule
from software_factory.workspace import revision


@pytest.fixture
def watcher(repo, monkeypatch, factory):
    p = grant()
    p.execute = False
    p.checkout = observations.repository_id(repo)
    p.maintenance_sha256 = configure(repo)
    state = SimpleNamespace(
        now=1700000000, head=revision(repo), ids=["existing"], scans=[]
    )

    def api(endpoint, payload, host):
        assert endpoint == "graphql" and host == p.host
        assert payload["variables"]["branch"] == p.base
        return {
            "data": {
                "repository": {
                    "databaseId": p.repository_id,
                    "defaultBranchRef": {"name": p.base, "target": {"oid": state.head}},
                    "pullRequests": {
                        "totalCount": len(state.ids),
                        "nodes": [
                            {"id": key, "merged": True, "baseRefName": p.base}
                            for key in state.ids
                        ],
                        "pageInfo": {"hasNextPage": False},
                    },
                }
            }
        }

    tick = schedule.tick

    def timed_tick(db, policy, read, scan):
        def record(sha):
            state.scans.append(sha)
            return scan(sha)

        return tick(db, policy, read, record, clock=lambda: state.now)

    monkeypatch.setattr(schedule.github, "api", api)
    monkeypatch.setattr(schedule, "tick", timed_tick)
    state.poll = lambda: schedule.poll(repo, p, state.head)
    state.status = lambda: json.loads(
        factory("maintenance", "status", "--repo", repo, "--json")
    )
    return state


def test_persistent_threshold_and_coalesced_expiry(watcher, repo, factory):
    w = watcher
    assert w.status()["reason"] == ["not_initialized"]
    assert w.poll() == "below_threshold"
    initial = w.status()
    assert initial["pending"] == 0
    assert initial["last_scan"] is initial["next_eligible"] is None
    assert initial["observed_policy"] == initial["checkout_policy"] is not None
    w.ids.extend(map(str, range(19)))
    assert w.poll() == w.poll() == "below_threshold"
    assert w.status()["pending"] == 19 and not w.scans
    w.ids.append("19")
    assert w.poll() == "completed"
    first = w.status()
    assert first["pending"] == 0 and first["last_scan"] == w.now
    assert first["revision"] == w.head and w.scans == [w.head]
    assert first["next_eligible"] == w.now + 7 * 86400
    w.ids.append("20")
    assert w.poll() == "below_threshold"
    assert w.status()["pending"] == 1

    # Each poll reopens the same private database and reacquires the lock.
    w.now = first["next_eligible"] - 1
    w.ids.extend(map(str, range(21, 41)))
    assert w.poll() == "cooldown"
    w.ids.extend(map(str, range(41, 62)))
    assert w.poll() == "cooldown"
    before = w.status()
    assert before["pending"] == 42 and before["last_complete_poll"] == w.now
    assert before["next_eligible"] == first["next_eligible"]
    (repo / "note.md").write_text("New snapshot\n")
    w.head = commit(repo)
    for command in [("assess",), ("release", "v1.0.0")]:
        output = factory(
            "maintenance", *command, "--repo", repo, "--revision", w.head, "--json"
        )
        report = json.loads(output)
        assert report["head"] == w.head and report["status"] == "reported"
        after = w.status()
        assert after["recent_scans"][0]["id"] == report["scan_id"]
        assert {**after, "recent_scans": before["recent_scans"]} == before
    assert w.scans == [first["revision"]]
    w.now += 1
    assert w.poll() == "completed"
    assert w.poll() == "below_threshold"
    final = w.status()
    assert w.scans == [first["revision"], w.head]
    assert final["pending"] == 0 and final["last_scan"] == w.now
    assert final["next_eligible"] == w.now + 7 * 86400
    assert final["latest_automatic"]["head"] == final["revision"] == w.head
    assert [row["kind"] for row in final["recent_scans"]] == [
        "automatic",
        "release",
        "manual",
        "automatic",
    ]


def test_incomplete_history_and_missing_revision_preserve_work(watcher):
    w = watcher
    assert w.poll() == "below_threshold"
    observed = w.now
    w.now += 1
    w.ids.extend(map(str, range(19)))
    w.ids.append("18")
    assert w.poll() == "incomplete_history"
    w.ids[-1] = "19"
    w.ids.remove("existing")
    assert w.poll() == "incomplete_history"
    status = w.status()
    assert status["status"] == "unverified" and status["pending"] == 0
    assert status["last_complete_poll"] == observed and not w.scans
    w.ids.append("existing")
    actual = w.head
    w.head = "a" * 40
    assert w.poll() == "scan_failed"
    failed = w.status()
    assert failed["status"] == "unverified" and failed["pending"] == 20
    assert failed["last_complete_poll"] == w.now and failed["last_scan"] is None
    assert not failed["recent_scans"] and not failed["latest_automatic"]
    w.head = actual
    assert w.poll() == "completed"
    assert w.status()["pending"] == 0


def test_analysis_gap_does_not_consume_batch_or_start_cooldown(watcher, repo):
    w = watcher
    assert w.poll() == "below_threshold"
    w.ids.extend(map(str, range(21)))
    (repo / "bad.py").write_text("def ()")
    w.head = commit(repo)
    assert w.poll() == "scan_failed"
    failed = w.status()
    assert failed["pending"] == 21 and failed["next_eligible"] is None
    assert failed["status"] == "unverified" and not failed["recent_scans"]
    (repo / "bad.py").unlink()
    w.head = commit(repo)
    assert w.poll() == "completed"
    assert w.status()["pending"] == 0
