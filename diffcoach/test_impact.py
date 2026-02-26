"""Recommend exact tests to run based on changed/impacted functions."""

from __future__ import annotations
from dataclasses import dataclass

from codemap.graph_model import CodeGraph
from .blast_radius import BlastRadiusResult


@dataclass
class TestRecommendation:
    """A concrete test to run."""
    test_file: str
    test_id: str       # e.g. "test_foo" or "TestBar::test_baz"
    runner: str        # "pytest" or "unittest" or "go test" etc.
    command: str       # full suggested command
    function_covered: str  # the changed/impacted function this test references


# Patterns that indicate a test file
TEST_FILE_PATTERNS = (
    "test_", "_test.", "tests/", "test/", "_test.c", "_test.py",
    "_test.go", "_test.js", "_test.ts", ".test.", ".spec.",
)


def _is_test_file(path: str) -> bool:
    path_lower = path.lower()
    return any(p in path_lower for p in TEST_FILE_PATTERNS)


def _infer_runner(path: str) -> str:
    if path.endswith(".py"):
        return "pytest"
    if path.endswith((".js", ".ts", ".mjs")):
        return "jest"
    if path.endswith(".go"):
        return "go test"
    return "test"


def recommend_tests(
    graph: CodeGraph,
    blast: BlastRadiusResult,
    max_recommendations: int = 50,
) -> list[TestRecommendation]:
    """
    For each changed/impacted function, find test files that reference it and
    recommend exact test commands (e.g. pytest path/to/file.py::test_foo).
    """
    recommendations: list[TestRecommendation] = []
    seen: set[tuple[str, str]] = set()  # (test_file, test_id)

    # Consider changed + impacted (callers) + impacted callees
    functions_to_cover = list(blast.changed_functions)
    for imp in blast.impacted_functions:
        if imp.name not in {f for f in functions_to_cover}:
            functions_to_cover.append(imp.name)
    for imp in blast.impacted_callees:
        if imp.name not in {f for f in functions_to_cover}:
            functions_to_cover.append(imp.name)

    test_files = [p for p in graph.files if _is_test_file(p)]

    for fn_name in functions_to_cover:
        test_name = f"test_{fn_name}"
        for tf in test_files:
            fnode = graph.files[tf]
            # References to this function
            for ref in fnode.references:
                if ref.name != fn_name:
                    continue
                # This test file references fn_name; find a test function name
                for d in fnode.definitions:
                    if d.kind not in ("function", "method"):
                        continue
                    name = d.name
                    if name == test_name or name.startswith("test_") or (d.kind == "method" and name.startswith("test_")):
                        key = (tf, name)
                        if key in seen:
                            continue
                        seen.add(key)
                        runner = _infer_runner(tf)
                        if runner == "pytest":
                            cmd = f"pytest {tf}::{name}"
                        elif runner == "go test":
                            cmd = f"go test -run {name} ./..."
                        else:
                            cmd = f"{runner} {tf}"
                        recommendations.append(TestRecommendation(
                            test_file=tf,
                            test_id=name,
                            runner=runner,
                            command=cmd,
                            function_covered=fn_name,
                        ))
                        if len(recommendations) >= max_recommendations:
                            return recommendations
                # No specific test function but file references fn_name
                key = (tf, tf)
                if key not in seen:
                    seen.add(key)
                    runner = _infer_runner(tf)
                    cmd = f"pytest {tf}" if runner == "pytest" else f"{runner} {tf}"
                    recommendations.append(TestRecommendation(
                        test_file=tf,
                        test_id="",
                        runner=runner,
                        command=cmd,
                        function_covered=fn_name,
                    ))
                break

            # Also check for test_<name> definition without reference
            for d in fnode.definitions:
                if d.name == test_name and (tf, test_name) not in seen:
                    seen.add((tf, test_name))
                    runner = _infer_runner(tf)
                    cmd = f"pytest {tf}::{test_name}" if runner == "pytest" else f"{runner} {tf}"
                    recommendations.append(TestRecommendation(
                        test_file=tf,
                        test_id=test_name,
                        runner=runner,
                        command=cmd,
                        function_covered=fn_name,
                    ))
                if len(recommendations) >= max_recommendations:
                    return recommendations

    return recommendations
