"""Tests for DiffCoach: diff parser, blast radius, checks, summary, hook."""

from __future__ import annotations
import os
import stat
import tempfile
from pathlib import Path

import pytest

from diffcoach.diff_parser import parse_diff, ChangedFile
from diffcoach.blast_radius import BlastRadiusResult, ImpactedFunction
from diffcoach.checks import (
    CheckResult, DiffQualityIssue, MissingTestWarning,
    CoChangeWarning, check_diff_quality, compute_review_score,
)
from diffcoach.summary import generate_pr_summary
from diffcoach.hook import install_hook, uninstall_hook


SAMPLE_DIFF = """\
diff --git a/src/main.c b/src/main.c
--- a/src/main.c
+++ b/src/main.c
@@ -10,6 +10,8 @@ int main() {
+    printf("hello");
+    // TODO: fix this
diff --git a/src/utils.c b/src/utils.c
new file mode 100644
--- /dev/null
+++ b/src/utils.c
@@ -0,0 +1,5 @@
+int helper() {
+    return 42;
+}
"""


class TestDiffParser:
    def test_parse_diff_files(self):
        files = parse_diff(SAMPLE_DIFF)
        assert len(files) == 2
        assert files[0].path == "src/main.c"
        assert files[0].status == "modified"
        assert files[1].path == "src/utils.c"
        assert files[1].status == "added"

    def test_parse_diff_lines(self):
        files = parse_diff(SAMPLE_DIFF)
        assert files[0].lines_added == 2
        assert files[1].lines_added == 3

    def test_parse_empty(self):
        assert parse_diff("") == []


class TestDiffQuality:
    def test_detects_todo(self):
        issues = check_diff_quality(SAMPLE_DIFF, [])
        todos = [i for i in issues if i.pattern == "todo"]
        assert len(todos) == 1
        assert "TODO" in todos[0].detail

    def test_no_false_positives(self):
        clean = """\
diff --git a/clean.c b/clean.c
--- a/clean.c
+++ b/clean.c
@@ -1,3 +1,4 @@
+int x = 42;
"""
        issues = check_diff_quality(clean, [])
        assert len(issues) == 0


class TestReviewScore:
    def _make_blast(self, n_impacted=0, lines=50):
        return BlastRadiusResult(
            changed_files=[], changed_functions=[],
            impacted_functions=[
                ImpactedFunction(name=f"fn{i}", file="f.c",
                                 distance=1, path=["a"], direction="caller")
                for i in range(n_impacted)
            ],
            impacted_callees=[],
            impacted_files=set(), impacted_modules=set(),
            total_changed_lines=lines,
        )

    def test_perfect_score(self):
        score = compute_review_score(self._make_blast(), [], [], [])
        assert score == 100

    def test_penalties_reduce_score(self):
        score = compute_review_score(
            self._make_blast(n_impacted=25, lines=600),
            [CoChangeWarning("a", "b", 0.8, 5)],
            [MissingTestWarning("fn", "f.c")],
            [DiffQualityIssue("f.c", 1, "todo", "TODO")],
        )
        assert score < 100
        assert score >= 0


class TestSummary:
    def test_summary_contains_sections(self):
        from codemap.loader import load_from_file
        fixture = Path(__file__).parent / "fixtures" / "simple_project.json"
        graph = load_from_file(str(fixture))

        changed = [ChangedFile(path="src/main.c", status="modified",
                               lines_added=10, lines_deleted=2)]
        blast = BlastRadiusResult(
            changed_files=changed,
            changed_functions=["main"],
            impacted_functions=[
                ImpactedFunction("parse_input", "src/parser.c", 1,
                                 ["main", "parse_input"], direction="caller"),
            ],
            impacted_callees=[],
            impacted_files={"src/parser.c"},
            impacted_modules={"Parser"},
            total_changed_lines=12,
        )
        checks = CheckResult(score=85)

        md = generate_pr_summary(graph, changed, blast, checks)
        assert "## Summary" in md
        assert "Changed Files" in md
        assert "Functions Modified" in md
        assert "Impact Analysis" in md
        assert "Review Readiness" in md
        assert "85/100" in md


