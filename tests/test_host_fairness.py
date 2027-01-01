"""Persistent PR rotation under sustained arrivals, with synthetic GitHub replies."""

import json
import time
from types import SimpleNamespace

from test_host_manager import HEAD, PATH, HostRemote, cli, poll
from test_host_manager import fleet as fleet

from software_factory import host_github, host_pr, manager
from software_factory import host_registry as store


def test_pending_under_sustained_arrivals(fleet, monkeypatch):
    remote = fleet()
    cli("resume", "--target", remote.target)
    cli("resume")
    cli(
        "schedule",
        "--issues",
        "600",
        "--open-pr",
        "300",
        "--pending-ci",
        "90",
        "--idle",
        "1800",
    )
    origin = now = time.time()
    monkeypatch.setattr(host_pr, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(host_pr, "random", SimpleNamespace(uniform=lambda *_: 0))
    listings = []

    def listing(page, etag):
        listings.append(page)
        return [{"number": n} for n in remote.peers], None

    remote.listing = listing
    calls = 0
    detected = None
    checks = f"commits/{HEAD}/check-runs?filter=all"
    first = remote.routes[checks]["check_runs"][0]
    first.update(status="queued", conclusion=None)
    for i in range(12):
        # Four PRs initially, then one new PR on every subsequent poll.
        for n in range(len(remote.peers) + 1, i + 5):
            peer = remote.peers[n] = HostRemote(n=n, path=PATH)
            check = peer.routes[checks]["check_runs"][0]
            check.update(status="queued", conclusion=None)
        poll(remote)
        with manager.registry() as db:
            row = store.get(db, remote.target)
            assert row["result"] == "complete" and row["due"] == now + 90
            calls += row["requests"]
            decisions = {
                n: json.loads(d)["code"]
                for n, d in db.execute(
                    "SELECT number,decision FROM pr_queue WHERE decision IS NOT NULL"
                )
            }
            if not i:
                assert decisions == {1: "pending"}
                first.update(status="completed", conclusion="failure")
            if decisions[1] == "failed" and detected is None:
                detected = now - origin
            now = row["due"]
    print(
        f"virtual seconds observed {row['finished'] - origin} failure detected {detected} "
        f"requests excluding listings {calls} listings {len(listings)} "
        f"classified {sorted(decisions)}"
    )
    assert listings == [1] * 12 and not remote.writes
    assert detected is not None and detected <= 5 * 90
    assert set(range(1, 7)) <= decisions.keys()


def test_large_pages_restart_and_backoff(fleet, monkeypatch):
    a, b = fleet(), fleet(74)
    pages = []

    def listing(page, etag):
        pages.append(page)
        start = (page - 1) * 100 + 1
        return [{"number": n} for n in range(start, min(start + 100, 1002))], None

    api = SimpleNamespace(list_page=listing)
    with manager.registry() as db:
        assert host_pr._discover(db, store.get(db, a.target), api) == 1
    with manager.registry() as db:
        assert host_pr._discover(db, store.get(db, a.target), api) == 2
        assert host_pr._discover(db, store.get(db, b.target), api) == 1
        assert pages == [1, 2, 1]
        host_pr._backoff(db, store.get(db, a.target), host_github.Error("quota", 600))
    poll(a)
    with manager.registry() as db:
        row = store.get(db, a.target)
        assert row["scans"] == 2 and row["requests"] == 0
        assert row["result"] == "unavailable" and row["due"] >= row["finished"] + 599
        assert host_pr._discover(db, store.get(db, b.target), api) == 2
        selected = [
            host_pr._discover(db, store.get(db, b.target), api) for _ in range(1010)
        ]
        assert set(selected) == set(range(1, 1002))
        assert pages[2:13] == list(range(1, 12))
        monkeypatch.setattr(host_pr, "time", SimpleNamespace(time=lambda: row["due"]))
        a.listing = listing
        assert host_pr._discover(db, row, host_pr._client(db, row)) == 3
        assert pages[-1] == 3


def test_linked_holds_cannot_overtake_revisits(fleet):
    remote = fleet()
    api = SimpleNamespace(list_page=lambda page, tag: ([{"number": 1}], None))
    with manager.registry() as db:
        original = store.get(db, remote.target)
        assert host_pr._discover(db, original, api) == 1
    turns = []
    for n in range(2, 105):
        with manager.registry() as db:
            # The issue worker can retain an old row across concurrent polls.
            host_pr._hold(db, original, n, {}, host_pr.Hold("waiting", "CI"))
            turns.append(host_pr._discover(db, store.get(db, remote.target), api))
    assert 1 in turns[:101]
    assert turns[0] == 1
    assert 2 in turns and 3 in turns


def test_full_pages_cannot_starve_revisits(fleet):
    remote = fleet()

    def listing(page, etag):
        start = (page - 1) * 100 + 1
        return [{"number": n} for n in range(start, start + 100)], None

    api = SimpleNamespace(list_page=listing)
    with manager.registry() as db:
        selected = [
            host_pr._discover(db, store.get(db, remote.target), api) for _ in range(202)
        ]
        assert selected == [*range(1, 201), 1, 201]
        assert db.execute("SELECT count(*) FROM pr_queue").fetchone()[0] == 20200


def test_legacy_turns_and_unchanged_listing(fleet):
    remote = fleet()

    def listing(page, etag):
        assert page == 1
        if etag:
            return None, etag
        return [{"number": 1}, {"number": 2}, {"number": 3}], '"three"'

    api = SimpleNamespace(list_page=listing)
    with manager.registry() as db:
        key = store.get(db, remote.target)["registration"]
        with db:
            db.execute("UPDATE pr_targets SET scans=10 WHERE registration=?", (key,))
            db.executemany(
                "INSERT INTO pr_queue(registration,number,turn) VALUES(?,?,?)",
                [(key, 2, 10), (key, 3, 0)],
            )
        selected = [
            host_pr._discover(db, store.get(db, remote.target), api) for _ in range(4)
        ]
        assert selected == [3, 2, 1, 3]
