"""History-calibrated risk weights from git (bug-fix commit frequency)."""

from __future__ import annotations
import json
import subprocess
from pathlib import Path


def _run_git_log(repo_path: str, grep: str, format_str: str) -> str:
    try:
        r = subprocess.run(
            ["git", "log", f"--grep={grep}", "--pretty=format:" + format_str],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def _run_git_log_files(repo_path: str) -> list[tuple[str, bool]]:
    """Return (file_path, is_bugfix) for each commit file change."""
    # %H %s = hash subject
    out = _run_git_log(repo_path, "fix|bug|revert", "%H %s%n")
    bug_hashes = set()
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) >= 1:
            bug_hashes.add(parts[0])

    result: list[tuple[str, bool]] = []
    try:
        r = subprocess.run(
            ["git", "log", "--name-only", "--pretty=format:%H"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if r.returncode != 0:
            return result
        current_hash = None
        for line in r.stdout.splitlines():
            if len(line) == 40 and all(c in "0123456789abcdef" for c in line.lower()):
                current_hash = line
                continue
            if current_hash and line.strip():
                result.append((line.strip(), current_hash in bug_hashes))
    except Exception:
        pass
    return result


def compute_file_risk_weights(repo_path: str) -> dict[str, float]:
    """
    Per-file risk weight from history: (bug_fix_commits + 1) / (total_commits + 1).
    Higher = more likely to have been touched in fix commits.
    """
    pairs = _run_git_log_files(repo_path)
    file_total: dict[str, int] = {}
    file_bugfix: dict[str, int] = {}

    for path, is_bugfix in pairs:
        file_total[path] = file_total.get(path, 0) + 1
        if is_bugfix:
            file_bugfix[path] = file_bugfix.get(path, 0) + 1

    weights: dict[str, float] = {}
    for path, total in file_total.items():
        bugfix = file_bugfix.get(path, 0)
        # risk = ratio of bug-fix touches; scale to 0.5--2.0 for multiplier
        ratio = (bugfix + 1) / (total + 1)
        weights[path] = round(0.5 + ratio, 3)
    return weights


def run_calibration(repo_path: str, output_path: str | None = None) -> dict[str, float]:
    """
    Compute file risk weights and optionally write to a JSON file.
    Returns the weights dict.
    """
    weights = compute_file_risk_weights(repo_path)
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(weights, indent=2))
    return weights


def load_calibration_weights(path: str) -> dict[str, float]:
    """Load a calibration weights JSON file (path -> multiplier)."""
    try:
        data = json.loads(Path(path).read_text())
        return {str(k): float(v) for k, v in data.items()}
    except Exception:
        return {}
