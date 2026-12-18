"""Advisory checks. Only the external acceptance suite can establish behavior."""

import ast
from pathlib import Path


def test_path(name):
    path = Path(name)
    return (
        "tests" in path.parts
        or path.match("test_*.py")
        or path.match("*_test.py")
        or path.name in {"tests.py", "conftest.py"}
    )


def flags(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError, ValueError):
        return ["invalid_test_source"]
    warnings = set()
    tests = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name.startswith("test")
    ]
    if not tests:
        warnings.add("no_tests_found")
    for test in tests:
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
