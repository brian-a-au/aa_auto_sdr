"""snapshot/comparator.py — pure diff algorithm with §5.1 normalization."""

from __future__ import annotations

from typing import Any

import pytest

from aa_auto_sdr.snapshot import comparator
from aa_auto_sdr.snapshot.comparator import _diff_component_list, compare
from aa_auto_sdr.snapshot.models import ComponentDiff, DiffReport


def _envelope(
    rsid: str = "demo.prod",
    *,
    captured_at: str = "2026-04-26T17:29:01+00:00",
    tool_version: str = "0.7.0",
    rs_overrides: dict | None = None,
    dims: list | None = None,
    metrics: list | None = None,
    segments: list | None = None,
    calculated_metrics: list | None = None,
    vrses: list | None = None,
    classifications: list | None = None,
) -> dict[str, Any]:
    return {
        "schema": "aa-sdr-snapshot/v1",
        "rsid": rsid,
        "captured_at": captured_at,
        "tool_version": tool_version,
        "components": {
            "report_suite": {
                "rsid": rsid,
                "name": rsid,
                "timezone": "UTC",
                "currency": "USD",
                "parent_rsid": None,
                **(rs_overrides or {}),
            },
            "dimensions": dims or [],
            "metrics": metrics or [],
            "segments": segments or [],
            "calculated_metrics": calculated_metrics or [],
            "virtual_report_suites": vrses or [],
            "classifications": classifications or [],
        },
    }


def _dim(id: str, name: str, **extra) -> dict:
    return {
        "id": id,
        "name": name,
        "type": "string",
        "category": "Custom",
        "parent": "",
        "pathable": False,
        "description": None,
        "tags": [],
        "extra": {},
        **extra,
    }


def test_compare_returns_diff_report() -> None:
    a = _envelope()
    b = _envelope()
    report = compare(a, b)
    assert isinstance(report, DiffReport)


