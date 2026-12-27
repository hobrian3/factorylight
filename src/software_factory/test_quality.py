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
    if baseline is not None:
        try:
            if isinstance(baseline, bytes):
                baseline = baseline.decode("utf-8")
            if _assertions(ast.parse(baseline)) - _assertions(tree):
                warnings.add("assertion_removed_or_changed")
        except (SyntaxError, RecursionError, ValueError):
            warnings.add("assertion_comparison_unavailable")
    tests = list(_tests(tree))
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
