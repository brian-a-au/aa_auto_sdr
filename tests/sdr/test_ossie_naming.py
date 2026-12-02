"""Identifier names for the Apache Ossie output."""

from __future__ import annotations

import pytest

from aa_auto_sdr.sdr.ossie import MAX_NAME_LENGTH, assign_names, slugify


@pytest.mark.parametrize(
    ("adobe_id", "expected"),
    [
        ("variables/evar1", "evar1"),
        ("metrics/Revenue", "revenue"),
        ("variables/a--b  c", "a_b_c"),
        ("variables/__x__", "x"),
        ("variables/evar1/", "evar1"),
        ("123abc", "c_123abc"),
        ("variables/!!!", "component"),
        ("", "component"),
    ],
)
def test_slugify(adobe_id: str, expected: str) -> None:
    assert slugify(adobe_id) == expected


def test_slugify_caps_length() -> None:
    assert len(slugify("x" * 300)) == MAX_NAME_LENGTH


def test_assign_names_resolves_collisions_in_id_order() -> None:
    names = assign_names(["variables/x", "metrics/x", "metrics/X"])
    assert names == {"metrics/X": "x", "metrics/x": "x_2", "variables/x": "x_3"}


def test_assign_names_plain_slug_wins_over_suffix() -> None:
    names = assign_names(["a/x", "b/x", "c/x_2"])
    assert names == {"a/x": "x", "c/x_2": "x_2", "b/x": "x_3"}


def test_assign_names_ignores_input_order() -> None:
    ids = ["variables/x", "metrics/x", "metrics/y"]
    assert assign_names(ids) == assign_names(list(reversed(ids)))


def test_assign_names_keeps_suffixed_name_within_limit() -> None:
    names = assign_names(["a/" + "x" * 300, "b/" + "x" * 300])
    assert all(len(name) <= MAX_NAME_LENGTH for name in names.values())
    assert len(set(names.values())) == 2
