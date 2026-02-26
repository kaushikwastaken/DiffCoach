"""DiffCoach CLI commands."""

from __future__ import annotations
import subprocess
import sys

import click
from rich.console import Console
from rich.table import Table

console = Console()


def _get_diff_text(directory: str, base: str | None) -> str:
    """Get diff text based on available changes."""
    from .diff_parser import get_staged_diff, get_head_diff, get_working_diff

    diff = get_staged_diff(directory)
    if diff.strip():
        return diff
    diff = get_working_diff(directory)
    if diff.strip():
        return diff
    if base:
        diff = get_head_diff(directory, base)
        if diff.strip():
            return diff
    return get_head_diff(directory, "HEAD~1")


def _get_base_ref(directory: str, base: str | None) -> str:
    if base:
        return base
    return "HEAD~1"


def _load_calibration_if_configured(directory: str, config) -> dict[str, float] | None:
    """Load calibration weights from config path if set; return None otherwise."""
    path = getattr(config, "calibration_weights_path", None) if config else None
    if not path:
        return None
    from pathlib import Path
    from .calibration import load_calibration_weights
    p = Path(path)
    if not p.is_absolute():
        p = Path(directory) / p
    if not p.is_file():
        return None
    return load_calibration_weights(str(p))


@click.group()
@click.version_option(version="0.1.0")
def diffcoach():
    """DiffCoach — Pre-push code change analyzer."""


@diffcoach.command()
@click.argument("directory", default=".")
@click.option("--base", default=None, help="Base commit to diff against (default: HEAD~1)")
@click.option("--max-depth", default=10, help="Maximum call chain depth")
@click.option("--no-callees", is_flag=True, help="Disable callee (downstream) tracing")
@click.option("--no-cache", is_flag=True, help="Ignore cache")
def blast(directory: str, base: str | None, max_depth: int, no_callees: bool, no_cache: bool):
    """Analyze the blast radius of current changes."""
    from .diff_parser import parse_diff
    from .blast_radius import compute_blast_radius
    from .config import load_config
    from codemap import run_scanner

    config = load_config(directory)
    graph = run_scanner(directory)

    diff_text = _get_diff_text(directory, base)
    if not diff_text.strip():
        console.print("[dim]No changes detected.[/dim]")
        return

    changed_files = parse_diff(diff_text)
    if not changed_files:
        console.print("[dim]No parseable changes found.[/dim]")
        return

    base_ref = _get_base_ref(directory, base)
    result = compute_blast_radius(
        graph,
        changed_files,
        max_depth=max_depth,
        include_callees=config.blast_include_callees and not no_callees,
        include_module_boundary=config.blast_include_module_boundary,
        callee_max_depth=config.blast_callee_max_depth,
        repo_path=directory,
        base_ref=base_ref,
    )

    console.print("\n[bold]DiffCoach: Blast Radius Analysis[/bold]\n")
    console.print(f"  [bold]Changed files:[/bold] {len(result.changed_files)}")
    for cf in result.changed_files:
        status_color = {"modified": "yellow", "added": "green",
                       "deleted": "red", "renamed": "blue"}.get(cf.status, "dim")
        console.print(f"    [{status_color}]{cf.status}[/{status_color}]  {cf.path}  "
                      f"[dim](+{cf.lines_added} -{cf.lines_deleted})[/dim]")

    console.print(f"\n  [bold]Changed functions:[/bold] {len(result.changed_functions)}")
    for fn in result.changed_functions:
        console.print(f"    {fn}()")

    console.print(f"\n  [bold]Total blast radius:[/bold]")
    console.print(f"    Impacted functions (callers): [yellow]{len(result.impacted_functions)}[/yellow]")
    console.print(f"    Impacted functions (callees): [yellow]{len(result.impacted_callees)}[/yellow]")
    console.print(f"    Impacted files: [yellow]{len(result.impacted_files)}[/yellow]")
    console.print(f"    Impacted modules: [yellow]{len(result.impacted_modules)}[/yellow]")
    console.print(f"    Lines changed: {result.total_changed_lines}")

    if result.impacted_functions:
        console.print(f"\n  [bold]Impacted call chains (callers):[/bold]")
        table = Table(show_header=True)
        table.add_column("Function", style="bold")
        table.add_column("File", style="dim")
        table.add_column("Dist", justify="right")
        table.add_column("Chain", style="dim")
        for imp in result.impacted_functions[:30]:
            chain = " → ".join(imp.path)
            table.add_row(f"{imp.name}()", imp.file, str(imp.distance), chain)
        console.print(table)

    if result.impacted_callees:
        console.print(f"\n  [bold]Impacted downstream (callees):[/bold]")
        for imp in result.impacted_callees[:15]:
            chain = " → ".join(imp.path)
            console.print(f"    [dim]{imp.name}()[/dim] in {imp.file}: {chain}")
    console.print()


