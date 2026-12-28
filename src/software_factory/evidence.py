"""Operator-controlled, offline assessments. Never update a delivery or its manifest."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import tomllib
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import typer

from .artifacts import Run, connect, now, outcome_fields
from .evidence_rules import Evidence, Policy, Receipt, evaluate, strict_json
from .evidence_source import private, read, source
from .observations import home


class EvidenceGroup(typer.core.TyperGroup):
    """Keep subcommand usage errors machine-readable without echoing inputs."""

    def invoke(self, ctx):
        machine = "--json" in ctx.args
        try:
            return super().invoke(ctx)
        except Exception as exc:
            if (
                not machine
                or getattr(exc, "exit_code", None) != 2
                or isinstance(exc, typer.Exit)
            ):
                raise
            typer.echo(json.dumps(dict(decision="BLOCKED", reason="invalid_arguments")))
            raise typer.Exit(2) from None


app = typer.Typer(
    cls=EvidenceGroup,
    help="Assess external observations without changing delivery rights.",
)
VERSION = 1
EXITS = {"PASS": 0, "FAIL": 1, "BLOCKED": 2, "INCONCLUSIVE": 3}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


class Blocked(ValueError):
    """Only fixed reason codes, never validation input or filesystem diagnostics."""


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def producer_key(folder, receipt, raw):
    """Verify the receipt, including its exact evidence hash and source binding."""
    if receipt.simulated or not receipt.artifact_sha256:
        return None
    key_id = digest(receipt.producer.encode())
    key = read(folder / f"producer-{key_id}.pub", protected=True, limit=4096)
    match = re.fullmatch(rb"ssh-ed25519 ([A-Za-z0-9+/=]+)(?: [^\r\n]*)?\r?\n?", key)
    require(match, "invalid_producer_key")
    signature = read(
        folder / f"{receipt.receipt_id}.json.sig", protected=True, limit=16384
    )
    # Never pass an operator-supplied principal pattern or an input path to OpenSSH.
    with TemporaryDirectory(dir=folder) as temp:
        signers = Path(temp) / "signers"
        sig = Path(temp) / "signature"
        signers.write_bytes(b"producer ssh-ed25519 " + match[1] + b"\n")
        sig.write_bytes(signature)
        try:
            subprocess.run(
                [
                    "ssh-keygen",
                    "-Y",
                    "verify",
                    "-f",
                    signers,
                    "-I",
                    "producer",
                    "-n",
                    "software-factory-evidence-v1",
                    "-s",
                    sig,
                ],
                input=raw,
                env={"PATH": os.defpath},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise Blocked("producer_not_verified") from exc
    return digest(match[1])


def inputs(folder, policy, stage, receipt_id, path, fixture):
    require(NAME.fullmatch(receipt_id) and NAME.fullmatch(stage), "invalid_identifier")
    require(policy.absolute().parent == folder, "unprotected_policy")
    raw = read(folder / f"{receipt_id}.json", protected=True, limit=16384)
    receipt = Receipt.model_validate(strict_json(raw))
    require(receipt.receipt_id == receipt_id, "receipt_mismatch")
    require(receipt.stage == stage, "stage_mismatch")
    require(receipt.simulated == fixture, "wrong_namespace")
    rules = read(policy, protected=True)
    data = read(path)
    require(digest(rules) == receipt.policy_sha256, "policy_mismatch")
    require(digest(data) == receipt.evidence_sha256, "evidence_mismatch")
    return (
        Policy.model_validate(tomllib.loads(rules.decode())),
        receipt,
        Evidence.model_validate(strict_json(data)),
        digest(raw),
        producer_key(folder, receipt, raw),
    )


def verified_source(folder, db, run_id):
    require(re.fullmatch("[0-9a-f]{32}", run_id), "invalid_run_id")
    try:
        run = Run.load(folder.parent, db, run_id)
        require(run.report["run_id"] == run_id, "run_mismatch")
        if repo := run.report.get("repo"):
            require(
                not folder.parent.is_relative_to(Path(repo).resolve()), "unsafe_state"
            )
        local = source(run)
    except (KeyError, ValueError, OSError, TypeError, IndexError, RuntimeError) as exc:
        raise Blocked("invalid_source_run") from exc
    return run, local


def assess(folder, db, run_id, policy, stage, receipt_id, path, fixture):
    run, local = verified_source(folder, db, run_id)
    rules, receipt, evidence, fingerprint, signer = inputs(
        folder, policy, stage, receipt_id, path, fixture
    )
    require(receipt.run_id == run_id, "run_mismatch")
    for field in (
        "run_id",
        "repository_id",
        "attempt",
        "manifest_sha256",
        "candidate_sha256",
    ):
        require(local[field] == getattr(receipt, field), field + "_mismatch")
    require(fixture or local["execution_type"] != "scripted", "fixture_required")
    require(NAME.fullmatch(receipt.target), "invalid_target")
    pointer = folder / f"current-{receipt.target}={stage}.sha256"
    # Serialize the import and decision. Never emit a pass before the commit.
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT status, report FROM tasks WHERE id=?", (run_id,)
        ).fetchone()
        require(
            current
            and current[0] == "passed"
            and strict_json(current[1].encode()) == run.report,
            "source_changed",
        )
        db.execute("""CREATE TABLE IF NOT EXISTS evidence_imports (
            namespace TEXT, receipt_id TEXT, digest TEXT, PRIMARY KEY(namespace,receipt_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS evidence_decisions (
            namespace TEXT, id TEXT PRIMARY KEY, payload TEXT NOT NULL)""")
        key = (folder.name, receipt_id)
        db.execute(
            "INSERT OR IGNORE INTO evidence_imports VALUES (?,?,?)", (*key, fingerprint)
        )
        imported = db.execute(
            "SELECT digest FROM evidence_imports WHERE namespace=? AND receipt_id=?",
            key,
        ).fetchone()
        require(imported == (fingerprint,), "receipt_conflict")
        require(
            read(pointer, protected=True, limit=65).strip() == fingerprint.encode(),
            "not_current",
        )
        clock = now()
        try:
            result = evaluate(rules, receipt, evidence, datetime.fromisoformat(clock))
        except ValueError as exc:
            raise Blocked(str(exc)) from exc
        record = dict(
            evaluator_version=VERSION,
            evaluated_at=clock,
            nonce=uuid4().hex,
            simulated=fixture,
            local=local,
            receipt_sha256=fingerprint,
            producer_key_sha256=signer,
            policy=rules.model_dump(),
            receipt=receipt.model_dump(exclude_unset=True),
            evidence=evidence.model_dump(),
            **result,
        )
        payload = json.dumps(record, sort_keys=True, allow_nan=False)
        decision_id = digest(payload.encode())
        db.execute(
            "INSERT INTO evidence_decisions VALUES (?,?,?)",
            (folder.name, decision_id, payload),
        )
    return dict(record, decision_id=decision_id, historical=False)


def history(folder, db, decision_id, replay):
    require(re.fullmatch("[0-9a-f]{64}", decision_id), "invalid_decision_id")
    require(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_decisions'"
        ).fetchone(),
        "unknown_decision",
    )
    row = db.execute(
        "SELECT payload FROM evidence_decisions WHERE namespace=? AND id=?",
        (folder.name, decision_id),
    ).fetchone()
    require(row, "unknown_decision")
    data = row[0].encode()
    require(digest(data) == decision_id, "decision_changed")
    record = strict_json(data)
    require(record["evaluator_version"] == VERSION, "unsupported_evaluator")
    require(
        record["simulated"] == (folder.name == "evidence-fixtures"), "wrong_namespace"
    )
    if replay:
        result = evaluate(
            Policy.model_validate(record["policy"]),
            Receipt.model_validate(record["receipt"]),
            Evidence.model_validate(record["evidence"]),
            datetime.fromisoformat(record["evaluated_at"]),
        )
        require(all(record[k] == v for k, v in result.items()), "replay_mismatch")
        record["matches"] = True
    return dict(record, decision_id=decision_id, historical=True)


def current_receipt(folder, db, decision_id, run_id, local, policy_sha256):
    """Validate stored provenance again, independently of the historical verdict."""
    record = history(folder, db, decision_id, True)
    receipt = Receipt.model_validate(record["receipt"])
    require(
        record["local"] == local and receipt.run_id == run_id,
        "source_mismatch",
    )
    require(receipt.policy_sha256 == policy_sha256, "policy_mismatch")
    raw = read(folder / f"{receipt.receipt_id}.json", protected=True, limit=16384)
    require(digest(raw) == record["receipt_sha256"], "receipt_mismatch")
    require(
        producer_key(folder, receipt, raw) == record.get("producer_key_sha256"),
        "signer_changed",
    )
    return record, receipt


def current_result(folder, rules, record, receipt, clock):
    pointer = folder / f"current-{rules.target}={receipt.stage}.sha256"
    require(
        read(pointer, protected=True, limit=65).strip()
        == record["receipt_sha256"].encode(),
        "not_current",
    )
    return evaluate(rules, receipt, Evidence.model_validate(record["evidence"]), clock)


def readiness_report(folder, db, run_id, policy, decisions, fixture):
    require(0 < len(decisions) <= 64, "invalid_decision_count")
    require(policy.absolute().parent == folder, "unprotected_policy")
    raw_policy = read(policy, protected=True)
    rules = Policy.model_validate(tomllib.loads(raw_policy.decode()))
    require(
        fixture or any(s.scope != "candidate" for s in rules.stages), "no_build_stage"
    )
    run, local = verified_source(folder, db, run_id)
    require(fixture or local["execution_type"] != "scripted", "fixture_required")
    records = {}
    builds = set()
    for decision_id in decisions:
        record, receipt = current_receipt(
            folder, db, decision_id, run_id, local, digest(raw_policy)
        )
        require(receipt.stage not in records, "duplicate_stage")
        if receipt.artifact_sha256:
            builds.add((receipt.artifact_sha256, receipt.build_ref))
        records[receipt.stage] = (record, receipt)
    require(len(builds) <= 1, "build_mismatch")
    require(read(policy, protected=True) == raw_policy, "policy_changed")
    require(
        db.execute("SELECT status, report FROM tasks WHERE id=?", (run_id,)).fetchone()
        == ("passed", run._saved),
        "source_changed",
    )
    clock = datetime.fromisoformat(now())
    stages = []
    for stage in rules.stages:
        if stage.id not in records:
            stages.append(
                dict(stage=stage.id, decision="INCONCLUSIVE", reason="missing_stage")
            )
            continue
        record, receipt = records[stage.id]
        result = current_result(folder, rules, record, receipt, clock)
        stages.append(
            dict(
                stage=stage.id,
                decision_id=record["decision_id"],
                decision=result["decision"],
            )
        )
    outcomes = {stage["decision"] for stage in stages}
    decision = next(
        status for status in ("FAIL", "INCONCLUSIVE", "PASS") if status in outcomes
    )
    return dict(
        decision=decision,
        stages=stages,
        local=local,
        policy_sha256=digest(raw_policy),
        target=rules.target,
        evaluated_at=clock.isoformat(),
        historical=False,
        simulated=fixture,
    )


def classify_run(run):
    """Describe retained evidence only. Do not change the saved verdict or its inputs."""
    from .execution.review_policy import validate_review
    from .replay import read_checked, recorded_manifest

    manifest = recorded_manifest(run)
    environment = manifest["environment"]
    original = manifest["original"]
    report = run.report
    number = len(report["attempts"])
    attempt = report["attempts"][-1]
    artifacts = manifest["artifacts"]
    candidate = manifest["candidate_sha256"]
    patch = artifacts["change.patch"]
    name = f"attempts/{number:03d}/verification.json"
    if name not in artifacts:
        raise ValueError("Missing final candidate verification")
    saved = json.loads(read_checked(run.path / name, artifacts[name]))
    # Local verification records the tree digest only in the manifest. Delivery
    # histories without candidate identities remain readable via plain inspect.
    local = report.get("execution_type") == "verification"
    if (
        manifest["run_id"] != run.path.name
        or not re.fullmatch(r"[0-9a-f]{32}", manifest["run_id"])
        or not isinstance(candidate, str)
        or not re.fullmatch(r"[0-9a-f]{64}", candidate)
        or manifest["base_commit"] != report["base_commit"]
        or manifest["repo"] != report["repo"]
        or any(
            type(value) is not int or value != number
            for value in (
                manifest["attempt"],
                report.get("patch_attempt"),
                attempt["number"],
                saved["number"],
            )
        )
        or patch != artifacts[f"attempts/{number:03d}/change.patch"]
        or any(item["patch_sha256"] != patch for item in (report, attempt, saved))
        or any(outcome_fields(item) != original for item in (attempt, saved))
        or any(
            item.get("candidate_sha256") != candidate
            for item in (report, attempt, saved)
            if not local or "candidate_sha256" in item
        )
    ):
        raise ValueError("Verification does not match the recorded candidate")
    rows = [
        dict(
            properties=["deterministic_execution"],
            method="recorded_verification",
            origin=run.report["manifest_sha256"],
            policy=manifest["artifacts"]["verification.toml"],
            verifier=environment["verifier_sha256"],
            version=environment["packages"]["software-factory"],
            status=original["status"],
            limitation="Replay requires compatible inputs. Command success alone does not prove behavior.",
        )
    ]
    if scan := original.get("maintenance"):
        rows.append(
            dict(
                properties=["deterministic_static"],
                method="maintenance",
                origin=scan["repository"],
                policy=scan["policy"],
                version=scan.get("version"),
                status=scan["status"],
                limitation="Only configured static relationships and claims.",
            )
        )
    if cleanup := manifest.get("cleanup"):
        rows.append(
            dict(
                properties=["human_reviewed"],
                method="operator_scope_approval",
                origin=cleanup["approval"]["digest"],
                at=cleanup["approval"]["approved"],
                limitation="Local operator approval of the plan only. Not proof of identity or result review.",
            )
        )
    for review in run.report.get("reviews", []):
        if review.get("standalone") or review.get("attempt") != manifest["attempt"]:
            continue
        if (
            type(review["attempt"]) is not int
            or review.get("run_id") != manifest["run_id"]
            or review.get("candidate_sha256") != candidate
            or report.get("candidate_sha256") != candidate
        ):
            raise ValueError("Review evidence does not match the verified candidate")
        validate_review(run, review, manifest)
        rows.append(
            dict(
                properties=["probabilistic_ai"]
                if review.get("execution_type") == "live"
                else ["scripted"]
                if review.get("execution_type") == "scripted"
                else [],
                method="review",
                origin=review["artifact_sha256"],
                policy=review.get("policy"),
                verifier=review.get("provider"),
                version=review.get("model"),
                at=review.get("started"),
                status=review["status"],
                limitation="Recorded judgment only. No substitution for required checks.",
            )
        )
    return dict(
        candidate_sha256=manifest["candidate_sha256"],
        attempt=manifest["attempt"],
        freshness="historical",
        evidence=rows,
    )


def classify_stage(record):
    receipt = record["receipt"]
    properties = ["deterministic_execution"]
    if any(o["status"] == "measured" for o in record["evidence"]["observations"]):
        properties.append("measured_runtime")
    if not record["simulated"] and record.get("producer_key_sha256"):
        properties.append("authenticated_external")
    return dict(
        properties=properties,
        method="stage_policy",
        origin=receipt["producer"],
        candidate_sha256=receipt["candidate_sha256"],
        policy=receipt["policy_sha256"],
        verifier="evidence",
        version=record["evaluator_version"],
        at=record["evaluated_at"],
        limitation="Reproduce the policy decision at this clock, not the observation or current deployment.",
    )


def checked_database(state):
    require(state.is_absolute() and state.resolve() == state, "unsafe_state")
    private(state.stat())
    database = state / "tasks.sqlite3"
    info = database.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.getuid(),
        "unsafe_database",
    )
    return database


def readonly(state):
    return sqlite3.connect(checked_database(state).as_uri() + "?mode=ro", uri=True)


def command(out, fixture, as_json, action, *args):
    state = out or home()
    folder = state / ("evidence-fixtures" if fixture else "evidence")
    try:
        if action is assess:
            checked_database(state)
            connection = connect(state)
        else:
            connection = readonly(state)
        with closing(connection) as db:
            result = action(folder, db, *args)
        if "receipt" in result:
            result["classification"] = classify_stage(result)
        code = 0 if result["historical"] else EXITS[result["decision"]]
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        sqlite3.Error,
        RuntimeError,
    ) as exc:
        reason = "invalid_input"
        if isinstance(exc, Blocked):
            reason = str(exc)
        elif isinstance(exc, (sqlite3.Error, OSError)):
            reason = (
                "storage_error"
                if isinstance(exc, sqlite3.Error)
                else "input_unavailable"
            )
        result = dict(
            decision="BLOCKED",
            reason=reason,
            simulated=fixture,
            historical=action is history,
        )
        code = 2
    if as_json:
        typer.echo(json.dumps(result))
    else:
        label = ("SIMULATED " if fixture else "") + (
            "HISTORICAL " if result["historical"] else ""
        )
        typer.echo(label + result["decision"] + " " + result.get("decision_id", ""))
        if code == 2:
            typer.echo(
                result["reason"]
                + ": Check the source run, private inputs and current approval."
            )
        elif action is readiness_report:
            for stage in result["stages"]:
                typer.echo(f"{stage['stage']}: {stage['decision']}")
            typer.echo("Report only. No release authorization.")
        else:
            receipt = result["receipt"]
            typer.echo(
                f"Local: {result['local']['status']} | {receipt['target']} / {receipt['stage']} / {receipt['subject_id']}"
            )
            for check in result["checks"]:
                typer.echo(json.dumps(check))
            if result["historical"]:
                typer.echo(
                    "Evaluate again with current inputs. History grants no permission."
                )
            elif code:
                typer.echo(
                    "Resolve failed checks or collect fresh, complete observations and request a new receipt."
                )
    raise typer.Exit(code)


@app.command("evaluate")
def evaluate_command(
    run_id: str,
    policy: Path = typer.Option(...),
    stage: str = typer.Option(...),
    receipt: str = typer.Option(...),
    input: Path = typer.Option(...),
    fixture: bool = False,
    out: Path | None = None,
    json: bool = False,
):
    """Assess one currently approved stage against a passed run."""
    command(
        out,
        fixture,
        json,
        assess,
        run_id,
        policy,
        stage,
        receipt,
        input,
        fixture,
    )


@app.command()
def readiness(
    run_id: str,
    policy: Path = typer.Option(...),
    decision: list[str] = typer.Option(...),
    fixture: bool = False,
    out: Path | None = None,
    json: bool = False,
):
    """Check current stage decisions without granting release rights."""
    command(out, fixture, json, readiness_report, run_id, policy, decision, fixture)


@app.command()
def inspect(
    decision_id: str, fixture: bool = False, out: Path | None = None, json: bool = False
):
    """Read a historical decision without granting a current pass."""
    command(out, fixture, json, history, decision_id, False)


@app.command()
def replay(
    decision_id: str, fixture: bool = False, out: Path | None = None, json: bool = False
):
    """Re-evaluate saved inputs at the historical clock."""
    command(out, fixture, json, history, decision_id, True)
