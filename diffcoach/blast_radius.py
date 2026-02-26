"""Blast radius analysis — trace impact of changes through the call graph."""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass, field

from codemap.graph_model import CodeGraph
from codemap.clustering import cluster_modules, get_module_files
from .diff_parser import ChangedFile


@dataclass
class ImpactedFunction:
    name: str
    file: str
    distance: int       # hops from changed function (positive = caller, negative = callee)
    path: list[str]     # call chain from changed function
    direction: str = "caller"  # "caller" or "callee"


@dataclass
class BlastRadiusResult:
    changed_files: list[ChangedFile]
    changed_functions: list[str]
    impacted_functions: list[ImpactedFunction]
    impacted_callees: list[ImpactedFunction]  # downstream impact
    impacted_files: set[str]
    impacted_modules: set[str]
    total_changed_lines: int


def find_changed_functions(
    graph: CodeGraph,
    changed_files: list[ChangedFile],
    repo_path: str | None = None,
    base_ref: str | None = None,
) -> list[str]:
    """Identify which functions were modified. Uses AST for .py when repo_path/base_ref given."""
    changed_fns: list[str] = []

    for cf in changed_files:
        fnode = None
        for path, node in graph.files.items():
            if path.endswith(cf.path) or cf.path.endswith(path):
                fnode = node
                break

        if not fnode:
            continue

        # Python: try AST-based for precision
        if cf.path.endswith(".py") and repo_path and base_ref:
            try:
                from .diff_ast import python_changed_symbols
                ast_names = python_changed_symbols(repo_path, base_ref, cf.path, None)
                for name in ast_names:
                    if name not in changed_fns:
                        # only count if graph has it as function/method
                        for d in fnode.definitions:
                            if d.kind in ("function", "method") and d.name == name:
                                changed_fns.append(name)
                                break
            except Exception:
                pass

        # Hunk-overlap fallback (all languages + Python when AST skipped)
        for hunk in cf.hunks:
            hunk_start = hunk.new_start
            hunk_end = hunk.new_start + hunk.new_count
            for sym_def in fnode.definitions:
                if sym_def.kind != "function" and sym_def.kind != "method":
                    continue
                if sym_def.line <= hunk_end and sym_def.end_line >= hunk_start:
                    if sym_def.name not in changed_fns:
                        changed_fns.append(sym_def.name)

        if cf.status in ("added", "deleted"):
            for sym_def in fnode.definitions:
                if sym_def.kind in ("function", "method") and sym_def.name not in changed_fns:
                    changed_fns.append(sym_def.name)

    return changed_fns


def _trace_callers(
    graph: CodeGraph,
    changed_fns: list[str],
    max_depth: int,
) -> tuple[dict[str, ImpactedFunction], set[str]]:
    """BFS upward through callers. Returns (name -> ImpactedFunction), set of file paths."""
    impacted: dict[str, ImpactedFunction] = {}
    impacted_files: set[str] = set()

    for start_fn in changed_fns:
        queue: deque[tuple[str, int, list[str]]] = deque()
        queue.append((start_fn, 0, [start_fn]))
        visited = {start_fn}

        while queue:
            fn_name, dist, path = queue.popleft()

            if dist > 0 and fn_name not in impacted:
                fn_file = ""
                defs = graph.def_index.get(fn_name, [])
                if defs:
                    fn_file = defs[0][0]
                for edge in graph.call_edges:
                    if edge.callee == fn_name:
                        fn_file = edge.caller_file
                        break
                impacted[fn_name] = ImpactedFunction(
                    name=fn_name,
                    file=fn_file,
                    distance=dist,
                    path=path,
                    direction="caller",
                )
                if fn_file:
                    impacted_files.add(fn_file)

            if dist >= max_depth:
                continue

            for edge in graph.call_edges:
                if edge.callee == fn_name and edge.caller not in visited:
                    visited.add(edge.caller)
                    queue.append((edge.caller, dist + 1, path + [edge.caller]))

    return impacted, impacted_files


