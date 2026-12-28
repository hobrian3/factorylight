"""Advisory checks. Only the external acceptance suite can establish behavior."""

import ast
from collections import Counter
from pathlib import Path


def test_path(name):
    path = Path(name)
    return (
        "tests" in path.parts
        or path.match("test_*.py")
        or path.match("*_test.py")
        or path.name in {"tests.py", "conftest.py"}
    )


def _tests(tree):
    scopes = [("", tree)]
    while scopes:
        scope, parent = scopes.pop()
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, ast.ClassDef):
                scopes.append((scope + child.name + ".", child))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if child.name.startswith("test"):
                    yield scope + child.name, child
            else:
                scopes.append((scope, child))


def _nodes(test):
    # A nested definition is not part of the enclosing test's assertion scope.
    pending = list(ast.iter_child_nodes(test))
    while pending:
        node = pending.pop()
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node
            pending.extend(ast.iter_child_nodes(node))


def _assertions(tree):
    """Compare expressions within each test, ignoring layout and failure messages."""
    return Counter(
        (name, ast.dump(node.test))
        for name, test in _tests(tree)
        for node in _nodes(test)
        if isinstance(node, ast.Assert)
    )


def _exit_check(expr):
    if not isinstance(expr, ast.Compare) or len(expr.ops) != 1:
        return False
    left, right = expr.left, expr.comparators[0]
    if isinstance(left, ast.Constant):
        left, right = right, left
    return (
        isinstance(left, ast.Attribute)
        and left.attr in {"returncode", "exit_code"}
        and isinstance(right, ast.Constant)
        and type(right.value) is int
    )


def flags(source, *, integrity=False, baseline=None):
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError):
        return ["invalid_test_source"]
    warnings = set()
    tests = list(_tests(tree))
    if baseline is not None:
        try:
            if isinstance(baseline, bytes):
                baseline = baseline.decode("utf-8")
            original = ast.parse(baseline)
            if len(tests) < len(list(_tests(original))):
                warnings.add("removed_tests")
            if _assertions(original) - _assertions(tree):
                warnings.add("assertion_removed_or_changed")
        except (SyntaxError, RecursionError, ValueError):
            warnings.add("assertion_comparison_unavailable")
    if not tests:
        warnings.add("no_tests_found")
    seen = set()
    for _, test in tests:
        nodes = list(_nodes(test))
        assertions = [n.test for n in nodes if isinstance(n, ast.Assert)]
        if integrity:
            if assertions and all(
                isinstance(x, ast.Compare)
                and isinstance(x.left, ast.Call)
                and isinstance(x.left.func, ast.Name)
                and x.left.func.id == "len"
                for x in assertions
            ):
                warnings.add("length_only_check_payload_and_order")
            for expr in assertions:
                key = ast.dump(expr)
                if key in seen:
                    warnings.add("repeated_assertion")
                seen.add(key)
        meaningful = False
        exit_check = False
        for node in nodes:
            if isinstance(node, ast.Assert):
                expr = node.test
                if _exit_check(expr):
                    exit_check = True
                    continue
                if (
                    isinstance(expr, ast.BoolOp)
                    and isinstance(expr.op, ast.Or)
                    and any(
                        isinstance(x, ast.Constant) and x.value is True
                        for x in expr.values
                    )
                ):
                    continue
                if (
                    isinstance(expr, ast.Compare)
                    and len(expr.ops) == 1
                    and not (
                        isinstance(expr.left, ast.Call)
                        and isinstance(expr.ops[0], (ast.NotEq, ast.IsNot))
                    )
                    and ast.dump(expr.left) == ast.dump(expr.comparators[0])
                ):
                    continue
                meaningful |= any(
                    isinstance(part, (ast.Name, ast.Call, ast.Attribute))
                    for part in ast.walk(expr)
                )
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if integrity and name in ("sleep", "wait"):
                    warnings.add("check_wait")
                if name.startswith("assert") or name == "raises":
                    meaningful = True
                if name in {
                    "patch",
                    "setattr",
                    "Mock",
                    "MagicMock",
                    "create_autospec",
                    "mock_open",
                    "AsyncMock",
                }:
                    warnings.add("check_mocked_behavior")
                if name in {"skip", "skipif", "xfail"}:
                    warnings.add("skipped_verification")
        if not meaningful:
            warnings.add(
                "exit_only_check_behavior" if exit_check else "no_meaningful_assertion"
            )
    return sorted(warnings)


