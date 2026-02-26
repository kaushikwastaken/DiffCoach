# DiffCoach

**Pre-push static + historical risk engine with explainable impact analysis.**

DiffCoach analyzes your staged or working diff against the codebase call graph and git history: it reports **blast radius** (callers + callees + module boundary), **review readiness score**, **co-change** and **missing-test** warnings, **security** and **quality** checks, and **recommended tests to run**. Optional policy (`.diffcoach.yml`) can block pushes by score or severity.

## Install

```bash
# Requires CodeMap (build the C scanner first)
cd /path/to/codemap && make
pip install -e /path/to/codemap/python
pip install -e /path/to/diffcoach
```

## Usage

```bash
diffcoach check .              # Full pre-push analysis (uses cache when possible)
diffcoach blast .              # Blast radius only (callers + callees)
diffcoach summary .            # Generate PR description (optionally -o file or --clipboard)
diffcoach hook install .       # Install pre-push hook
diffcoach calibrate .          # History-calibrated file risk weights → .diffcoach/weights.json
diffcoach cache-clear .        # Clear result cache
```

Options:

- `--base REF` — Diff against `REF` (default: `HEAD~1`)
- `--no-cache` — Ignore cache for `check`
- `--no-callees` — Disable callee (downstream) tracing in `blast`

## Policy: `.diffcoach.yml`

Example in repo root:

```yaml
block_below_score: 60          # Block push if score < 60
block_severities: [critical]   # Block on these security severities
min_score_pass: 80
checks:
  co_change: true
  missing_tests: true
  quality: true
  security: true
scoring:                       # Override default penalties
  security_critical: 30
  merge_marker: 20
security_allowlist:
  - "**/fixtures/**"
  - "**/test_*.py"
blast:
  include_callees: true
  include_module_boundary: true
  callee_max_depth: 5
co_change_min_frequency: 0.5
```

## Measurable outcomes

- **Precision / recall**: Use the eval harness with a labels file (risky vs safe PRs). Run:
  `python scripts/eval_diffcoach.py <repo> --labels labels.txt`
- **Runtime**: `python scripts/eval_diffcoach.py <repo> --runs 3` reports average runtime.
- **Cache**: Second run of `diffcoach check` with the same diff uses cache (no rescan).

## How it works

1. **Diff** — Staged, working, or `base..HEAD` diff is parsed into changed files and hunks.
2. **Changed functions** — For each changed file, functions are detected by hunk overlap; for Python, AST-based old-vs-new diff is used when `repo_path`/`base_ref` are available.
3. **Blast radius** — BFS over the call graph: **callers** (who calls the changed function), **callees** (what the changed function calls), and **module boundary** (files in other modules that depend on changed files).
4. **Checks** — Co-change (git history), missing tests (graph references), diff quality (TODO/debug/merge markers), security (language-aware regex + allowlist). Scoring uses configurable weights.
5. **Test impact** — Recommended exact tests (e.g. `pytest path/to/test_file.py::test_foo`) from graph references.
6. **Cache** — Result is cached by repo + diff hash so repeated checks are fast.

## License

Same as the CodeMap project.
