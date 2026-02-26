"""Generate PR descriptions from diff analysis."""

from __future__ import annotations

from codemap.graph_model import CodeGraph
from codemap.clustering import cluster_modules
from .diff_parser import ChangedFile
from .blast_radius import BlastRadiusResult
from .checks import CheckResult


def generate_pr_summary(
    graph: CodeGraph,
    changed_files: list[ChangedFile],
    blast: BlastRadiusResult,
    checks: CheckResult,
    recommended_tests: list | None = None,
) -> str:
    """Generate a structured PR description from analysis results."""
    clustering = cluster_modules(graph)
    lines = []
    recommended_tests = recommended_tests or []

    lines.append("## Summary\n")

    total_added = sum(cf.lines_added for cf in changed_files)
    total_deleted = sum(cf.lines_deleted for cf in changed_files)
    lines.append(f"**{len(changed_files)} files changed** "
                 f"(+{total_added} -{total_deleted} lines)\n")

    changed_modules = set()
    for cf in changed_files:
        for path in graph.files:
            if path.endswith(cf.path) or cf.path.endswith(path):
                mod = clustering.get(path)
                if mod:
                    changed_modules.add(mod)
    if changed_modules:
        lines.append(f"**Modules affected:** {', '.join(sorted(changed_modules))}\n")

    lines.append("### Changed Files\n")
    lines.append("| File | Status | +/- | Module |")
    lines.append("|------|--------|-----|--------|")
    for cf in changed_files:
        mod = ""
        for path in graph.files:
            if path.endswith(cf.path) or cf.path.endswith(path):
                mod = clustering.get(path, "")
                break
        lines.append(f"| `{cf.path}` | {cf.status} | "
                     f"+{cf.lines_added} -{cf.lines_deleted} | {mod} |")
    lines.append("")

    if blast.changed_functions:
        lines.append("### Functions Modified\n")
        for fn in blast.changed_functions:
            lines.append(f"- `{fn}()`")
        lines.append("")

    # Blast radius (callers + callees)
    n_impacted = len(blast.impacted_functions) + len(blast.impacted_callees)
    if n_impacted > 0:
        lines.append("### Impact Analysis\n")
        lines.append(f"- **Blast radius (callers):** {len(blast.impacted_functions)} functions")
        if blast.impacted_callees:
            lines.append(f"- **Blast radius (callees):** {len(blast.impacted_callees)} functions")
        lines.append(f"- **Files in blast zone:** {len(blast.impacted_files)}")
        lines.append(f"- **Modules in blast zone:** {len(blast.impacted_modules)}")
        lines.append("")

        lines.append("<details><summary>Impacted call paths (callers)</summary>\n")
        for imp in blast.impacted_functions[:20]:
            chain = " → ".join(imp.path)
            lines.append(f"- `{imp.name}()` (distance {imp.distance}): {chain}")
        lines.append("\n</details>\n")
        if blast.impacted_callees:
            lines.append("<details><summary>Impacted downstream (callees)</summary>\n")
            for imp in blast.impacted_callees[:15]:
                chain = " → ".join(imp.path)
                lines.append(f"- `{imp.name}()`: {chain}")
            lines.append("\n</details>\n")

    if checks.score >= 80:
        emoji = "✅"
    elif checks.score >= 60:
        emoji = "⚠️"
    else:
        emoji = "❌"
    lines.append(f"### Review Readiness: {emoji} {checks.score}/100\n")

    if recommended_tests:
        lines.append("### Recommended tests to run\n")
        seen_cmds: set[str] = set()
        for rec in recommended_tests[:15]:
            cmd = getattr(rec, "command", str(rec))
            if cmd not in seen_cmds:
                seen_cmds.add(cmd)
                fn = getattr(rec, "function_covered", "")
                lines.append(f"- `{cmd}`" + (f"  _(covers {fn})_" if fn else ""))
        lines.append("")

    if checks.co_change_warnings:
        lines.append(f"**Co-change warnings ({len(checks.co_change_warnings)}):**")
        for w in checks.co_change_warnings[:5]:
            lines.append(f"- `{w.changed_file}` usually changes with `{w.expected_file}` ({w.co_change_frequency:.0%})")
            if getattr(w, "evidence", None):
                for e in w.evidence[:2]:
                    lines.append(f"  - {e}")
        lines.append("")

    if checks.missing_test_warnings:
        lines.append(f"**Missing tests ({len(checks.missing_test_warnings)}):**")
        for w in checks.missing_test_warnings[:5]:
            lines.append(f"- `{w.function}()` in `{w.file}`")
            if getattr(w, "evidence", None):
                for e in w.evidence[:1]:
                    lines.append(f"  - {e}")
        lines.append("")

    if checks.quality_issues:
        lines.append(f"**Quality issues ({len(checks.quality_issues)}):**")
        for q in checks.quality_issues[:10]:
            lines.append(f"- `{q.file}:{q.line}`: {q.detail}")
            if getattr(q, "evidence", None):
                for e in q.evidence[:1]:
                    lines.append(f"  - {e}")
        lines.append("")

    if checks.security_warnings:
        lines.append(f"**Security warnings ({len(checks.security_warnings)}):**")
        for w in checks.security_warnings[:10]:
            lines.append(f"- [{w.severity}] `{w.file}:{w.line}`: {w.detail}")
            if getattr(w, "evidence", None):
                for e in w.evidence[:1]:
                    lines.append(f"  - {e}")
        lines.append("")

    return "\n".join(lines) + "\n"


def _strip_dim(s: str) -> str:
    """Remove rich [dim] tags for plain markdown."""
    import re
    return re.sub(r'\[/?dim\]', '', s)


def generate_pr_summary_plain(
    graph: CodeGraph,
    changed_files: list[ChangedFile],
    blast: BlastRadiusResult,
    checks: CheckResult,
    recommended_tests: list | None = None,
) -> str:
    """Same as generate_pr_summary but without rich markup (for CI/PR body)."""
    raw = generate_pr_summary(graph, changed_files, blast, checks, recommended_tests)
    return _strip_dim(raw)
