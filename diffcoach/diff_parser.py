"""Parse git diff output to identify changed files and functions."""

from __future__ import annotations
import re
import subprocess
from dataclasses import dataclass, field


@dataclass
class ChangedHunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str


@dataclass
class ChangedFile:
    path: str
    status: str         # "modified", "added", "deleted", "renamed"
    old_path: str | None = None
    hunks: list[ChangedHunk] = field(default_factory=list)
    lines_added: int = 0
    lines_deleted: int = 0


def parse_diff(diff_text: str) -> list[ChangedFile]:
    """Parse unified diff output into structured ChangedFile objects."""
    files: list[ChangedFile] = []
    current: ChangedFile | None = None

    for line in diff_text.split("\n"):
        # new file header
        if line.startswith("diff --git"):
            m = re.match(r'diff --git a/(.*) b/(.*)', line)
            if m:
                current = ChangedFile(path=m.group(2), status="modified")
                if m.group(1) != m.group(2):
                    current.status = "renamed"
                    current.old_path = m.group(1)
                files.append(current)
            continue

        if not current:
            continue

        if line.startswith("new file"):
            current.status = "added"
        elif line.startswith("deleted file"):
            current.status = "deleted"
        elif line.startswith("@@"):
            m = re.match(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)', line)
            if m:
                hunk = ChangedHunk(
                    old_start=int(m.group(1)),
                    old_count=int(m.group(2) or 1),
                    new_start=int(m.group(3)),
                    new_count=int(m.group(4) or 1),
                    header=m.group(5).strip(),
                )
                current.hunks.append(hunk)
        elif line.startswith("+") and not line.startswith("+++"):
            current.lines_added += 1
        elif line.startswith("-") and not line.startswith("---"):
            current.lines_deleted += 1

    return files


def get_staged_diff(repo_path: str) -> str:
    """Get the diff of staged changes (what will be committed)."""
    result = subprocess.run(
        ["git", "diff", "--cached"],
        capture_output=True, text=True, cwd=repo_path,
    )
    return result.stdout


def get_head_diff(repo_path: str, base: str = "HEAD~1") -> str:
    """Get the diff between base and HEAD."""
    result = subprocess.run(
        ["git", "diff", base, "HEAD"],
        capture_output=True, text=True, cwd=repo_path,
    )
    return result.stdout


def get_working_diff(repo_path: str) -> str:
    """Get the diff of unstaged changes in the working directory."""
    result = subprocess.run(
        ["git", "diff"],
        capture_output=True, text=True, cwd=repo_path,
    )
    return result.stdout
