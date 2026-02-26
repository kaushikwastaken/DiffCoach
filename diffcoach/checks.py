"""DiffCoach quality checks — co-change warnings, missing tests,
complexity delta, diff quality patterns, and review readiness score."""

from __future__ import annotations
import re
from dataclasses import dataclass, field
from codemap.graph_model import CodeGraph
from codemap.git_model import GitData
from .diff_parser import ChangedFile
from .blast_radius import BlastRadiusResult
from .config import DEFAULT_SCORING, DiffCoachConfig


@dataclass
class CoChangeWarning:
    changed_file: str
    expected_file: str
    co_change_frequency: float
    co_change_count: int
    confidence: float = 1.0
    evidence: list[str] = field(default_factory=list)


@dataclass
class MissingTestWarning:
    function: str
    file: str
    confidence: float = 0.85
    evidence: list[str] = field(default_factory=list)


@dataclass
class DiffQualityIssue:
    file: str
    line: int | None
    pattern: str
    detail: str
    confidence: float = 1.0
    evidence: list[str] = field(default_factory=list)


@dataclass
class SecurityWarning:
    file: str
    line: int | None
    category: str
    severity: str
    detail: str
    confidence: float = 0.9
    evidence: list[str] = field(default_factory=list)


@dataclass
class CheckResult:
    co_change_warnings: list[CoChangeWarning] = field(default_factory=list)
    missing_test_warnings: list[MissingTestWarning] = field(default_factory=list)
    quality_issues: list[DiffQualityIssue] = field(default_factory=list)
    security_warnings: list[SecurityWarning] = field(default_factory=list)
    score: int = 100


def _lang_from_path(file_path: str) -> str:
    """Infer language from file path (extension) when graph is not available."""
    if not file_path:
        return ""
    if file_path.endswith(".py"):
        return "python"
    if file_path.endswith((".c", ".h", ".cc", ".cpp", ".cxx", ".hpp")):
        return "c"
    if file_path.endswith((".js", ".mjs", ".ts", ".tsx")):
        return "javascript"
    if file_path.endswith(".go"):
        return "go"
    if file_path.endswith(".rb"):
        return "ruby"
    if file_path.endswith((".java",)):
        return "java"
    if file_path.endswith(".rs"):
        return "rust"
    return ""


def _lang_for_path(graph: CodeGraph, file_path: str) -> str:
    for path, node in graph.files.items():
        if path.endswith(file_path) or file_path.endswith(path):
            return getattr(node, "language", "") or ""
    return _lang_from_path(file_path)


def check_co_changes(
    changed_files: list[ChangedFile],
    git_data: GitData | None,
    min_frequency: float = 0.5,
) -> list[CoChangeWarning]:
    """Warn about files that usually change together but weren't both changed."""
    if not git_data:
        return []

    changed_paths = {cf.path for cf in changed_files}
    warnings: list[CoChangeWarning] = []

    for pair in git_data.co_changes:
        if pair.frequency < min_frequency or pair.co_changes < 2:
            continue

        a_changed = any(pair.file_a.endswith(p) or p.endswith(pair.file_a) for p in changed_paths)
        b_changed = any(pair.file_b.endswith(p) or p.endswith(pair.file_b) for p in changed_paths)

        if a_changed and not b_changed:
            evidence = [
                f"Co-changed {pair.co_changes} times in history",
                f"Frequency {pair.frequency:.0%}",
            ]
            warnings.append(CoChangeWarning(
                changed_file=pair.file_a,
                expected_file=pair.file_b,
                co_change_frequency=pair.frequency,
                co_change_count=pair.co_changes,
                confidence=min(0.95, 0.5 + pair.frequency),
                evidence=evidence,
            ))
        elif b_changed and not a_changed:
            evidence = [
                f"Co-changed {pair.co_changes} times in history",
                f"Frequency {pair.frequency:.0%}",
            ]
            warnings.append(CoChangeWarning(
                changed_file=pair.file_b,
                expected_file=pair.file_a,
                co_change_frequency=pair.frequency,
                co_change_count=pair.co_changes,
                confidence=min(0.95, 0.5 + pair.frequency),
                evidence=evidence,
            ))

    return sorted(warnings, key=lambda w: w.co_change_frequency, reverse=True)