@diffcoach.command("check")
@click.argument("directory", default=".")
@click.option("--base", default=None, help="Base commit to diff against")
@click.option("--no-cache", is_flag=True, help="Ignore cache")
def check(directory: str, base: str | None, no_cache: bool):
    """Run the full pre-push analysis with all checks."""
    from .diff_parser import parse_diff
    from .blast_radius import compute_blast_radius
    from .checks import run_all_checks
    from .config import load_config
    from .cache import cache_key, get_cached, set_cached
    from .test_impact import recommend_tests
    from codemap import run_scanner, try_git_analysis

    config = load_config(directory)
    diff_text = _get_diff_text(directory, base)
    if not diff_text.strip():
        console.print("[dim]No changes detected.[/dim]")
        return

    changed_files = parse_diff(diff_text)
    if not changed_files:
        console.print("[dim]No parseable changes found.[/dim]")
        return

    base_ref = _get_base_ref(directory, base)
    key = cache_key(directory, diff_text, base_ref)
    if not no_cache:
        cached = get_cached(key, directory)
        if cached is not None:
            console.print("\n[bold]DiffCoach: Pre-Push Check[/bold] [dim](cached)[/dim]\n")
            console.print(f"  Review Readiness Score: [bold]{cached.get('score', 0)}/100[/bold]\n")
            for line in cached.get("summary_lines", []):
                console.print(f"  {line}")
            console.print()
            if config.block_below_score is not None and cached.get("score", 100) < config.block_below_score:
                sys.exit(1)
            if cached.get("blocked"):
                sys.exit(1)
            return

    graph = run_scanner(directory)
    git_data = try_git_analysis(directory)

    blast = compute_blast_radius(
        graph,
        changed_files,
        include_callees=config.blast_include_callees,
        include_module_boundary=config.blast_include_module_boundary,
        callee_max_depth=config.blast_callee_max_depth,
        repo_path=directory,
        base_ref=base_ref,
    )
    calibration_weights = _load_calibration_if_configured(directory, config)
    result = run_all_checks(
        graph, diff_text, changed_files, blast, git_data, config=config,
        calibration_weights=calibration_weights,
    )
    recommended_tests = recommend_tests(graph, blast)

    if result.score >= 80:
        score_color = "green"
    elif result.score >= 60:
        score_color = "yellow"
    else:
        score_color = "red"

    console.print(f"\n[bold]DiffCoach: Pre-Push Check[/bold]\n")
    console.print(f"  Review Readiness Score: [{score_color} bold]{result.score}/100[/{score_color} bold]\n")
    console.print(f"  Changed: {len(changed_files)} files, {blast.total_changed_lines} lines")
    console.print(f"  Blast radius: {len(blast.impacted_functions)} callers, "
                  f"{len(blast.impacted_callees)} callees, "
                  f"{len(blast.impacted_files)} files, {len(blast.impacted_modules)} modules")

    if recommended_tests:
        console.print(f"\n  [bold]Recommended tests to run:[/bold]")
        seen: set[str] = set()
        for rec in recommended_tests[:10]:
            if rec.command not in seen:
                seen.add(rec.command)
                console.print(f"    [dim]$[/dim] {rec.command}")

    if result.co_change_warnings:
        console.print(f"\n  [yellow bold]Co-change warnings ({len(result.co_change_warnings)}):[/yellow bold]")
        for w in result.co_change_warnings[:10]:
            console.print(f"    {w.changed_file} usually changes with {w.expected_file} ({w.co_change_frequency:.0%})")
            for e in getattr(w, "evidence", [])[:1]:
                console.print(f"      [dim]{e}[/dim]")

    if result.missing_test_warnings:
        console.print(f"\n  [yellow bold]Missing tests ({len(result.missing_test_warnings)}):[/yellow bold]")
        for w in result.missing_test_warnings:
            console.print(f"    {w.function}() in {w.file}")
            for e in getattr(w, "evidence", [])[:1]:
                console.print(f"      [dim]{e}[/dim]")

    if result.quality_issues:
        console.print(f"\n  [yellow bold]Quality issues ({len(result.quality_issues)}):[/yellow bold]")
        for q in result.quality_issues[:20]:
            icon = {"debug_print": "BUG", "todo": "NOTE", "merge_marker": "WARN"}.get(q.pattern, "-")
            console.print(f"    [{icon}] {q.file}:{q.line}: {q.detail}")
            for e in getattr(q, "evidence", [])[:1]:
                console.print(f"      [dim]{e}[/dim]")

    if result.security_warnings:
        console.print(f"\n  [red bold]Security warnings ({len(result.security_warnings)}):[/red bold]")
        for w in result.security_warnings[:20]:
            sev_color = {"critical": "red bold", "high": "red", "medium": "yellow", "low": "dim"}.get(w.severity, "dim")
            console.print(f"    [{sev_color}][{w.severity.upper()}][/{sev_color}] {w.file}:{w.line}: {w.detail} [dim]({w.category})[/dim]")
            for e in getattr(w, "evidence", [])[:1]:
                console.print(f"      [dim]{e}[/dim]")

    blocked = False
    if config.block_below_score is not None and result.score < config.block_below_score:
        blocked = True
        console.print(f"\n  [red]Blocked: score {result.score} below threshold {config.block_below_score}[/red]")
    if config.block_severities and any(w.severity in config.block_severities for w in result.security_warnings):
        blocked = True
        console.print(f"  [red]Blocked: security severity in {config.block_severities}[/red]")

    set_cached(key, directory, {
        "score": result.score,
        "blocked": blocked,
        "summary_lines": [
            f"Changed: {len(changed_files)} files, {blast.total_changed_lines} lines",
            f"Blast: {len(blast.impacted_functions)} callers, {len(blast.impacted_callees)} callees",
        ],
    })

    console.print()
    if blocked:
        console.print("  [red bold]✗ Push blocked by policy[/red bold]")
        sys.exit(1)
    if result.score >= 80:
        console.print("  [green bold]✓ Ready for review[/green bold]")
    elif result.score >= 60:
        console.print("  [yellow bold]⚠ Review with caution[/yellow bold]")
    else:
        console.print("  [red bold]✗ Needs attention before review[/red bold]")
    console.print()


