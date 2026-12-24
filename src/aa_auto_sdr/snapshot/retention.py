"""Pure retention policy for snapshot files: parse policy strings, select files to delete.

Pure module — no filesystem I/O. Caller passes in a list of paths and a policy;
gets back the subset to delete. Filename shape comes from
snapshot.store.captured_at_to_filename: `<ISO-8601 with colons-as-hyphens>.json`."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aa_auto_sdr.core.exceptions import ConfigError
from aa_auto_sdr.snapshot._duration import parse_duration

_TS_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2})-(\d{2})-(\d{2})(\.\d+)?(Z|[+-]\d{2}-\d{2})$",
)


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    """Describes which snapshots to keep. Either or both rules may be set."""

    keep_last: int | None = None
    keep_since: timedelta | None = None

    def is_active(self) -> bool:
        return self.keep_last is not None or self.keep_since is not None


def parse_policy(*, keep_last: int | None, keep_since: str | None) -> RetentionPolicy:
    """Build a RetentionPolicy from CLI arg values.

    `keep_since` is `<int><h|d|w>` (e.g. `30d`). Raises ConfigError on bad input."""
    if keep_last is not None and keep_last < 1:
        raise ConfigError(f"--keep-last must be >= 1 (got {keep_last})")
    if keep_since is None:
        return RetentionPolicy(keep_last=keep_last, keep_since=None)
    try:
        delta = parse_duration(keep_since)
    except ValueError as exc:
        raise ConfigError(
            f"--keep-since must be <int><h|d|w> (e.g. 30d, 12h, 4w); got '{keep_since}'",
        ) from exc
    if delta <= timedelta(0):
        # A zero window sets the cutoff to "now" and deletes every snapshot —
        # reject it the same way keep_last < 1 is rejected above.
        raise ConfigError(f"--keep-since must be greater than zero (got '{keep_since}')")
    try:
        # select_for_deletion computes now - keep_since; a window that reaches
        # back before year 1 would raise OverflowError there.
        datetime.now(UTC) - delta
    except OverflowError as exc:
        raise ConfigError(f"--keep-since is out of range (got '{keep_since}')") from exc
    return RetentionPolicy(keep_last=keep_last, keep_since=delta)


def select_for_deletion(
    files: list[Path],
    policy: RetentionPolicy,
    *,
    now: datetime | None = None,
    protect: frozenset[Path] = frozenset(),
) -> list[Path]:
    """Return the paths in `files` that should be deleted under `policy`.

    Paths in `protect` are never selected (the store protects the newest full
    capture so a covering baseline always survives pruning).

    Files are interpreted as chronological by sorted filename (lexical sort
    matches chronological order due to the ISO-8601 stem). `now` is injectable
    for deterministic tests."""
    if not policy.is_active() or not files:
        return []
    sorted_files = sorted(files)
    to_delete: set[Path] = set()
    if policy.keep_last is not None:
        # Only timestamp-named files are counted or deleted. A file whose stem
        # does not match _TS_RE is kept and does not take a keep slot, the
        # same fail-closed default as the keep_since branch below.
        dated = [f for f in sorted_files if _TS_RE.match(f.stem)]
        # Slice form, not a membership scan: `keep_last` is validated >= 1 by
        # every production entry point (parse_policy raises ConfigError for
        # keep_last < 1 before a RetentionPolicy is ever constructed), so
        # `dated[:-keep_last]` always drops exactly the oldest
        # `len(dated) - keep_last` files (or none, if keep_last >=
        # len(dated)). Even the degenerate keep_last=0 case (reachable
        # only via direct RetentionPolicy() construction, not via the CLI)
        # is safe here: `-0 == 0`, so the slice is `dated[:0]` == [],
        # matching the old membership-scan behavior of deleting nothing.
        to_delete.update(dated[: -policy.keep_last])
    if policy.keep_since is not None:
        cutoff = (now or datetime.now(UTC)) - policy.keep_since
        for f in sorted_files:
            ts = restore_iso(f.stem)
            if ts < cutoff:
                to_delete.add(f)
    return sorted(to_delete - protect)


def restore_iso(stem: str) -> datetime:
    """`2026-04-26T17-29-01.123456+00-00` or `2026-04-26T17-29-01Z` → datetime.

    Public since v1.13.0 — also used by `snapshot/trending.py::_path_in_window`
    to filter snapshot files into a trending window without parsing JSON.
    The fractional-seconds portion is optional: real snapshot filenames carry
    microseconds (from `datetime.now().isoformat()`), so the parser must keep
    them or every real snapshot is read as `datetime.max` and falls out of
    every window.

    Returns datetime.max(UTC) for unparseable stems, including one that has
    the right shape and an impossible date, so they sort latest
    (never older than any cutoff — a fail-closed default that prevents
    silently deleting snapshots whose filenames don't match the expected
    shape, e.g. after a future filename-format change)."""
    m = _TS_RE.match(stem)
    if not m:
        return datetime.max.replace(tzinfo=UTC)
    frac = m.group(5) or ""  # optional ".ffffff" fractional seconds, kept verbatim
    suffix = m.group(6)
    if suffix == "Z":
        iso = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}{frac}+00:00"
    else:
        # suffix is +HH-MM or -HH-MM; replace the hyphen with a colon
        sign_and_hours = suffix[:3]  # +HH or -HH
        minutes = suffix[4:]  # MM (after the hyphen)
        iso = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}{frac}{sign_and_hours}:{minutes}"
    try:
        return datetime.fromisoformat(iso)
    except ValueError:  # the right shape, but no such date or time
        return datetime.max.replace(tzinfo=UTC)


def history_order(paths: Iterable[Path]) -> list[Path]:
    """Snapshot files oldest first, by the time in the file name.

    A file with no valid time in its name, e.g. a hand-made `baseline.json`,
    sorts before every dated one. Plain name order would put it last, and it
    would be read as the newest snapshot."""
    return sorted(paths, key=lambda path: (has_time_name(path), path))


def has_time_name(path: Path) -> bool:
    """True when the file name is a time that the snapshot store could have written."""
    return restore_iso(path.stem) != datetime.max.replace(tzinfo=UTC)