def check_missing_tests(
    blast: BlastRadiusResult,
    graph: CodeGraph,
) -> list[MissingTestWarning]:
    """Detect changed functions that lack corresponding test files."""
    warnings: list[MissingTestWarning] = []
    test_patterns = {"test_", "_test.", "tests/", "test/", "_test.c", "_test.py"}

    test_files = set()
    for path in graph.files:
        if any(pat in path.lower() for pat in test_patterns):
            test_files.add(path)

    for fn_name in blast.changed_functions:
        has_test = False
        test_name = f"test_{fn_name}"
        for tf in test_files:
            fnode = graph.files[tf]
            for ref in fnode.references:
                if ref.name == fn_name:
                    has_test = True
                    break
            for d in fnode.definitions:
                if d.name == test_name:
                    has_test = True
                    break
            if has_test:
                break

        if not has_test:
            defs = graph.def_index.get(fn_name, [])
            fn_file = defs[0][0] if defs else ""
            warnings.append(MissingTestWarning(
                function=fn_name,
                file=fn_file,
                confidence=0.85,
                evidence=[f"No test references {fn_name}()", f"Defined in {fn_file}"],
            ))

    return warnings


def check_diff_quality(
    diff_text: str,
    changed_files: list[ChangedFile],
) -> list[DiffQualityIssue]:
    """Scan diff content for quality issues."""
    issues: list[DiffQualityIssue] = []

    debug_patterns = [
        (r'printf\s*\(\s*"debug', "debug_print", "Debug printf found"),
        (r'console\.log\(', "debug_print", "console.log found"),
        (r'print\s*\(\s*"DEBUG', "debug_print", "Debug print found"),
        (r'fprintf\s*\(\s*stderr\s*,\s*"DEBUG', "debug_print", "Debug fprintf found"),
    ]
    todo_patterns = [
        (r'TODO[:\s]', "todo", "TODO comment"),
        (r'FIXME[:\s]', "todo", "FIXME comment"),
        (r'HACK[:\s]', "todo", "HACK comment"),
        (r'XXX[:\s]', "todo", "XXX marker"),
    ]
    marker_patterns = [(r'[<>=]{4,}', "merge_marker", "Possible merge conflict marker")]

    current_file = None
    line_num = 0

    for line in diff_text.split("\n"):
        if line.startswith("diff --git"):
            m = re.match(r'diff --git a/.* b/(.*)', line)
            if m:
                current_file = m.group(1)
                line_num = 0
            continue
        if line.startswith("@@"):
            m = re.match(r'@@ -\d+(?:,\d+)? \+(\d+)', line)
            if m:
                line_num = int(m.group(1)) - 1
            continue
        if line.startswith("+") and not line.startswith("+++"):
            line_num += 1
            content = line[1:]
            for pattern, ptype, detail in (debug_patterns + todo_patterns + marker_patterns):
                if re.search(pattern, content, re.IGNORECASE):
                    issues.append(DiffQualityIssue(
                        file=current_file or "",
                        line=line_num,
                        pattern=ptype,
                        detail=detail,
                        confidence=1.0,
                        evidence=[f"{current_file or '?'}:{line_num} — {detail}"],
                    ))
        elif not line.startswith("-"):
            line_num += 1

    return issues


