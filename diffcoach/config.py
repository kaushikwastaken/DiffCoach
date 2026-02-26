"""Load .diffcoach.yml policy config from repo root."""

from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Default scoring weights (used when not in config)
DEFAULT_SCORING = {
    "impacted_functions_20": 20,
    "impacted_functions_10": 10,
    "impacted_functions_5": 5,
    "co_change_per_warning": 5,
    "co_change_max": 15,
    "missing_test_per_warning": 5,
    "missing_test_max": 20,
    "merge_marker": 15,
    "debug_print": 3,
    "todo": 2,
    "security_critical": 25,
    "security_high": 10,
    "security_medium": 3,
    "large_diff_500": 10,
    "large_diff_200": 5,
}


@dataclass
class DiffCoachConfig:
    """Policy and scoring configuration."""

    # Block push if score drops below this (None = never block by score)
    block_below_score: int | None = 60
    # Block push if any of these severities appear (e.g. ["critical"])
    block_severities: list[str] = field(default_factory=lambda: ["critical"])
    # Minimum score to pass (for display; block uses block_below_score)
    min_score_pass: int = 80
    # Which checks to run
    checks: dict[str, bool] = field(
        default_factory=lambda: {
            "co_change": True,
            "missing_tests": True,
            "quality": True,
            "security": True,
        }
    )
    # Scoring weights (penalties); keys match DEFAULT_SCORING
    scoring: dict[str, int | float] = field(default_factory=dict)
    # Security: file globs or paths to allowlist (no security warnings for these)
    security_allowlist: list[str] = field(default_factory=list)
    # Co-change minimum frequency
    co_change_min_frequency: float = 0.5
    # Blast radius: include callees (downstream) and module boundary
    blast_include_callees: bool = True
    blast_include_module_boundary: bool = True
    blast_callee_max_depth: int = 5
    # Optional: path to calibration weights JSON (relative to repo root)
    calibration_weights_path: str | None = None

    def get_scoring(self) -> dict[str, int | float]:
        """Return merged scoring weights (config overrides defaults)."""
        out = dict(DEFAULT_SCORING)
        out.update(self.scoring)
        return out

    def is_path_allowlisted(self, file_path: str) -> bool:
        """Check if path is in security allowlist (glob or suffix match)."""
        import fnmatch
        for pattern in self.security_allowlist:
            if fnmatch.fnmatch(file_path, pattern):
                return True
            if file_path.endswith(pattern.lstrip("*")):
                return True
        return False


def _deep_merge(base: dict, override: dict) -> dict:
    """Shallow merge; no recursive dict merge."""
    out = dict(base)
    for k, v in override.items():
        out[k] = v
    return out


def load_config(directory: str) -> DiffCoachConfig:
    """Load config from directory (repo root). Looks for .diffcoach.yml or .diffcoach.yaml."""
    root = Path(directory).resolve()
    for name in (".diffcoach.yml", ".diffcoach.yaml"):
        path = root / name
        if path.is_file():
            return _parse_config_file(path)
    return DiffCoachConfig()


def _parse_config_file(path: Path) -> DiffCoachConfig:
    """Parse a single config file. Requires PyYAML for .diffcoach.yml."""
    try:
        import yaml
    except ImportError as e:
        raise ImportError(
            "DiffCoach config (.diffcoach.yml) requires PyYAML. Install with: pip install pyyaml"
        ) from e
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except Exception:
        return DiffCoachConfig()

    if not isinstance(raw, dict):
        return DiffCoachConfig()

    block_below = raw.get("block_below_score")
    if block_below is not None:
        block_below = int(block_below)

    block_sev = raw.get("block_severities")
    if isinstance(block_sev, list):
        block_sev = [str(s) for s in block_sev]
    else:
        block_sev = ["critical"]

    checks = raw.get("checks")
    if isinstance(checks, dict):
        checks = {k: bool(v) for k, v in checks.items()}
    else:
        checks = {
            "co_change": True,
            "missing_tests": True,
            "quality": True,
            "security": True,
        }

    scoring = raw.get("scoring")
    if isinstance(scoring, dict):
        scoring = {k: _num(v) for k, v in scoring.items()}
    else:
        scoring = {}

    allowlist = raw.get("security_allowlist")
    if isinstance(allowlist, list):
        allowlist = [str(x) for x in allowlist]
    else:
        allowlist = []

    blast = raw.get("blast") or {}
    cal_path = raw.get("calibration_weights_path")
    calibration_weights_path = str(cal_path).strip() or None if cal_path is not None else None
    return DiffCoachConfig(
        block_below_score=block_below if block_below is not None else 60,
        block_severities=block_sev,
        min_score_pass=int(raw.get("min_score_pass", 80)),
        checks=checks,
        scoring=scoring,
        security_allowlist=allowlist,
        co_change_min_frequency=float(raw.get("co_change_min_frequency", 0.5)),
        blast_include_callees=bool(blast.get("include_callees", True)),
        blast_include_module_boundary=bool(blast.get("include_module_boundary", True)),
        blast_callee_max_depth=int(blast.get("callee_max_depth", 5)),
        calibration_weights_path=calibration_weights_path,
    )


def _num(v: Any) -> int | float:
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return int(v)
        except ValueError:
            return float(v)
    return 0