def test_compare_unchanged_zero_deltas() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID")])
    b = _envelope(dims=[_dim("evar1", "User ID")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert dim_diff.added == []
    assert dim_diff.removed == []
    assert dim_diff.modified == []
    assert dim_diff.unchanged_count == 1


def test_compare_added_component() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID")])
    b = _envelope(dims=[_dim("evar1", "User ID"), _dim("evar2", "Plan")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert [x.id for x in dim_diff.added] == ["evar2"]
    assert dim_diff.unchanged_count == 1


def test_compare_removed_component() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID"), _dim("evar2", "Plan")])
    b = _envelope(dims=[_dim("evar1", "User ID")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert [x.id for x in dim_diff.removed] == ["evar2"]


def test_compare_modified_component_field_delta() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID", type="string")])
    b = _envelope(dims=[_dim("evar1", "User ID", type="enum")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert len(dim_diff.modified) == 1
    mod = dim_diff.modified[0]
    assert mod.id == "evar1"
    fields = {d.field for d in mod.deltas}
    assert "type" in fields
    type_delta = next(d for d in mod.deltas if d.field == "type")
    assert type_delta.before == "string"
    assert type_delta.after == "enum"


def test_compare_identity_by_id_not_name() -> None:
    """A name change is a modification, not add+remove (master spec invariant)."""
    a = _envelope(dims=[_dim("evar1", "User ID")])
    b = _envelope(dims=[_dim("evar1", "Customer ID")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert dim_diff.added == []
    assert dim_diff.removed == []
    assert len(dim_diff.modified) == 1


@pytest.mark.parametrize("component_type", ["segments", "calculated_metrics"])
@pytest.mark.parametrize("field", ["id", "rsid"])
def test_compare_detects_nested_definition_reference_changes(component_type: str, field: str) -> None:
    def envelope(reference: str) -> dict[str, Any]:
        return _envelope(
            **{component_type: [{"id": "stable", "name": "Example", "definition": {"reference": {field: reference}}}]}
        )

    a, b = envelope("before"), envelope("after")
    report = compare(a, b)
    changed = next(c for c in report.components if c.component_type == component_type)
    assert changed.added == changed.removed == []
    assert changed.unchanged_count == 0
    assert len(changed.modified) == 1
    delta = changed.modified[0].deltas[0]
    assert (delta.field, delta.before, delta.after) == (f"definition.reference.{field}", "before", "after")

    ignored = compare(a, b, ignore_fields=frozenset({field}))
    assert all(not c.modified for c in ignored.components)


def test_compare_normalization_treats_none_and_empty_string_as_equal() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID", description=None)])
    b = _envelope(dims=[_dim("evar1", "User ID", description="")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert dim_diff.modified == []
    assert dim_diff.unchanged_count == 1


def test_compare_normalization_strips_string_whitespace() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID", description="hello")])
    b = _envelope(dims=[_dim("evar1", "User ID", description="  hello  ")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert dim_diff.modified == []


def test_compare_normalization_tags_are_order_insensitive() -> None:
    a = _envelope(dims=[_dim("evar1", "User ID", tags=["A", "B"])])
    b = _envelope(dims=[_dim("evar1", "User ID", tags=["B", "A"])])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert dim_diff.modified == []


def test_compatibility_lists_are_order_insensitive() -> None:
    """Adobe sent these functions in both orders for the same calculated metric."""

    def capture(*functions: str) -> dict[str, Any]:
        compatibility = {"functions": list(functions), "identityMetrics": [{"identity": "metrics/bounces"}]}
        return _envelope(calculated_metrics=[{"id": "cm1", "name": "Rate", "extra": {"compatibility": compatibility}}])

    def deltas(a: dict[str, Any], b: dict[str, Any]) -> list[tuple[str, Any, Any]]:
        family = next(
            c for c in compare(a, b, extended_fields=True).components if c.component_type == "calculated_metrics"
        )
        return [(d.field, d.before, d.after) for item in family.modified for d in item.deltas]

    before = capture("divide", "multiply")
    assert deltas(before, capture("multiply", "divide")) == []
    assert deltas(before, capture("multiply", "add")) == [
        ("extra.compatibility.functions", ["divide", "multiply"], ["add", "multiply"])
    ]


def test_compare_report_suite_field_delta() -> None:
    a = _envelope()
    b = _envelope(rs_overrides={"name": "Demo Production v2"})
    report = compare(a, b)
    assert any(d.field == "name" for d in report.report_suite_deltas)


def test_compare_rsid_mismatch_flag_set() -> None:
    a = _envelope(rsid="demo.prod")
    b = _envelope(rsid="demo.staging")
    report = compare(a, b)
    assert report.rsid_mismatch is True


def test_compare_rsid_match_flag_not_set() -> None:
    a = _envelope(rsid="demo.prod")
    b = _envelope(rsid="demo.prod")
    report = compare(a, b)
    assert report.rsid_mismatch is False


def test_compare_components_in_canonical_order() -> None:
    """All six component types appear in the report, in stable order."""
    a = _envelope()
    b = _envelope()
    report = compare(a, b)
    types = [c.component_type for c in report.components]
    assert types == [
        "dimensions",
        "metrics",
        "segments",
        "calculated_metrics",
        "virtual_report_suites",
        "classifications",
    ]


def test_compare_added_and_modified_lists_sorted_by_id() -> None:
    a = _envelope(dims=[_dim("a", "A")])
    b = _envelope(dims=[_dim("a", "A"), _dim("z", "Z"), _dim("m", "M")])
    report = compare(a, b)
    dim_diff = next(c for c in report.components if c.component_type == "dimensions")
    assert [x.id for x in dim_diff.added] == ["m", "z"]


class TestIgnoreFields:
    def test_ignored_field_no_delta(self) -> None:
        env_a = _envelope(metrics=[{"id": "m1", "name": "M", "description": "old"}])
        env_b = _envelope(metrics=[{"id": "m1", "name": "M", "description": "new"}])
        report = compare(env_a, env_b, ignore_fields=frozenset({"description"}))
        assert all(c.modified == [] for c in report.components)

    def test_unignored_field_still_diffs(self) -> None:
        env_a = _envelope(metrics=[{"id": "m1", "name": "Old", "description": "x"}])
        env_b = _envelope(metrics=[{"id": "m1", "name": "New", "description": "x"}])
        report = compare(env_a, env_b, ignore_fields=frozenset({"description"}))
        metric_diff = next(c for c in report.components if c.component_type == "metrics")
        assert len(metric_diff.modified) == 1
        assert metric_diff.modified[0].deltas[0].field == "name"

    def test_ignore_fields_apply_at_nested_level(self) -> None:
        env_a = _envelope(segments=[{"id": "s1", "name": "S", "definition": {"description": "a"}}])
        env_b = _envelope(segments=[{"id": "s1", "name": "S", "definition": {"description": "b"}}])
        report = compare(env_a, env_b, ignore_fields=frozenset({"description"}))
        seg_diff = next(c for c in report.components if c.component_type == "segments")
        assert seg_diff.modified == []

    def test_default_ignore_fields_empty(self) -> None:
        # Existing tests must still pass — default arg is empty frozenset
        env_a = _envelope(metrics=[{"id": "m1", "name": "Old"}])
        env_b = _envelope(metrics=[{"id": "m1", "name": "New"}])
        report = compare(env_a, env_b)
        metric_diff = next(c for c in report.components if c.component_type == "metrics")
        assert len(metric_diff.modified) == 1


def test_compare_duplicate_ids_first_row_wins() -> None:
    # Older captures could hold two rows with one id. The builder keeps the
    # first (tests/sdr/test_builder_duplicate_ids.py), so the comparator must
    # too, or a fresh capture of the same data shows a false modification.
    a = _envelope(dims=[_dim("evar1", "First"), _dim("evar1", "Second")])
    b = _envelope(captured_at="2026-04-27T00:00:00+00:00", dims=[_dim("evar1", "First")])
    dims = next(c for c in compare(a, b).components if c.component_type == "dimensions")
    assert dims.added == []
    assert dims.removed == []
    assert dims.modified == []


def test_compare_duplicate_ids_on_both_sides_unchanged() -> None:
    rows = [_dim("evar1", "First"), _dim("evar1", "Second")]
    a = _envelope(dims=rows)
    b = _envelope(captured_at="2026-04-27T00:00:00+00:00", dims=list(rows))
    dims = next(c for c in compare(a, b).components if c.component_type == "dimensions")
    assert dims.modified == []


def _compare_family(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> ComponentDiff:
    return _diff_component_list("metrics", a, b)


def test_nan_on_both_sides_is_unchanged() -> None:
    # NaN != NaN, so these take the full field walk, which treats them as equal.
    a = [{"id": "m1", "name": "M", "description": float("nan")}]
    b = [{"id": "m1", "name": "M", "description": float("nan")}]
    d = _compare_family(a, b)
    assert d.modified == []
    assert d.unchanged_count == 1


def test_reordered_tags_are_unchanged() -> None:
    a = [{"id": "s1", "tags": ["x", "y"]}]
    b = [{"id": "s1", "tags": ["y", "x"]}]
    assert _compare_family(a, b).unchanged_count == 1


def test_equal_items_skip_field_walk(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake_diff_dict(*_args: Any, **_kwargs: Any) -> list[Any]:
        calls.append(1)
        return []

    monkeypatch.setattr(comparator, "_diff_dict", fake_diff_dict)
    _compare_family([{"id": "a", "name": "A"}], [{"id": "a", "name": "A"}])
    assert calls == []