# Language-specific security patterns: (lang, pattern, category, severity, detail)
# lang "" = all languages
_SECURITY_PATTERNS: list[tuple[str, str, str, str, str]] = [
    ("", r'(?:password|passwd|secret|api_key|apikey|token|auth_token)\s*[=:]\s*["\'][^"\']+["\']', "credential", "critical", "Hardcoded credential or secret"),
    ("", r'(?:AWS|AKIA|sk_live|sk_test|ghp_|gho_)\w{10,}', "credential", "critical", "Potential API key or token"),
    ("", r'-----BEGIN (?:RSA |EC )?PRIVATE KEY-----', "credential", "critical", "Private key in source code"),
    ("", r'\b(?:md5|MD5|sha1|SHA1)\s*\(', "crypto", "high", "Weak hash function (MD5/SHA1)"),
    ("", r'\bDES\b|\bRC4\b|\bBlowfish\b', "crypto", "high", "Weak encryption algorithm"),
    ("", r'\bECB\b', "crypto", "high", "Insecure block cipher mode (ECB)"),
    ("python", r'random\.random\(\)|random\.randint\s*\(', "crypto", "medium", "Non-cryptographic RNG"),
    ("javascript", r'Math\.random\(\)', "crypto", "medium", "Non-cryptographic RNG"),
    ("c", r'random\(\)|rand\(\)', "crypto", "medium", "Non-cryptographic RNG"),
    ("python", r'exec\s*\(|eval\s*\(', "injection", "high", "Dynamic code execution"),
    ("javascript", r'eval\s*\(', "injection", "high", "Dynamic code execution"),
    ("c", r'system\s*\(|sprintf\s*\(|strcpy\s*\(|strcat\s*\(|gets\s*\(', "unsafe", "high", "Unsafe C function"),
    ("javascript", r'\.innerHTML\s*=|document\.write\s*\(', "injection", "medium", "Potential XSS sink"),
    ("python", r'f".*SELECT|f".*INSERT|f".*DELETE', "injection", "high", "Potential SQL injection"),
    ("python", r'subprocess\.call\(.*shell\s*=\s*True', "injection", "high", "Shell injection risk"),
    ("", r'verify\s*=\s*False|VERIFY_SSL\s*=\s*False', "auth", "high", "SSL verification disabled"),
    ("", r'AllowAny|permit_all|@PermitAll|security\.off', "auth", "medium", "Permissive access control"),
    ("", r'chmod\s+777|0777', "auth", "high", "World-writable permissions"),
]


def check_security(
    diff_text: str,
    changed_files: list[ChangedFile],
    graph: CodeGraph | None = None,
    config: DiffCoachConfig | None = None,
) -> list[SecurityWarning]:
    """Scan diff for security-sensitive changes. Language-aware and allowlist-aware."""
    warnings: list[SecurityWarning] = []
    allowlist = getattr(config, "security_allowlist", None) or []

    def is_allowlisted(file_path: str) -> bool:
        if not allowlist:
            return False
        import fnmatch
        for p in allowlist:
            if fnmatch.fnmatch(file_path, p):
                return True
            if file_path.endswith(p.lstrip("*")):
                return True
        return False

    current_file = None
    line_num = 0

    for line in diff_text.split("\n"):
        if line.startswith("diff --git"):
            m = re.match(r'diff --git a/.* b/(.*)', line)
            if m:
                current_file = m.group(1)
                line_num = 0
            continue
        if line.startswith("@@"):
            m = re.match(r'@@ -\d+(?:,\d+)? \+(\d+)', line)
            if m:
                line_num = int(m.group(1)) - 1
            continue
        if line.startswith("+") and not line.startswith("+++"):
            line_num += 1
            content = line[1:]
            if current_file and is_allowlisted(current_file):
                continue
            if graph and current_file:
                lang = _lang_for_path(graph, current_file)
            else:
                lang = _lang_from_path(current_file or "")
            for pattern_lang, pattern, category, severity, detail in _SECURITY_PATTERNS:
                if pattern_lang and pattern_lang != lang:
                    continue
                if re.search(pattern, content, re.IGNORECASE):
                    conf = 0.95 if category == "credential" else 0.9
                    warnings.append(SecurityWarning(
                        file=current_file or "",
                        line=line_num,
                        category=category,
                        severity=severity,
                        detail=detail,
                        confidence=conf,
                        evidence=[f"{current_file or '?'}:{line_num} — {detail}"],
                    ))
        elif not line.startswith("-"):
            line_num += 1

    return warnings


def _paths_match(a: str, b: str) -> bool:
    """Check if two file paths refer to the same file (suffix match with separator guard)."""
    if a == b:
        return True
    if a.endswith("/" + b) or b.endswith("/" + a):
        return True
    return False


