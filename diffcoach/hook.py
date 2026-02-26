"""Git hook installer for DiffCoach."""

from __future__ import annotations
import stat
from pathlib import Path

PRE_PUSH_HOOK = """\
#!/bin/sh
# DiffCoach pre-push hook — runs analysis before pushing
# Installed by: diffcoach hook install

echo ""
echo "=== DiffCoach: Running pre-push analysis ==="
echo ""

# run diffcoach check on the repo root
diffcoach check .

exit_code=$?

if [ $exit_code -ne 0 ]; then
    echo ""
    echo "DiffCoach check failed. Push aborted."
    echo "Run 'diffcoach check' manually for details."
    exit 1
fi

echo ""
echo "DiffCoach check passed."
echo ""
"""


def find_git_hooks_dir(repo_path: str) -> Path | None:
    """Find the .git/hooks directory for a repo."""
    git_dir = Path(repo_path) / ".git"
    if git_dir.is_dir():
        hooks = git_dir / "hooks"
        hooks.mkdir(exist_ok=True)
        return hooks

    # check if .git is a file (submodule or worktree)
    git_file = Path(repo_path) / ".git"
    if git_file.is_file():
        content = git_file.read_text().strip()
        if content.startswith("gitdir:"):
            actual = Path(content.split(":", 1)[1].strip())
            if not actual.is_absolute():
                actual = Path(repo_path) / actual
            hooks = actual / "hooks"
            hooks.mkdir(exist_ok=True)
            return hooks

    return None


def install_hook(repo_path: str) -> tuple[bool, str]:
    """Install the pre-push hook. Returns (success, message)."""
    hooks_dir = find_git_hooks_dir(repo_path)
    if not hooks_dir:
        return False, f"No .git directory found in {repo_path}"

    hook_path = hooks_dir / "pre-push"

    if hook_path.exists():
        content = hook_path.read_text()
        if "DiffCoach" in content:
            return True, f"DiffCoach hook already installed at {hook_path}"
        return False, (f"A pre-push hook already exists at {hook_path}. "
                      f"Please merge manually or remove it first.")

    hook_path.write_text(PRE_PUSH_HOOK)
    hook_path.chmod(hook_path.stat().st_mode | stat.S_IEXEC)

    return True, f"Installed pre-push hook at {hook_path}"


def uninstall_hook(repo_path: str) -> tuple[bool, str]:
    """Remove the DiffCoach pre-push hook."""
    hooks_dir = find_git_hooks_dir(repo_path)
    if not hooks_dir:
        return False, f"No .git directory found in {repo_path}"

    hook_path = hooks_dir / "pre-push"
    if not hook_path.exists():
        return True, "No pre-push hook found."

    content = hook_path.read_text()
    if "DiffCoach" not in content:
        return False, "Pre-push hook exists but was not installed by DiffCoach."

    hook_path.unlink()
    return True, f"Removed DiffCoach pre-push hook from {hook_path}"
