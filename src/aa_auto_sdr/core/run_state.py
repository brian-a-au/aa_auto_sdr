"""Caches in module state that live for one run of the CLI.

A plain `NAME = {}` in a module lasts as long as the process, so a second run in it
would use what the first one stored. `cli/main.py` calls `reset()` before each run."""

from __future__ import annotations

from typing import Any

_caches: list[dict[Any, Any]] = []


def run_cache() -> dict[Any, Any]:
    """A new empty dict that `reset()` clears."""
    cache: dict[Any, Any] = {}
    _caches.append(cache)
    return cache


def reset() -> None:
    for cache in _caches:
        cache.clear()
