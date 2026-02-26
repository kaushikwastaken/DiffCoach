# DiffCoach — Deep Dive

A complete architectural deep-dive into **DiffCoach**: the pre-push static and historical risk engine built on CodeMap. This document explains how each component works and how it uses CodeMap.

---

## Table of Contents

1. [What DiffCoach Is](#1-what-diffcoach-is)
2. [Architecture Overview](#2-architecture-overview)
3. [Diff Parsing](#3-diff-parsing)
4. [Changed-Function Detection](#4-changed-function-detection)
5. [Blast Radius Analysis](#5-blast-radius-analysis)
6. [Policy and Scoring](#6-policy-and-scoring)
7. [Checks Engine](#7-checks-engine)
8. [Test-Impact and Recommendations](#8-test-impact-and-recommendations)
9. [Calibration and Cache](#9-calibration-and-cache)
10. [CLI and Integration](#10-cli-and-integration)
11. [How DiffCoach Uses CodeMap](#11-how-diffcoach-uses-codemap)

---

## 1. What DiffCoach Is

DiffCoach is a **pre-push code change analyzer** that:

- Parses your **git diff** (staged, working, or base..HEAD).
- Maps changes to **functions** (hunk overlap + optional AST for Python).
- Computes **blast radius**: callers (upstream), callees (downstream), and module-boundary impact.
- Runs **checks**: co-change, missing tests, diff quality, security (language-aware, allowlist).
- Produces a **review readiness score** (0–100) with configurable weights.
- Recommends **exact tests to run** (e.g. `pytest path::test_foo`).
- Can **block push** by policy (score threshold, severity block).
- Optionally **caches** results by repo + diff for fast repeat runs.

It depends on **CodeMap** for the codebase graph (files, symbols, call graph, git data, clustering).

---

## 2. Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│  User: diffcoach check .   diffcoach blast .   diffcoach summary .
└────────────────────────────┬────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────┐
│  DiffCoach CLI (cli.py)                                      │
│  Config load, cache key, blast → checks → summary/hook       │
└────────────────────────────┬────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────┐
│  DiffCoach core                                              │
│  diff_parser  blast_radius  checks  summary  test_impact      │
│  config       cache         calibration  diff_ast  hook      │
└────────────────────────────┬────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────┐
│  CodeMap (run_scanner, try_git_analysis, graph_model,         │
│           clustering, loader)                                │
└─────────────────────────────────────────────────────────────┘
```

- **CLI**: Loads `.diffcoach.yml`, gets diff, optionally uses cache; runs blast → checks → test-impact; prints or writes summary; enforces block policy.
- **Core**: Pure Python; uses CodeMap’s `CodeGraph` and `GitData`; no C code.

---

## 3. Diff Parsing

### Role (`diff_parser.py`)

Turns **unified diff** text (from `git diff`) into structured objects.

- **ChangedFile**: `path`, `status` (modified/added/deleted/renamed), `old_path` (for renames), `hunks[]`, `lines_added`, `lines_deleted`.
- **ChangedHunk**: `old_start`, `old_count`, `new_start`, `new_count`, `header`.

Parsing rules:

- `diff --git a/X b/Y` starts a new file; if X≠Y, status is renamed.
- `new file` / `deleted file` set status.
- `@@ -p,q +r,s @@` lines define hunks; `+`/`-` lines update line counts.

### Diff sources

- **get_staged_diff(repo_path)** — `git diff --cached` (staged).
- **get_working_diff(repo_path)** — `git diff` (unstaged).
- **get_head_diff(repo_path, base)** — `git diff base HEAD`.

CLI prefers staged → working → head diff so “what will be pushed” is analyzed when possible.

---

## 4. Changed-Function Detection

### Hunk-overlap method (`blast_radius.find_changed_functions`)

For each changed file:

1. Resolve file path to a `FileNode` in the CodeGraph (suffix/basename match).
2. For each hunk, take new line range `[new_start, new_start + new_count)`.
3. Any symbol definition (function/method) whose `[line, end_line]` overlaps that range is “changed.”
4. For added/deleted files, all functions in that file are considered changed.

Works for all languages CodeMap supports.

### AST-based method for Python (`diff_ast.py`)

For **.py** files, when `repo_path` and `base_ref` are available:

1. **Old content**: `git show base_ref:file_path` (subprocess).
2. **New content**: read from disk or use current buffer.
3. **Parse both** with stdlib `ast`; collect top-level `FunctionDef`, `AsyncFunctionDef`, `ClassDef` with `line` and `end_lineno`.
4. **Compare**: added/removed names, or same name with different line range ⇒ “changed symbol.”
5. Only names that exist as function/method in the graph are treated as changed functions.

This reduces false positives from comments or unchanged functions inside a modified hunk. Other languages still use only hunk overlap.

---

## 5. Blast Radius Analysis

### Data structures (`blast_radius.py`)

- **ImpactedFunction**: `name`, `file`, `distance`, `path` (call chain), `direction` ("caller" or "callee").
- **BlastRadiusResult**: `changed_files`, `changed_functions`, `impacted_functions` (callers), `impacted_callees` (callees), `impacted_files`, `impacted_modules`, `total_changed_lines`.

### Caller tracing (upstream)

- For each changed function, **BFS backward** over the call graph: “who calls this?”
- Uses CodeGraph’s `call_edges` (or `callers_of`): for each edge `(caller, callee)`, if `callee` is in the frontier, add `caller` to the next level.
- `distance` = hop count from the changed function; `path` = chain of function names from changed to this node.
- Configurable `max_depth` to cap explosion.

### Callee tracing (downstream)

- For each changed function, **BFS forward**: “what does this call?”
- Uses `graph.callees_of`: for each function, follow edges to its callees.
- Result list is `impacted_callees`; `distance` is stored negative to distinguish from callers.
- Configurable `callee_max_depth` (and can be disabled with `include_callees: false` in config).

### Module-boundary impact

- **Changed files** → their **modules** (via CodeMap’s `cluster_modules`).
- **Reverse dependency**: from `graph.reverse_dep`, for each changed file, collect files that **depend on** it.
- Any such file that belongs to a **different** module is “module-boundary impact”; those files and their modules are added to `impacted_files` and `impacted_modules`.

So blast radius = **callers + callees + cross-module dependents**.

---

## 6. Policy and Scoring

### Config (`config.py`)

- **Load**: From repo root, `.diffcoach.yml` or `.diffcoach.yaml` (YAML).
- **DiffCoachConfig**:  
  - `block_below_score`, `block_severities` (e.g. `["critical"]`), `min_score_pass`.  
  - `checks`: toggles for co_change, missing_tests, quality, security.  
  - `scoring`: overrides for penalty weights (e.g. `security_critical`, `merge_marker`).  
  - `security_allowlist`: globs/paths to ignore in security checks.  
  - `co_change_min_frequency`.  
  - `blast_*`: `include_callees`, `include_module_boundary`, `callee_max_depth`.

Defaults live in `DEFAULT_SCORING`; `get_scoring()` merges config overrides with defaults.

### Score computation (`checks.compute_review_score`)

- Starts at 100.
- Subtracts by **impacted function count** (tiers: >20, >10, >5) using configurable weights.
- Subtracts for **co-change** warnings (per-warning and cap).
- Subtracts for **missing-test** warnings (per-warning and cap).
- Subtracts for **quality**: merge markers, debug prints, TODOs (each with its weight).
- Subtracts for **security**: critical / high / medium (each with its weight).
- Subtracts for **large diffs** (e.g. >500, >200 lines).

Result is clamped to 0–100. Weights come from config or `DEFAULT_SCORING`.

### Block policy (CLI)

- If `block_below_score` is set and `score < block_below_score` → **block** (exit non-zero).
- If any security warning has `severity` in `block_severities` → **block**.
- Hook and `check` command both respect this.

---

## 7. Checks Engine

### Co-change (`check_co_changes`)

- Uses CodeMap’s **GitData** `co_changes` (or coupling pairs).
- For each pair (A, B) with high co-change frequency, if **only one** of A/B is in the changed set, emit a warning.
- Evidence: co-change count and frequency; confidence derived from frequency.

### Missing tests (`check_missing_tests`)

- **Test files**: paths matching test patterns (e.g. `test_`, `tests/`, `_test.py`).
- For each **changed function**, look for a test file that either references that function or defines `test_<name>`.
- If none found, emit MissingTestWarning with evidence (e.g. “No test references fn()”, “Defined in path”).

### Diff quality (`check_diff_quality`)

- Scan **added lines** of the diff for:
  - Debug prints (e.g. `printf("debug`, `console.log`, `print("DEBUG"`).
  - TODO/FIXME/HACK/XXX.
  - Merge conflict markers (`<<<<<<<` etc.).
- Emit DiffQualityIssue with file, line, pattern, detail; optional evidence line.

### Security (`check_security`)

- **Language-aware**: file language from CodeGraph (or path suffix); only rules for that language (or “all”) are applied.
- **Allowlist**: paths matching `security_allowlist` are skipped.
- **Patterns** (examples): credentials (hardcoded secrets, API keys, private keys); weak crypto (MD5/SHA1, DES/RC4/ECB, non-crypto RNG); injection (eval/exec, unsafe C, SQL concatenation, shell=True); auth (verify=False, permissive access, chmod 777).
- Each warning has category, severity, detail; optional evidence and confidence.

### Aggregation (`run_all_checks`)

- Runs only checks enabled in **config.checks**.
- Passes **config** into security (allowlist, language) and into **compute_review_score** (weights).
- Returns **CheckResult**: lists of warnings + final **score**.

---

## 8. Test-Impact and Recommendations

### Role (`test_impact.py`)

- **Input**: CodeGraph, BlastRadiusResult (changed + impacted callers + impacted callees).
- **Goal**: For each function that is changed or impacted, find **test files** that reference it or define a test with a matching name.
- **Output**: List of **TestRecommendation**: `test_file`, `test_id` (e.g. test name), `runner` (pytest/go test/…), `command` (e.g. `pytest path::test_foo`), `function_covered`.

Logic:

- Collect “functions to cover” = changed + impacted (callers) + impacted (callees).
- For each test file (by path patterns), check `fnode.references` and `fnode.definitions` for references to that function or a `test_<name>` definition.
- Infer runner from extension (e.g. `.py` → pytest); build a concrete command.
- Deduplicate by (test_file, test_id); cap number of recommendations.

Used by **check** (CLI) and **summary** (PR body) to show “recommended tests to run.”

---

## 9. Calibration and Cache

### Calibration (`calibration.py`)

- **Purpose**: History-based file risk weights (e.g. for future scoring or tooling).
- **Method**: `git log --grep=fix|bug|revert` to get “bug-fix” commit hashes; then `git log --name-only` to get files per commit. Per-file: (bugfix_count+1)/(total_commits+1) as a simple risk ratio.
- **Output**: JSON map `path → weight`. Can write to `.diffcoach/weights.json` or elsewhere.
- **Load**: `load_calibration_weights(path)` for use by other code (e.g. scoring) if integrated.

### Cache (`cache.py`)

- **Key**: `cache_key(directory, diff_text, base_ref)` = hash of absolute repo path + diff hash + base ref.
- **Storage**: `<repo>/.diffcoach/cache.json` with `{ "key": "<key>", "result": { ... } }`.
- **Result** stored by CLI: e.g. `score`, `blocked`, `summary_lines` so a cache hit can skip scanner + blast + checks and still show score and block.
- **Clear**: `cache-clear` command or delete `.diffcoach/cache.json`.

---

## 10. CLI and Integration

### Commands (`cli.py`)

- **blast** — Diff → parse → blast radius (with config: callees, module boundary, repo_path/base_ref for AST). Prints changed files/functions, impacted callers/callees, files/modules.
- **check** — Optionally load cache; else run scanner, blast, checks, test-impact; print score, warnings (with evidence), recommended tests; enforce block; write cache.
- **summary** — Same pipeline; generate PR summary (with recommended tests, impact, evidence); output to stdout, file, or clipboard.
- **hook** — Install/uninstall pre-push hook that runs `diffcoach check .` and exits 1 if policy blocks.
- **calibrate** — Run calibration and write weights JSON.
- **cache-clear** — Clear `.diffcoach` cache.

### Base ref and diff source

- **Base ref**: `--base` or default `HEAD~1`.
- **Diff**: staged → working → `get_head_diff(directory, base_ref)` so “what will be pushed” is preferred.

---

## 11. How DiffCoach Uses CodeMap

DiffCoach imports and uses:

- **codemap.run_scanner(directory)** — Runs C scanner (or loads cache), returns **CodeGraph**.
- **codemap.try_git_analysis(directory)** — Returns **GitData** or None (co_changes, file stats, etc.).
- **CodeGraph**: `files`, `call_edges`, `callers_of`, `callees_of`, `def_index`, `reverse_dep`, `dep_graph`.
- **codemap.clustering.cluster_modules(graph)** — File → module name for blast module boundary and summaries.
- **codemap.loader.load_from_file** — Used in tests to build graph from fixture JSON.

No changes to CodeMap are required; DiffCoach is a consumer of its Python API and JSON contract.

---

*For installation, commands, and workflows, see `MANUAL.md`.*
