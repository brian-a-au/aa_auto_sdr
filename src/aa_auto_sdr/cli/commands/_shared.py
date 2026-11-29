"""Shared helpers for CLI command modules.

Currently exposes `resolve_snapshot_dir`, used by `generate`, `batch`, and
`watch` to settle the snapshot directory from `--snapshot-dir` / `--profile`.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def resolve_snapshot_dir(ns: argparse.Namespace, *, write: bool = False) -> Path:
    """Pick the snapshot directory: --snapshot-dir > active profile > 'default' profile.

    Precedence:
      1. Explicit `--snapshot-dir <path>` flag (any string truthy → that path).
      2. `~/.aa/orgs/<--profile>/snapshots` when a profile is set.
      3. `~/.aa/orgs/default/snapshots` as the final fallback.

    The fallback to a `"default"` profile means `--git-commit` without
    `--profile` resolves to a valid snapshot dir instead of erroring out.

    Pass `write=True` when the caller writes into the folder, so that a
    profile folder with a name that breaks the name rule is refused.
    """
    explicit = getattr(ns, "snapshot_dir", None)
    if explicit:
        return Path(explicit)
    from aa_auto_sdr.core import profiles

    return profiles.snapshot_dir(getattr(ns, "profile", None) or "default", write=write)