class TestHook:
    def test_install_and_uninstall(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            git_dir = Path(tmpdir) / ".git" / "hooks"
            git_dir.mkdir(parents=True)

            ok, msg = install_hook(tmpdir)
            assert ok
            hook = git_dir / "pre-push"
            assert hook.exists()
            assert hook.stat().st_mode & stat.S_IEXEC

            content = hook.read_text()
            assert "DiffCoach" in content

            # idempotent
            ok2, msg2 = install_hook(tmpdir)
            assert ok2
            assert "already installed" in msg2

            # uninstall
            ok3, msg3 = uninstall_hook(tmpdir)
            assert ok3
            assert not hook.exists()

    def test_no_git_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ok, msg = install_hook(tmpdir)
            assert not ok
            assert "No .git" in msg

    def test_existing_foreign_hook(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            git_dir = Path(tmpdir) / ".git" / "hooks"
            git_dir.mkdir(parents=True)
            hook = git_dir / "pre-push"
            hook.write_text("#!/bin/sh\necho other hook\n")

            ok, msg = install_hook(tmpdir)
            assert not ok
            assert "already exists" in msg


class TestSecurityCheck:
    """Test security-sensitive change detection."""

    def test_detects_hardcoded_secret(self):
        from diffcoach.checks import check_security
        diff = (
            "diff --git a/config.py b/config.py\n"
            "--- a/config.py\n"
            "+++ b/config.py\n"
            "@@ -1,1 +1,2 @@\n"
            "+API_KEY = 'sk_live_abcdef1234567890'\n"
        )
        warnings = check_security(diff, [])
        assert len(warnings) > 0
        assert any(w.category == "credential" for w in warnings)
        assert any(w.severity == "critical" for w in warnings)

    def test_detects_weak_crypto(self):
        from diffcoach.checks import check_security
        diff = (
            "diff --git a/hash.py b/hash.py\n"
            "--- a/hash.py\n"
            "+++ b/hash.py\n"
            "@@ -1,1 +1,2 @@\n"
            "+digest = md5(data)\n"
        )
        warnings = check_security(diff, [])
        assert len(warnings) > 0
        assert any(w.category == "crypto" for w in warnings)

    def test_detects_unsafe_c_function(self):
        from diffcoach.checks import check_security
        diff = (
            "diff --git a/buf.c b/buf.c\n"
            "--- a/buf.c\n"
            "+++ b/buf.c\n"
            "@@ -1,1 +1,2 @@\n"
            "+    strcpy(dest, src);\n"
        )
        warnings = check_security(diff, [])
        assert len(warnings) > 0
        assert any(w.category == "unsafe" for w in warnings)

    def test_detects_ssl_verify_disabled(self):
        from diffcoach.checks import check_security
        diff = (
            "diff --git a/client.py b/client.py\n"
            "--- a/client.py\n"
            "+++ b/client.py\n"
            "@@ -1,1 +1,2 @@\n"
            "+requests.get(url, verify=False)\n"
        )
        warnings = check_security(diff, [])
        assert len(warnings) > 0
        assert any(w.category == "auth" for w in warnings)

    def test_detects_unsafe_cpp_function(self):
        from diffcoach.checks import check_security
        diff = (
            "diff --git a/buf.cpp b/buf.cpp\n"
            "--- a/buf.cpp\n"
            "+++ b/buf.cpp\n"
            "@@ -1,1 +1,2 @@\n"
            "+    sprintf(dest, \"%s\", src);\n"
        )
        warnings = check_security(diff, [])
        assert len(warnings) > 0
        assert any(w.category == "unsafe" for w in warnings)

    def test_no_false_positives_on_safe_code(self):
        from diffcoach.checks import check_security
        diff = (
            "diff --git a/main.py b/main.py\n"
            "--- a/main.py\n"
            "+++ b/main.py\n"
            "@@ -1,1 +1,2 @@\n"
            "+x = compute_hash(data)\n"
        )
        warnings = check_security(diff, [])
        assert len(warnings) == 0
