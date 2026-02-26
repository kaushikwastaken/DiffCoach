# DiffCoach — User Manual

A practical guide to installing and using DiffCoach: the pre-push static and historical risk engine. DiffCoach analyzes your git diff and codebase (via CodeMap) to report blast radius, review score, and actionable warnings.

---

## Table of Contents

1. [Installation](#1-installation)
2. [Quick Start](#2-quick-start)
3. [Commands Reference](#3-commands-reference)
4. [Policy: `.diffcoach.yml`](#4-policy-diffcoachyaml)
5. [Common Workflows](#5-common-workflows)
6. [Evaluation and Metrics](#6-evaluation-and-metrics)
7. [Troubleshooting](#7-troubleshooting)

---

## 1. Installation

### Prerequisites

- **CodeMap** built and installed (C scanner + Python package).
- **Python 3.10+**
- **Git** (repo with changes to analyze)

### Install CodeMap first

```bash
cd /path/to/codemap
git submodule update --init --recursive
make
pip install -e ./python
```

### Install DiffCoach

```bash
cd /path/to/diffcoach
pip install -e .
```

### Verify

```bash
diffcoach --version
diffcoach --help
```

---

## 2. Quick Start

```bash
cd /path/to/your/git/repo

# Full pre-push analysis (score, warnings, recommended tests)
diffcoach check .

# Blast radius only (callers + callees + modules)
diffcoach blast .

# Generate PR description
diffcoach summary .
diffcoach summary -o pr.md .
diffcoach summary --clipboard .
```

DiffCoach uses **staged** diff first, then **working** diff, then **HEAD vs base** (default base: `HEAD~1`).

---

## 3. Commands Reference

All commands: `diffcoach <command> [options] [directory]`. Default directory is `.`.

---

### `diffcoach check` [directory]

Full pre-push analysis: blast radius, co-change, missing tests, quality, security, review score, recommended tests. Can **block** push by policy (score or severity).

```bash
diffcoach check .
diffcoach check --base main .
diffcoach check --no-cache .
```

- **--base** *REF* — Diff against *REF* (default: `HEAD~1`).
- **--no-cache** — Ignore cached result and re-run scanner + checks.

Output: score (0–100), changed/impacted counts, recommended tests, then co-change, missing-test, quality, and security warnings with evidence. Verdict: Ready for review / Review with caution / Needs attention / **Push blocked** (if policy says so).

---

### `diffcoach blast` [directory]

Blast radius only: changed files/functions, impacted callers, impacted callees, impacted files/modules.

```bash
diffcoach blast .
diffcoach blast --base main --max-depth 8 .
diffcoach blast --no-callees .
```

- **--base** *REF* — Base commit for diff.
- **--max-depth** *N* — Max caller BFS depth (default 10).
- **--no-callees** — Disable callee (downstream) tracing.
- **--no-cache** — N/A for blast (blast does not use the result cache).

---

### `diffcoach summary` [directory]

Generate a Markdown PR description from current changes.

```bash
diffcoach summary .
diffcoach summary --base main .
diffcoach summary -o pr_body.md .
diffcoach summary --clipboard .
```

- **--output**, **-o** — Write to file.
- **--clipboard** — Copy to clipboard (pbcopy / xclip).

Sections: summary, changed files table, functions modified, impact analysis (callers + callees), review readiness, recommended tests, and any warnings (with evidence when present).

---

### `diffcoach hook` *install* | *uninstall* [directory]

Install or remove the pre-push git hook.

```bash
diffcoach hook install .
diffcoach hook uninstall .
```

The hook runs `diffcoach check .` before every `git push`. If the run **blocks** (by `.diffcoach.yml`), push exits with code 1.

---

### `diffcoach calibrate` [directory]

Compute history-based file risk weights from git (bug-fix vs total commits) and write JSON.

```bash
diffcoach calibrate .
diffcoach calibrate -o .diffcoach/weights.json .
```

- **--output**, **-o** — Output path (default: `.diffcoach/weights.json`).

---

### `diffcoach cache-clear` [directory]

Delete the cached check result for the repo.

```bash
diffcoach cache-clear .
```

---

## 4. Policy: `.diffcoach.yml`

Place in the **repo root** to enforce thresholds and tune behavior.

### Example

```yaml
# Block push if score drops below this
block_below_score: 60

# Block if any security finding has one of these severities
block_severities: [critical]

# Score considered "pass" for display (e.g. Ready for review)
min_score_pass: 80

# Which checks to run
checks:
  co_change: true
  missing_tests: true
  quality: true
  security: true

# Override default scoring penalties
scoring:
  security_critical: 30
  merge_marker: 20
  impacted_functions_20: 25

# Paths to skip for security checks (globs)
security_allowlist:
  - "**/fixtures/**"
  - "**/test_*.py"

# Blast radius options
blast:
  include_callees: true
  include_module_boundary: true
  callee_max_depth: 5

# Co-change: minimum frequency to warn (0.0–1.0)
co_change_min_frequency: 0.5
```

### Scoring keys (optional overrides)

- `impacted_functions_20`, `impacted_functions_10`, `impacted_functions_5`
- `co_change_per_warning`, `co_change_max`
- `missing_test_per_warning`, `missing_test_max`
- `merge_marker`, `debug_print`, `todo`
- `security_critical`, `security_high`, `security_medium`
- `large_diff_500`, `large_diff_200`

---

## 5. Common Workflows

### Before every push

```bash
diffcoach check .
# Fix issues if blocked or low score, then:
git push
```

Or install the hook once:

```bash
diffcoach hook install .
```

### Before opening a PR

```bash
diffcoach blast .
diffcoach check .
diffcoach summary --clipboard .
# Paste into PR description.
```

### Analyze last commit

```bash
diffcoach check --base HEAD~1 .
diffcoach summary --base HEAD~1 -o last_pr.md .
```

### Staged vs unstaged

- With **staged** changes: `diffcoach check .` uses staged diff.
- With **no** staged changes: it uses working-tree diff (or base..HEAD if no working changes).
- Use `git diff --cached` / `git diff` to see what DiffCoach will analyze.

---

## 6. Evaluation and Metrics

### Runtime

```bash
python scripts/eval_diffcoach.py /path/to/repo --runs 3
```

Reports average time for a full check run.

### Precision / recall (with labels)

Create a labels file (one label per line: `risky` or `safe`). Then:

```bash
python scripts/eval_diffcoach.py /path/to/repo --labels labels.txt
```

Script treats “risky” as: score &lt; 60 or any critical security finding. It prints precision, recall, F1 for that single-run comparison (expandable to multiple labeled diffs in a real harness).

### Cache behavior

Second run of `diffcoach check .` with the **same** diff (same repo path and base) uses the cached result; no rescan. Use `--no-cache` to force a full run.

---

## 7. Troubleshooting

### "No changes detected"

- Ensure there is a diff: run `git diff` and/or `git diff --cached`.
- To analyze the last commit: `diffcoach check --base HEAD~1 .`

### "codemap-scan not found" or scanner errors

DiffCoach calls CodeMap’s scanner. Install and build CodeMap first:

```bash
cd codemap && make
pip install -e ./python
```

Ensure `codemap stats .` works in the same repo.

### Score always low / too many warnings

- Adjust **.diffcoach.yml**: raise `block_below_score`, add `security_allowlist`, or disable specific checks under `checks`.
- Tune **scoring** to reduce penalties for categories you care less about.

### Hook does not block push

- Confirm the hook is installed: `cat .git/hooks/pre-push` should mention DiffCoach.
- Check **block_below_score** and **block_severities** in `.diffcoach.yml`; `diffcoach check .` must exit 1 when policy is violated (e.g. score below threshold or critical severity).

### Cache seems stale

- Run `diffcoach cache-clear .` or delete `.diffcoach/cache.json`, then run `diffcoach check .` again.

---

*For architecture and implementation details, see `DEEP_DIVE.md`.*