def _trace_callees(
    graph: CodeGraph,
    changed_fns: list[str],
    max_depth: int,
) -> list[ImpactedFunction]:
    """BFS downward through callees (downstream impact)."""
    result: list[ImpactedFunction] = []
    seen: set[str] = set()

    for start_fn in changed_fns:
        queue: deque[tuple[str, int, list[str]]] = deque()
        queue.append((start_fn, 0, [start_fn]))
        visited = {start_fn}

        while queue:
            fn_name, dist, path = queue.popleft()

            if dist > 0 and fn_name not in seen:
                seen.add(fn_name)
                fn_file = ""
                defs = graph.def_index.get(fn_name, [])
                if defs:
                    fn_file = defs[0][0]
                for edge in graph.call_edges:
                    if edge.caller == fn_name:
                        fn_file = edge.callee_file
                        break
                result.append(ImpactedFunction(
                    name=fn_name,
                    file=fn_file,
                    distance=-dist,  # negative = callee
                    path=path,
                    direction="callee",
                ))

            if dist >= max_depth:
                continue

            for edge in graph.callees_of.get(fn_name, []):
                callee = edge.callee
                if callee not in visited:
                    visited.add(callee)
                    queue.append((callee, dist + 1, path + [callee]))

    return sorted(result, key=lambda x: (x.distance, x.name))


def _module_boundary_impact(
    graph: CodeGraph,
    changed_file_paths: set[str],
    clustering: dict[str, str],
    mod_files: dict[str, list[str]],
) -> tuple[set[str], set[str]]:
    """Files (and their modules) in *other* modules that depend on changed files."""
    changed_modules = {clustering.get(f, "") for f in changed_file_paths if clustering.get(f)}
    extra_files: set[str] = set()
    extra_modules: set[str] = set()

    for path in changed_file_paths:
        # reverse deps: who depends on this file?
        for dependant in graph.reverse_dep.get(path, []):
            if dependant in changed_file_paths:
                continue
            mod = clustering.get(dependant, "")
            if mod and mod not in changed_modules:
                extra_files.add(dependant)
                extra_modules.add(mod)

    return extra_files, extra_modules


def compute_blast_radius(
    graph: CodeGraph,
    changed_files: list[ChangedFile],
    max_depth: int = 10,
    include_callees: bool = True,
    include_module_boundary: bool = True,
    callee_max_depth: int = 5,
    repo_path: str | None = None,
    base_ref: str | None = None,
) -> BlastRadiusResult:
    """
    Trace impact: callers (upstream), optional callees (downstream), and module boundary.
    """
    changed_fns = find_changed_functions(graph, changed_files, repo_path, base_ref)
    clustering = cluster_modules(graph)
    mod_files = get_module_files(clustering)

    impacted, impacted_files = _trace_callers(graph, changed_fns, max_depth)

    for cf in changed_files:
        for path in graph.files:
            if path.endswith(cf.path) or cf.path.endswith(path):
                impacted_files.add(path)
                break

    impacted_modules = {clustering.get(f, "Unknown") for f in impacted_files}

    # Callees (downstream)
    impacted_callees_list: list[ImpactedFunction] = []
    if include_callees and callee_max_depth > 0:
        impacted_callees_list = _trace_callees(graph, changed_fns, callee_max_depth)
        for imp in impacted_callees_list:
            if imp.file:
                impacted_files.add(imp.file)
                impacted_modules.add(clustering.get(imp.file, "Unknown"))

    # Module boundary: other modules that depend on changed files
    if include_module_boundary:
        changed_paths = set()
        for cf in changed_files:
            for path in graph.files:
                if path.endswith(cf.path) or cf.path.endswith(path):
                    changed_paths.add(path)
                    break
        extra_files, extra_modules = _module_boundary_impact(
            graph, changed_paths, clustering, mod_files
        )
        impacted_files |= extra_files
        impacted_modules |= extra_modules

    total_changed = sum(cf.lines_added + cf.lines_deleted for cf in changed_files)
    sorted_impacted = sorted(impacted.values(), key=lambda x: (x.distance, x.name))

    return BlastRadiusResult(
        changed_files=changed_files,
        changed_functions=changed_fns,
        impacted_functions=sorted_impacted,
        impacted_callees=impacted_callees_list,
        impacted_files=impacted_files,
        impacted_modules=impacted_modules,
        total_changed_lines=total_changed,
    )