def verification_findings(baseline, candidate) -> list[str]:
    """Summarize recorded observations, never diagnostic text or case identities."""
    findings = set()
    static = {"removed_tests", "assertion_removed_or_changed", "skipped_verification"}
    for issues in candidate.get("test_quality_flags", {}).values():
        findings.update(static.intersection(issues))
        if {
            "no_meaningful_assertion",
            "exit_only_check_behavior",
            "length_only_check_payload_and_order",
        }.intersection(issues):
            findings.add("weak_assertion")

    affected = candidate.get("test_integrity", {}).get("affected", {})
    if affected.get("missing"):
        findings.add("previously_passing_test_missing")
    if affected.get("skipped") or affected.get("teardown_skipped"):
        findings.add("skipped_checks")
    observed = candidate.get("pytest", {})
    if observed.get("reason") == "inconsistent_report":
        # The parser rejects malformed phases and conflicting exit codes alike.
        findings.add("inconsistent_pytest_report")
    if observed.get("exit_code") == 5:
        findings.add("empty_test_run")
    if observed.get("status") == "complete" and "cases" in observed:
        cases = observed["cases"]
        counts = Counter(cases.values())
        if not cases:
            findings.add("empty_test_run")
        failures = {"failed", "strict_xpass", "setup_failed", "teardown_failed"}
        if ("counts" in observed and counts != observed["counts"]) or (
            observed.get("exit_code") == 0 and failures.intersection(cases.values())
        ):
            findings.add("contradictory_evidence")
        if counts["skipped"] or counts["teardown_skipped"]:
            findings.add("skipped_checks")
        previous = (baseline or {}).get("pytest", {})
        if (
            previous.get("status") == "complete"
            and previous.get("runtime_sha256")
            and previous["runtime_sha256"] == observed.get("runtime_sha256")
            and any(
                status == "passed" and key not in cases
                for key, status in previous.get("cases", {}).items()
            )
        ):
            findings.add("previously_passing_test_missing")

    passed = candidate.get("status") == "passed"
    if passed and candidate.get("exit_code", 0) != 0:
        findings.add("contradictory_evidence")
    acceptance = candidate.get("acceptance", candidate)
    status = acceptance.get("status")
    if passed and status in ("failed", "timeout"):
        findings.add("contradictory_evidence")
    counts = acceptance.get("checks")
    if counts is not None:
        if counts.get("skipped"):
            findings.add("skipped_checks")
        if not any(counts.values()) and status in ("passed", "failed"):
            findings.add("empty_test_run")
        if status == "passed" and counts.get("failed"):
            findings.add("contradictory_evidence")

    for check in candidate.get("project_checks", []):
        status = check.get("status")
        if status == "skipped":
            findings.add("skipped_checks")
        required = check.get("required", True)
        if passed and required and status in ("failed", "timeout", "skipped"):
            findings.add("contradictory_evidence")
        if status == "passed" and check.get("exit_code", 0) != 0:
            findings.add("contradictory_evidence")
        details = check.get("checks", {})
        if check.get("name") == "data":
            total = details.get("total")
            successes = details.get("passed")
            if total == 0:
                findings.add("empty_test_run")
            if (
                total is not None
                and successes is not None
                and (successes > total or status == "passed" and successes != total)
            ):
                findings.add("contradictory_evidence")
            if "cases" not in details:
                continue
            details = details["cases"]
            if total == len(details) and successes is not None:
                if successes != sum(v == "passed" for v in details.values()):
                    findings.add("contradictory_evidence")
        elif check.get("name") != "browser":
            continue
        elif "checks" in check and not details and status in ("passed", "failed"):
            findings.add("empty_test_run")
        if "skipped" in details.values():
            findings.add("skipped_checks")
        if status == "passed" and any(value != "passed" for value in details.values()):
            findings.add("contradictory_evidence")
    return sorted(findings)
