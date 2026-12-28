"""Covering baselines: pick the newest earlier snapshot whose scope covers a capture.

A filtered snapshot (one that left families out) sitting between two full
ones must not become the baseline of the next full capture, or changes to the
families it left out would never be compared. A candidate covers a target
when it collected every family the target collected. Snapshots without scope
(legacy files, `collected_components` absent) count as full captures, since
released versions never wrote filtered snapshots.

A capture whose fetch of a family was degraded or partial has the same problem:
the comparator suppresses that family, so a change made since the last healthy
capture would never be reported. Such a candidate is looked past when the
target fetched that family without a problem. When no healthy candidate exists,
the newest covering one is used after all.

Pure: no I/O. Callers load envelopes and feed them newest first.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from aa_auto_sdr.core.text import text_or
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES


def scope_of(envelope: dict[str, Any]) -> Sequence[str] | None:
    """The envelope's `collected_components`, or None when scope is unknown (legacy)."""
    return envelope.get("collected_components")


def is_full(scope: Sequence[str] | None) -> bool:
    return scope is None or set(scope) >= set(COMPONENT_FAMILIES)


def covers(candidate: Sequence[str] | None, target: Sequence[str] | None) -> bool:
    """True when a snapshot with `candidate` scope collected every family `target` did."""
    if candidate is None:
        return True
    wanted = COMPONENT_FAMILIES if target is None else target
    return set(candidate) >= set(wanted)


def impaired_families(envelope: dict[str, Any]) -> frozenset[str]:
    """Families whose fetch was degraded or partial in this capture."""
    return frozenset(envelope.get("degraded_components") or ()) | frozenset(envelope.get("partial_components") or ())


@dataclass(frozen=True, slots=True)
class BaselineChoice:
    """The chosen baseline envelope (None when nothing covers) and the
    `captured_at` values of newer snapshots skipped because they did not
    cover the target, or were impaired where the target is healthy."""

    envelope: dict[str, Any] | None
    skipped: tuple[str, ...] = ()


def select_covering(
    candidates_newest_first: Iterable[dict[str, Any]],
    target_scope: Sequence[str] | None,
    *,
    target_impaired: Collection[str] | None = None,
) -> BaselineChoice:
    """Return the first candidate whose scope covers `target_scope`.

    `target_impaired` is the target's `impaired_families`. When given, a
    candidate that is impaired in a family the target collected and fetched
    without a problem is looked past, unless no better one exists. None means
    the target is not known yet, and only scope is checked.

    Consumes the iterable lazily, so callers can load history one file at a
    time and stop at the first usable snapshot. `skipped` always holds exactly
    the candidates that came before the chosen one."""
    wanted: set[str] = set()
    if target_impaired is not None:
        wanted = set(COMPONENT_FAMILIES if target_scope is None else target_scope) - set(target_impaired)
    skipped: list[str] = []
    fallback: BaselineChoice | None = None
    for envelope in candidates_newest_first:
        if covers(scope_of(envelope), target_scope):
            choice = BaselineChoice(envelope=envelope, skipped=tuple(skipped))
            if not wanted & impaired_families(envelope):
                return choice
            fallback = fallback or choice
        skipped.append(text_or(envelope.get("captured_at"), ""))
    return fallback or BaselineChoice(envelope=None, skipped=tuple(skipped))
