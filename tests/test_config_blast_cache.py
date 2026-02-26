"""Tests for config, blast radius (impacted_callees), cache, diff_ast."""

from __future__ import annotations
import tempfile
from pathlib import Path

import pytest

from diffcoach.config import load_config, DiffCoachConfig, DEFAULT_SCORING


class TestConfig:
    def test_load_config_empty_dir(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(d)
            assert isinstance(cfg, DiffCoachConfig)
            assert cfg.block_below_score is not None
            assert cfg.blast_include_callees is True

    def test_load_config_yaml(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".diffcoach.yml").write_text("block_below_score: 50\nblast:\n  include_callees: false\n")
            cfg = load_config(d)
            assert cfg.block_below_score == 50
            assert cfg.blast_include_callees is False

    def test_get_scoring(self):
        cfg = DiffCoachConfig(scoring={"merge_marker": 99})
        w = cfg.get_scoring()
        assert w["merge_marker"] == 99
        assert "impacted_functions_20" in w


from diffcoach.cache import cache_key, get_cached, set_cached, clear_cache


class TestCache:
    def test_cache_key_stable(self):
        k1 = cache_key("/repo", "diff1", "HEAD~1")
        k2 = cache_key("/repo", "diff1", "HEAD~1")
        assert k1 == k2
        assert k1 != cache_key("/repo", "diff2", "HEAD~1")

    def test_set_get_cached(self):
        with tempfile.TemporaryDirectory() as d:
            key = cache_key(d, "x", None)
            set_cached(key, d, {"score": 42})
            out = get_cached(key, d)
            assert out is not None
            assert out["score"] == 42
            assert get_cached("other", d) is None

    def test_clear_cache(self):
        with tempfile.TemporaryDirectory() as d:
            key = cache_key(d, "x", None)
            set_cached(key, d, {"score": 1})
            clear_cache(d)
            assert get_cached(key, d) is None


from diffcoach.diff_ast import _symbols_from_source, _source_slice, ChangedSymbol


class TestDiffAst:
    def test_symbols_from_source(self):
        src = "def foo(): pass\nclass Bar: pass"
        syms = _symbols_from_source(src)
        names = [s.name for s in syms]
        assert "foo" in names
        assert "Bar" in names

    def test_symbols_empty(self):
        assert _symbols_from_source("x = 1") == []

    def test_symbols_nested_methods(self):
        src = "class Foo:\n    def bar(self): pass\n    def baz(self): pass\n"
        syms = _symbols_from_source(src)
        names = [s.name for s in syms]
        assert "Foo" in names
        assert "bar" in names
        assert "baz" in names

    def test_source_slice_basic(self):
        content = "line1\nline2\nline3\nline4"
        assert _source_slice(content, 2, 3) == "line2\nline3"

    def test_source_slice_edge_cases(self):
        assert _source_slice("", 1, 1) == ""
        assert _source_slice("only", 1, 1) == "only"
        assert _source_slice("a\nb", 0, 1) == ""
        assert _source_slice("a\nb", 1, 5) == "a\nb"

    def test_body_only_change_detected(self):
        old_src = "def foo():\n    return 1\n"
        new_src = "def foo():\n    return 2\n"
        old_syms = {s.name: s for s in _symbols_from_source(old_src)}
        new_syms = {s.name: s for s in _symbols_from_source(new_src)}
        assert old_syms["foo"].line == new_syms["foo"].line
        assert old_syms["foo"].end_line == new_syms["foo"].end_line
        old_slice = _source_slice(old_src, old_syms["foo"].line, old_syms["foo"].end_line)
        new_slice = _source_slice(new_src, new_syms["foo"].line, new_syms["foo"].end_line)
        assert old_slice != new_slice


from diffcoach.checks import compute_review_score, _paths_match
from diffcoach.blast_radius import BlastRadiusResult, ImpactedFunction
from diffcoach.diff_parser import ChangedFile as CF


class TestCalibrationScoring:
    def _blast(self, paths):
        return BlastRadiusResult(
            changed_files=[CF(path=p, status="modified", lines_added=5, lines_deleted=2) for p in paths],
            changed_functions=[],
            impacted_functions=[],
            impacted_callees=[],
            impacted_files=set(),
            impacted_modules=set(),
            total_changed_lines=10,
        )

    def test_no_calibration_no_penalty(self):
        score = compute_review_score(self._blast(["a.py"]), [], [], [])
        assert score == 100

    def test_calibration_penalty_applied(self):
        weights = {"a.py": 1.8}
        score = compute_review_score(self._blast(["a.py"]), [], [], [], calibration_weights=weights)
        assert score < 100

    def test_calibration_suffix_match(self):
        weights = {"src/a.py": 2.0}
        score = compute_review_score(self._blast(["project/src/a.py"]), [], [], [], calibration_weights=weights)
        assert score < 100

    def test_calibration_no_false_suffix(self):
        weights = {"notmatch.py": 2.0}
        score = compute_review_score(self._blast(["match.py"]), [], [], [], calibration_weights=weights)
        assert score == 100

    def test_paths_match(self):
        assert _paths_match("src/foo.py", "src/foo.py")
        assert _paths_match("project/src/foo.py", "src/foo.py")
        assert _paths_match("src/foo.py", "project/src/foo.py")
        assert not _paths_match("afoo.py", "foo.py")
        assert not _paths_match("foo.py", "afoo.py")


from diffcoach.checks import _lang_from_path


class TestLangFromPath:
    def test_c_extensions(self):
        assert _lang_from_path("foo.c") == "c"
        assert _lang_from_path("foo.h") == "c"

    def test_cpp_extensions(self):
        assert _lang_from_path("bar.cc") == "c"
        assert _lang_from_path("bar.cpp") == "c"
        assert _lang_from_path("bar.cxx") == "c"
        assert _lang_from_path("bar.hpp") == "c"

    def test_python(self):
        assert _lang_from_path("script.py") == "python"

    def test_javascript(self):
        assert _lang_from_path("app.js") == "javascript"
        assert _lang_from_path("app.ts") == "javascript"
        assert _lang_from_path("app.tsx") == "javascript"

    def test_other(self):
        assert _lang_from_path("readme.md") == ""
        assert _lang_from_path("") == ""

    def test_go_rust_ruby_java(self):
        assert _lang_from_path("main.go") == "go"
        assert _lang_from_path("lib.rs") == "rust"
        assert _lang_from_path("app.rb") == "ruby"
        assert _lang_from_path("App.java") == "java"


class TestConfigCalibrationPath:
    def test_calibration_path_from_yaml(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".diffcoach.yml").write_text(
                "calibration_weights_path: .diffcoach/weights.json\n"
            )
            cfg = load_config(d)
            assert cfg.calibration_weights_path == ".diffcoach/weights.json"

    def test_calibration_path_default_none(self):
        cfg = DiffCoachConfig()
        assert cfg.calibration_weights_path is None