@diffcoach.command("summary")
@click.argument("directory", default=".")
@click.option("--base", default=None, help="Base commit to diff against")
@click.option("--clipboard", is_flag=True, help="Copy summary to clipboard")
@click.option("--output", "-o", default=None, help="Write summary to file")
def summary(directory: str, base: str | None, clipboard: bool, output: str | None):
    """Generate a PR description from the current changes."""
    from .diff_parser import parse_diff
    from .blast_radius import compute_blast_radius
    from .checks import run_all_checks
    from .summary import generate_pr_summary
    from .config import load_config
    from .test_impact import recommend_tests
    from codemap import run_scanner, try_git_analysis

    config = load_config(directory)
    graph = run_scanner(directory)
    git_data = try_git_analysis(directory)

    diff_text = _get_diff_text(directory, base)
    if not diff_text.strip():
        console.print("[dim]No changes detected.[/dim]")
        return

    changed_files = parse_diff(diff_text)
    if not changed_files:
        console.print("[dim]No parseable changes found.[/dim]")
        return

    base_ref = _get_base_ref(directory, base)
    blast = compute_blast_radius(
        graph,
        changed_files,
        include_callees=config.blast_include_callees,
        include_module_boundary=config.blast_include_module_boundary,
        callee_max_depth=config.blast_callee_max_depth,
        repo_path=directory,
        base_ref=base_ref,
    )
    calibration_weights = _load_calibration_if_configured(directory, config)
    checks = run_all_checks(
        graph, diff_text, changed_files, blast, git_data, config=config,
        calibration_weights=calibration_weights,
    )
    recommended_tests = recommend_tests(graph, blast)
    md = generate_pr_summary(graph, changed_files, blast, checks, recommended_tests)

    if output:
        from pathlib import Path
        Path(output).write_text(md)
        console.print(f"[green]Summary written to {output}[/green]")
    elif clipboard:
        try:
            proc = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
            proc.communicate(md.encode())
            console.print("[green]Summary copied to clipboard.[/green]")
        except FileNotFoundError:
            try:
                proc = subprocess.Popen(["xclip", "-selection", "clipboard"], stdin=subprocess.PIPE)
                proc.communicate(md.encode())
                console.print("[green]Summary copied to clipboard.[/green]")
            except FileNotFoundError:
                console.print("[yellow]No clipboard utility found. Printing to stdout instead.[/yellow]\n")
                console.print(md)
    else:
        console.print(md)


@diffcoach.command("hook")
@click.argument("action", type=click.Choice(["install", "uninstall"]))
@click.argument("directory", default=".")
def hook(action: str, directory: str):
    """Install or uninstall the DiffCoach pre-push git hook."""
    from .hook import install_hook, uninstall_hook

    if action == "install":
        ok, msg = install_hook(directory)
    else:
        ok, msg = uninstall_hook(directory)

    if ok:
        console.print(f"[green]{msg}[/green]")
    else:
        console.print(f"[red]{msg}[/red]")
        sys.exit(1)


@diffcoach.command("calibrate")
@click.argument("directory", default=".")
@click.option("--output", "-o", default=".diffcoach/weights.json", help="Output path for weights JSON")
def calibrate(directory: str, output: str):
    """Compute history-calibrated file risk weights from git (bug-fix frequency)."""
    from .calibration import run_calibration

    weights = run_calibration(directory, output_path=output)
    console.print(f"[green]Calibrated {len(weights)} file weights → {output}[/green]")
    for path, w in sorted(weights.items(), key=lambda x: -x[1])[:10]:
        console.print(f"  [dim]{path}[/dim]  {w}")


@diffcoach.command("cache-clear")
@click.argument("directory", default=".")
def cache_clear(directory: str):
    """Clear the DiffCoach result cache for this repo."""
    from .cache import clear_cache

    clear_cache(directory)
    console.print("[green]Cache cleared.[/green]")
