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


def _assertions(tree):
    """Compare expressions within each test, ignoring layout and failure messages."""
    expressions = Counter()
    scopes = [("", tree)]
    while scopes:
        scope, parent = scopes.pop()
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, ast.ClassDef):
                scopes.append((scope + child.name + ".", child))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if child.name.startswith("test"):
                    expressions.update(
                        (scope + child.name, ast.dump(node.test))
                        for node in ast.walk(child)
                        if isinstance(node, ast.Assert)
                    )
            else:
                scopes.append((scope, child))
    return expressions


def flags(source, *, integrity=False, baseline=None):
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError):
        return ["invalid_test_source"]
    warnings = set()
    if baseline is not None:
        try:
            if isinstance(baseline, bytes):
                baseline = baseline.decode("utf-8")
            if _assertions(ast.parse(baseline)) - _assertions(tree):
                warnings.add("assertion_removed_or_changed")
        except (SyntaxError, RecursionError, ValueError):
            warnings.add("assertion_comparison_unavailable")
    tests = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name.startswith("test")
    ]
    if not tests:
        warnings.add("no_tests_found")
    seen = set()
    for test in tests:
        if integrity:
            assertions = [n.test for n in ast.walk(test) if isinstance(n, ast.Assert)]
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
        for node in ast.walk(test):
            if isinstance(node, ast.Assert):
                expr = node.test
                if (
                    isinstance(expr, ast.Compare)
                    and len(expr.ops) == 1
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
            warnings.add("no_meaningful_assertion")
    return sorted(warnings)