def compute_review_score(
    blast: BlastRadiusResult,
    co_change_warnings: list[CoChangeWarning],
    missing_tests: list[MissingTestWarning],
    quality_issues: list[DiffQualityIssue],
    security_warnings: list[SecurityWarning] | None = None,
    config: DiffCoachConfig | None = None,
    calibration_weights: dict[str, float] | None = None,
) -> int:
    """Compute a review readiness score from 0-100. Uses config scoring weights if provided.
    When calibration_weights is provided, applies a penalty for changed files with high risk weight."""
    weights = (config.get_scoring() if config else None) or DEFAULT_SCORING

    score = 100

    # History-calibrated file risk: penalty for changing high-risk files
    if calibration_weights and blast.changed_files:
        file_risk_penalty = 0.0
        for cf in blast.changed_files:
            w = calibration_weights.get(cf.path, 1.0)
            if w == 1.0:
                for key, val in calibration_weights.items():
                    if _paths_match(cf.path, key):
                        w = val
                        break
            file_risk_penalty += max(0.0, w - 1.0)
        score -= min(15, int(file_risk_penalty * 5))

    n_imp = len(blast.impacted_functions)
    if n_imp > 20:
        score -= int(weights.get("impacted_functions_20", 20))
    elif n_imp > 10:
        score -= int(weights.get("impacted_functions_10", 10))
    elif n_imp > 5:
        score -= int(weights.get("impacted_functions_5", 5))

    score -= min(int(weights.get("co_change_max", 15)), len(co_change_warnings) * int(weights.get("co_change_per_warning", 5)))
    score -= min(int(weights.get("missing_test_max", 20)), len(missing_tests) * int(weights.get("missing_test_per_warning", 5)))

    merge_markers = sum(1 for q in quality_issues if q.pattern == "merge_marker")
    debug_prints = sum(1 for q in quality_issues if q.pattern == "debug_print")
    todos = sum(1 for q in quality_issues if q.pattern == "todo")
    score -= merge_markers * int(weights.get("merge_marker", 15))
    score -= debug_prints * int(weights.get("debug_print", 3))
    score -= todos * int(weights.get("todo", 2))

    if security_warnings:
        critical = sum(1 for w in security_warnings if w.severity == "critical")
        high = sum(1 for w in security_warnings if w.severity == "high")
        medium = sum(1 for w in security_warnings if w.severity == "medium")
        score -= critical * int(weights.get("security_critical", 25))
        score -= high * int(weights.get("security_high", 10))
        score -= medium * int(weights.get("security_medium", 3))

    if blast.total_changed_lines > 500:
        score -= int(weights.get("large_diff_500", 10))
    elif blast.total_changed_lines > 200:
        score -= int(weights.get("large_diff_200", 5))

    return max(0, min(100, score))


def run_all_checks(
    graph: CodeGraph,
    diff_text: str,
    changed_files: list[ChangedFile],
    blast: BlastRadiusResult,
    git_data: GitData | None = None,
    config: DiffCoachConfig | None = None,
    calibration_weights: dict[str, float] | None = None,
) -> CheckResult:
    """Run all DiffCoach checks and return aggregated result."""
    checks_enabled = config.checks if config else {
        "co_change": True, "missing_tests": True, "quality": True, "security": True,
    }
    min_freq = config.co_change_min_frequency if config else 0.5

    co_change = check_co_changes(changed_files, git_data, min_frequency=min_freq) if checks_enabled.get("co_change", True) else []
    missing_tests = check_missing_tests(blast, graph) if checks_enabled.get("missing_tests", True) else []
    quality = check_diff_quality(diff_text, changed_files) if checks_enabled.get("quality", True) else []
    security = check_security(diff_text, changed_files, graph=graph, config=config) if checks_enabled.get("security", True) else []

    score = compute_review_score(
        blast, co_change, missing_tests, quality, security,
        config=config, calibration_weights=calibration_weights,
    )

    return CheckResult(
        co_change_warnings=co_change,
        missing_test_warnings=missing_tests,
        quality_issues=quality,
        security_warnings=security,
        score=score,
    )
