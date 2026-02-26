#!/usr/bin/env python3
"""
Evaluation harness for DiffCoach: precision/recall (when labels provided) and runtime.

Usage:
  python scripts/eval_diffcoach.py <directory>           # runtime only
  python scripts/eval_diffcoach.py <directory> --labels labels.txt  # precision/recall

Labels file format (one per line):
  risky    # expect score < 60 or security issues
  safe     # expect score >= 60 and no critical severity

If label is "risky", we consider it a true positive if score < 60 or any critical security.
If label is "safe", we consider it a true negative if score >= 60 and no critical.
"""

from __future__ import annotations
import argparse
import sys
import time
from pathlib import Path

# Run from project root so diffcoach is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def run_check(directory: str) -> tuple[int, bool, float]:
    """Run diffcoach check; return (score, has_critical_security, runtime_seconds)."""
    from diffcoach.diff_parser import get_staged_diff, get_working_diff, get_head_diff, parse_diff
    from diffcoach.blast_radius import compute_blast_radius
    from diffcoach.checks import run_all_checks
    from diffcoach.config import load_config
    from codemap import run_scanner, try_git_analysis

    config = load_config(directory)
    diff = get_staged_diff(directory)
    if not diff.strip():
        diff = get_working_diff(directory)
    if not diff.strip():
        diff = get_head_diff(directory, "HEAD~1")
    if not diff.strip():
        return 100, False, 0.0

    changed = parse_diff(diff)
    if not changed:
        return 100, False, 0.0

    t0 = time.perf_counter()
    graph = run_scanner(directory)
    git_data = try_git_analysis(directory)
    base_ref = "HEAD~1"
    blast = compute_blast_radius(
        graph, changed,
        include_callees=config.blast_include_callees,
        include_module_boundary=config.blast_include_module_boundary,
        callee_max_depth=config.blast_callee_max_depth,
        repo_path=directory,
        base_ref=base_ref,
    )
    result = run_all_checks(graph, diff, changed, blast, git_data, config=config)
    elapsed = time.perf_counter() - t0

    has_critical = any(w.severity == "critical" for w in result.security_warnings)
    return result.score, has_critical, elapsed


def load_labels(path: str) -> list[str]:
    """Load labels: one per line, 'risky' or 'safe'."""
    lines = Path(path).read_text().strip().splitlines()
    return [line.strip().lower() for line in lines if line.strip()]


def main() -> int:
    ap = argparse.ArgumentParser(description="DiffCoach evaluation harness")
    ap.add_argument("directory", default=".", nargs="?", help="Repo to analyze")
    ap.add_argument("--labels", "-l", help="Labels file (risky/safe per line)")
    ap.add_argument("--runs", "-n", type=int, default=1, help="Number of runs for runtime")
    args = ap.parse_args()
    directory = args.directory

    if args.labels:
        labels = load_labels(args.labels)
        if not labels:
            print("No labels found")
            return 1
        # For each "case" we'd need a directory; here we treat single directory with single label
        label = labels[0] if labels else "safe"
        score, has_critical, elapsed = run_check(directory)
        predicted_risky = score < 60 or has_critical
        actual_risky = label == "risky"
        tp = 1 if (predicted_risky and actual_risky) else 0
        tn = 1 if (not predicted_risky and not actual_risky) else 0
        fp = 1 if (predicted_risky and not actual_risky) else 0
        fn = 1 if (not predicted_risky and actual_risky) else 0
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
        print(f"Score: {score}  Critical: {has_critical}  Runtime: {elapsed:.2f}s")
        print(f"Label: {label}  Predicted risky: {predicted_risky}")
        print(f"Precision: {precision:.2f}  Recall: {recall:.2f}  F1: {f1:.2f}")
        return 0

    # Runtime benchmark
    times: list[float] = []
    for _ in range(args.runs):
        score, has_critical, elapsed = run_check(directory)
        times.append(elapsed)
    avg = sum(times) / len(times) if times else 0
    print(f"Runtime: {avg:.2f}s (avg over {args.runs} runs)")
    print(f"Score: {score}  Critical: {has_critical}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
