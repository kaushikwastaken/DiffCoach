"""AST-based changed symbol detection for Python (high-precision)."""

from __future__ import annotations
import ast
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ChangedSymbol:
    """A function or class whose line range changed between old and new."""
    name: str
    kind: str  # "function", "class"
    line: int
    end_line: int


def _add_symbol(symbols: list[ChangedSymbol], node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
    end = getattr(node, "end_lineno", None) or node.lineno
    kind = "class" if isinstance(node, ast.ClassDef) else "function"
    symbols.append(ChangedSymbol(name=node.name, kind=kind, line=node.lineno, end_line=end))


def _symbols_from_source(source: str, path: str = "") -> list[ChangedSymbol]:
    """Extract function and class definitions with line ranges from Python source (top-level + class methods)."""
    symbols: list[ChangedSymbol] = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return symbols

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _add_symbol(symbols, node)
        elif isinstance(node, ast.ClassDef):
            _add_symbol(symbols, node)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _add_symbol(symbols, child)
    return symbols


def _source_slice(content: str, start_line: int, end_line: int) -> str:
    """Return the slice of content for the given 1-based inclusive line range."""
    lines = content.splitlines()
    if not lines or start_line < 1 or end_line < start_line:
        return ""
    start_idx = start_line - 1
    end_idx = min(end_line, len(lines))
    return "\n".join(lines[start_idx:end_idx])


def _get_old_content(repo_path: str, base_ref: str, file_path: str) -> str | None:
    """Get file content at base ref via git show."""
    try:
        r = subprocess.run(
            ["git", "show", f"{base_ref}:{file_path}"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            return r.stdout
    except Exception:
        pass
    return None


def python_changed_symbols(
    repo_path: str,
    base_ref: str,
    file_path: str,
    new_content: str | None,
) -> list[str]:
    """
    Return list of function/class names that changed between base_ref and new content.
    Uses AST for Python files. If old content cannot be retrieved, returns [].
    """
    if not file_path.endswith(".py"):
        return []

    old_content = _get_old_content(repo_path, base_ref, file_path)
    if old_content is None:
        return []

    if new_content is None:
        try:
            new_content = (Path(repo_path) / file_path).read_text()
        except Exception:
            return []

    old_syms = {s.name: s for s in _symbols_from_source(old_content, file_path)}
    new_syms = {s.name: s for s in _symbols_from_source(new_content, file_path)}

    changed: list[str] = []
    all_names = set(old_syms) | set(new_syms)
    for name in all_names:
        o = old_syms.get(name)
        n = new_syms.get(name)
        if o is None:
            changed.append(name)  # added
        elif n is None:
            changed.append(name)  # removed
        elif o.line != n.line or o.end_line != n.end_line:
            changed.append(name)  # line range changed
        else:
            # Same line range: check body/source for content change
            old_slice = _source_slice(old_content, o.line, o.end_line)
            new_slice = _source_slice(new_content, n.line, n.end_line)
            if old_slice != new_slice:
                changed.append(name)
    return changed
