"""Snapshot resolver.

Token grammar (see v0.7 spec §4):

  <path>                             filesystem path to a JSON snapshot
  <rsid>@<timestamp-with-hyphens>    profile-scoped, exact match
  <rsid>@latest                      most-recent in profile dir
  <rsid>@previous                    second-most-recent in profile dir
  git:<ref>:<path-in-repo>           subprocess `git show`

Returns the validated envelope dict; the caller passes it to
snapshot.comparator.compare()."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aa_auto_sdr.core.exceptions import SnapshotError, SnapshotResolveError, SnapshotSchemaError
from aa_auto_sdr.core.json_io import parse_json, read_json
from aa_auto_sdr.snapshot.git import git_show
from aa_auto_sdr.snapshot.schema import validate_envelope

logger = logging.getLogger(__name__)


def resolve_snapshot(
    token: str,
    *,
    profile_snapshot_dir: Path | None,
    repo_root: Path | None,
) -> dict[str, Any]:
    """Resolve `token` to a validated snapshot envelope dict."""
    logger.debug(
        "resolve_snapshot start snapshot_spec=%s",
        token,
        extra={"snapshot_spec": str(token)},
    )
    try:
        env, resolved_path = _dispatch(
            token,
            profile_snapshot_dir=profile_snapshot_dir,
            repo_root=repo_root,
        )
    except SnapshotResolveError as exc:
        logger.error(
            "resolve_snapshot failed snapshot_spec=%s error_class=%s",
            token,
            type(exc).__name__,
            extra={
                "snapshot_spec": str(token),
                "error_class": type(exc).__name__,
            },
        )
        raise
    logger.debug(
        "resolve_snapshot ok snapshot_spec=%s output_path=%s",
        token,
        resolved_path,
        extra={
            "snapshot_spec": str(token),
            "output_path": resolved_path,
        },
    )
    return env


def _dispatch(
    token: str,
    *,
    profile_snapshot_dir: Path | None,
    repo_root: Path | None,
) -> tuple[dict[str, Any], str]:
    """Route `token` to the right resolver. Returns (envelope, resolved-path-string).

    The resolved-path string is the file path for path / @-spec tokens, or the
    full git: token for git refs (since there's no on-disk path)."""
    if token.startswith("git:"):
        env = _resolve_git(token, repo_root=repo_root)
        return env, token
    if "@" in token and not _looks_like_path(token):
        env, path = _resolve_rsid_at(token, profile_snapshot_dir=profile_snapshot_dir)
        return env, str(path)
    path = Path(os.path.expanduser(token))
    if os.path.exists(path):
        env = _resolve_path(path)
        return env, str(path)
    # Token doesn't match any known form. Use the spec §4 message when the token
    # has no path-shape signals; otherwise surface the path-not-found error.
    if not _looks_like_path(token):
        raise SnapshotResolveError(
            f"could not interpret '{token}' as snapshot path, <rsid>@<spec>, or git:<ref>:<path>",
        )
    raise SnapshotResolveError(f"snapshot file not found: {path}")


def is_time_relative_token(token: str) -> bool:
    """True for `<rsid>@latest` / `<rsid>@previous`: the store picks the
    snapshot by file-name time order, not the caller."""
    if token.startswith("git:") or "@" not in token or _looks_like_path(token):
        return False
    return token.rpartition("@")[2] in ("latest", "previous")


def _looks_like_path(token: str) -> bool:
    """Heuristic: tokens with a path separator or that point to an existing file are paths."""
    # os.altsep is "/" on Windows (None on POSIX), so C:/snaps/x.json counts.
    if os.sep in token or (os.altsep is not None and os.altsep in token) or token.startswith(("./", "~")):
        return True
    return os.path.exists(token)


def _resolve_path(path: Path) -> dict[str, Any]:
    if not os.path.exists(path):
        raise SnapshotResolveError(f"snapshot file not found: {path}")
    if os.path.isdir(path):
        raise SnapshotResolveError(f"expected snapshot file but got directory: {path}")
    try:
        env = read_json(path)
    except json.JSONDecodeError as exc:
        raise SnapshotResolveError(f"snapshot file {path} is not valid JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise SnapshotResolveError(f"snapshot file {path} is not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise SnapshotResolveError(f"could not read snapshot file {path}: {exc}") from exc
    return _validated(env, str(path))


def _validated(env: Any, source: str) -> dict[str, Any]:
    """`validate_envelope`, with an error that names the file: a diff reads two."""
    try:
        return validate_envelope(env)
    except SnapshotSchemaError as exc:
        raise exc.__class__(f"snapshot {source}: {exc}") from exc


def _snapshot_files(rs_dir: Path) -> list[Path]:
    """The suite's snapshot files, oldest first.

    Files with no valid time in their name are left out, so a hand-made
    `baseline.json` is never read as the latest snapshot. When the folder
    holds no other files they are used, in name order."""
    from aa_auto_sdr.snapshot.retention import has_time_name
    from aa_auto_sdr.snapshot.store import snapshot_files

    files = snapshot_files(rs_dir) if os.path.exists(rs_dir) else []
    return [path for path in files if has_time_name(path)] or files


def _resolve_rsid_at(
    token: str,
    *,
    profile_snapshot_dir: Path | None,
) -> tuple[dict[str, Any], Path]:
    if profile_snapshot_dir is None:
        raise SnapshotResolveError(f"'{token}' requires --profile or --snapshot-dir (snapshots are profile-scoped)")
    rsid, _, spec = token.rpartition("@")
    if not rsid or not spec:
        raise SnapshotResolveError(f"could not parse '{token}' as <rsid>@<spec>")
    rs_dir = profile_snapshot_dir / rsid
    if not os.path.exists(rs_dir):
        raise SnapshotResolveError(f"no snapshots for {rsid} in profile dir {profile_snapshot_dir}")
    files = _snapshot_files(rs_dir)
    if not files:
        raise SnapshotResolveError(f"no snapshots for {rsid} in {rs_dir}")
    if spec == "latest":
        return _resolve_path(files[-1]), files[-1]
    if spec == "previous":
        if len(files) < 2:
            raise SnapshotResolveError(f"only one snapshot for {rsid}; @previous needs at least two")
        return _resolve_path(files[-2]), files[-2]
    # exact timestamp
    target = rs_dir / f"{spec}.json"
    if not os.path.exists(target):
        raise SnapshotResolveError(f"snapshot {token} not found at {target}")
    return _resolve_path(target), target


def _resolve_git(token: str, *, repo_root: Path | None) -> dict[str, Any]:
    # token format: git:<ref>:<path>
    body = token[len("git:") :]
    ref, sep, path = body.partition(":")
    if not sep or not ref or not path:
        raise SnapshotResolveError(f"could not parse '{token}' as git:<ref>:<path>")
    root = repo_root if repo_root is not None else Path.cwd()
    raw = git_show(ref=ref, path=path, repo_root=root)
    try:
        env = parse_json(raw)
    except json.JSONDecodeError as exc:
        raise SnapshotResolveError(f"{token} did not decode as JSON: {exc}") from exc
    return _validated(env, token)


@dataclass(frozen=True, slots=True)
class CoveringPair:
    """The newest snapshot and the newest earlier snapshot whose scope covers it."""

    baseline_path: Path
    baseline: dict[str, Any]
    target_path: Path
    target: dict[str, Any]
    skipped: tuple[str, ...]


def resolve_covering_pair(rsid: str, *, snapshot_dir: Path | None) -> CoveringPair:
    """Resolve `--compare-with-prev`'s pair: the latest snapshot and its covering baseline.

    Unlike the literal `<rsid>@previous` token, earlier snapshots that did not
    collect every family the latest one collected are skipped, and so are ones
    with a degraded fetch where the latest is healthy (see
    snapshot/baseline.py). They are reported in `skipped`."""
    from aa_auto_sdr.snapshot.baseline import impaired_families, scope_of, select_covering

    if snapshot_dir is None:
        raise SnapshotResolveError(f"'{rsid}' requires --profile or --snapshot-dir (snapshots are profile-scoped)")
    rs_dir = snapshot_dir / rsid
    files = _snapshot_files(rs_dir)
    if not files:
        raise SnapshotResolveError(f"no snapshots for {rsid} in {rs_dir}")
    if len(files) < 2:
        raise SnapshotResolveError(f"only one snapshot for {rsid}; a comparison needs at least two")
    target_path = files[-1]
    target = _resolve_path(target_path)
    older = list(reversed(files[:-1]))
    # The path each yielded envelope came from. Keyed by position rather than
    # by `id(envelope)`: a discarded candidate can be freed while the
    # generator runs, and CPython is then free to reuse its address for the
    # next envelope, so an object address is not a stable key.
    loaded: list[Path] = []

    def _candidates() -> Iterator[dict[str, Any]]:
        # Older files that cannot be used are passed over (as watch does);
        # only the latest snapshot must load.
        for path in older:
            try:
                env = _resolve_path(path)
            except SnapshotError as exc:
                logger.warning(
                    "baseline_candidate_skipped rsid=%s snapshot_id=%s error_class=%s; trying earlier history",
                    rsid,
                    path.stem,
                    type(exc).__name__,
                    extra={"rsid": rsid, "snapshot_id": path.stem, "error_class": type(exc).__name__},
                )
                continue
            loaded.append(path)
            yield env

    choice = select_covering(_candidates(), scope_of(target), target_impaired=impaired_families(target))
    if choice.envelope is None:
        raise SnapshotResolveError(
            f"no earlier snapshot for {rsid} covers the latest snapshot's scope "
            f"(skipped {len(choice.skipped)} filtered snapshot(s)); diff explicit snapshots with --diff instead",
        )
    # `loaded` holds the yielded candidates in order, and `skipped` counts the
    # ones rejected before the chosen envelope, so that count is its index.
    baseline_path = loaded[len(choice.skipped)]
    logger.debug(
        "resolve_covering_pair rsid=%s snapshot_id=%s count=%s",
        rsid,
        baseline_path.stem,
        len(choice.skipped),
        extra={"rsid": rsid, "snapshot_id": baseline_path.stem, "count": len(choice.skipped)},
    )
    return CoveringPair(
        baseline_path=baseline_path,
        baseline=choice.envelope,
        target_path=target_path,
        target=target,
        skipped=choice.skipped,
    )
