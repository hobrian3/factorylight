import json
import sqlite3
from contextlib import closing

import pytest

from software_factory import artifacts, issue_delivery, issue_intake, maintenance
from software_factory.manager_status import snapshot


def test_missing_and_invalid_state(tmp_path):
    state = tmp_path / "private"
    assert snapshot(state) == {"status": "missing"}
    assert not state.exists()
    state.mkdir()
    path = state / "tasks.sqlite3"
    path.write_text("private text")
    assert snapshot(state) == {"status": "unavailable"}
    assert path.read_text() == "private text"
    path.unlink()
    path.symlink_to(tmp_path / "outside")
    assert snapshot(state) == {"status": "unavailable"}


def test_read_only_minimal_schema(tmp_path):
    state = tmp_path / "state?#%"
    state.mkdir()
    path = state / "tasks.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE tasks(id TEXT,status TEXT,report TEXT)")
    before = path.read_bytes(), path.stat().st_mtime_ns
    result = snapshot(state)
    assert result["status"] == "ok"
    assert (
        result["maintenance"] == result["issue_counts"] == result["status_counts"] == {}
    )
    assert result["usage"]["cost_usd"] is None
    assert result["usage_samples"]["input_tokens"] == 0
    assert list(state.iterdir()) == [path]
    assert before == (path.read_bytes(), path.stat().st_mtime_ns)


def test_only_safe_details_and_measured_usage(tmp_path):
    secret = "private text"
    with closing(artifacts.connect(tmp_path)) as db, db:
        for i, status in enumerate(
            ("passed", "failed", "blocked", "running", "verifying", "queued", secret)
        ):
            report = dict(
                error=secret, attempts=[{"output": secret}], failure_class=secret
            )
            if i == 0:
                report.update(
                    finished="2026-12-30T00:00:00+00:00",
                    agent_calls=[
                        {
                            "usage": {
                                "input_tokens": 10,
                                "cost_usd": 0.25,
                                "key": secret,
                            }
                        },
                        {"usage": None},
                    ],
                )
            if i == 1:
                report.update(
                    finished=secret,
                    failure_class="terminal",
                    agent_calls=[{"usage": {"input_tokens": 4, "output_tokens": True}}],
                )
            db.execute(
                "INSERT INTO tasks VALUES(?,?,?)",
                (secret if i == 3 else f"{i:032x}", status, json.dumps(report)),
            )
        issue_intake.inbox(db)
        issue_delivery.schema(db)
        maintenance.schema(db)
        db.executemany(
            "INSERT INTO intake_requests VALUES('host', 1, ?, ?, NULL, ?, ?, ?)",
            [(i, i, secret, secret, i != 3) for i in (1, 2, 3)],
        )
        db.execute(
            "INSERT INTO issue_deliveries(host,repository,issue,number,phase,reason) VALUES('host',1,1,1,'queued',?)",
            (secret,),
        )
        db.execute(
            "INSERT INTO issue_deliveries(host,repository,issue,number,phase) VALUES('host',1,4,4,?)",
            (secret,),
        )
        db.execute(
            "INSERT INTO cleanup_findings VALUES('owner','1','cause',?,'observed')",
            (secret,),
        )
        db.execute("INSERT INTO maintenance_merges VALUES('owner','1',0)")
        db.execute(
            "INSERT INTO maintenance_schedule(owner,last_scan,reason) VALUES('owner',123,?)",
            (secret,),
        )
    result = snapshot(tmp_path)
    assert secret not in json.dumps(result, allow_nan=False)
    assert result["status_counts"]["unknown"] == 1
    assert [j["status"] for j in result["active_jobs"]] == ["verifying", "running"]
    assert result["active_jobs"][1]["run_id"] is None
    assert result["queued_jobs"] == [
        {"run_id": f"{5:032x}", "status": "queued", "attempts": 1}
    ]
    assert result["recent_outcomes"][0]["status"] == "passed"
    assert [j["status"] for j in result["failures"]] == ["blocked", "failed"]
    assert result["failures"][1]["failure_class"] == "terminal"
    assert result["issue_counts"] == {"queued": 1, "eligible": 1, "unknown": 1}
    assert {i["number"] for i in result["issues"]} == {1, 2, 4}
    assert result["usage"]["input_tokens"] == 14
    assert result["usage_samples"]["input_tokens"] == 2
    assert result["usage"]["output_tokens"] is None
    assert result["usage"]["cost_usd"] == 0.25
    assert result["maintenance"] == dict(
        open_findings=1, active_requests=0, pending_merges=1, reports=0, last_scan=123
    )


def test_counts_include_jobs_outside_detail_limit(tmp_path):
    with closing(artifacts.connect(tmp_path)) as db, db:
        db.executemany(
            "INSERT INTO tasks VALUES(?,'failed','{}')",
            [(f"{i:032x}",) for i in range(11)],
        )
    result = snapshot(tmp_path)
    assert result["status_counts"] == {"failed": 11}
    assert len(result["failures"]) == len(result["recent_outcomes"]) == 10


@pytest.mark.parametrize("raw", ["private text", "[]", "{}"])
def test_invalid_report_or_wal_fails_closed(tmp_path, raw):
    with closing(artifacts.connect(tmp_path)) as db, db:
        if raw == "{}":
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO tasks VALUES('id','queued',?)", (raw,))
    assert snapshot(tmp_path) == {"status": "unavailable"}
    assert list(tmp_path.iterdir()) == [tmp_path / "tasks.sqlite3"]
