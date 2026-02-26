"""Incremental cache for blast radius and check results keyed by repo + diff."""

from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Any


def _diff_hash(diff_text: str) -> str:
    return hashlib.sha256(diff_text.encode()).hexdigest()[:16]


def _cache_dir(directory: str) -> Path:
    root = Path(directory).resolve()
    d = root / ".diffcoach"
    d.mkdir(exist_ok=True)
    return d


def cache_key(directory: str, diff_text: str, base_ref: str | None = None) -> str:
    """Stable cache key for this repo + diff."""
    key = f"{Path(directory).resolve()!s}\n{_diff_hash(diff_text)}\n{base_ref or ''}"
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def get_cached(key: str, directory: str) -> dict[str, Any] | None:
    """Return cached analysis dict if valid; else None."""
    cache_file = _cache_dir(directory) / "cache.json"
    if not cache_file.exists():
        return None
    try:
        data = json.loads(cache_file.read_text())
        if data.get("key") != key:
            return None
        return data.get("result")
    except Exception:
        return None


def set_cached(key: str, directory: str, result: dict[str, Any]) -> None:
    """Write analysis result to cache."""
    cache_file = _cache_dir(directory) / "cache.json"
    payload = {"key": key, "result": result}
    cache_file.write_text(json.dumps(payload, indent=0))


def clear_cache(directory: str) -> None:
    """Remove .diffcoach/cache.json."""
    cache_file = _cache_dir(directory) / "cache.json"
    if cache_file.exists():
        cache_file.unlink()
