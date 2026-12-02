"""The portability report built from an SdrDocument."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from aa_auto_sdr.core.version import __version__
from aa_auto_sdr.sdr.document import SdrDocument
from aa_auto_sdr.sdr.ossie import build_ossie
from tests.sdr import _ossie_docs as docs


def _row(component_id: str, kind: str, outcome: str, reason: str) -> dict[str, str]:
    return {"component_id": component_id, "kind": kind, "outcome": outcome, "reason": reason}


def _survived(component_id: str, kind: str, reason: str = "adobe_expression_only") -> dict[str, str]:
    return _row(component_id, kind, "SURVIVED_VENDOR_ONLY", reason)


def _input_components(doc: SdrDocument) -> set[tuple[str, str]]:
    return (
        {("dimension", d.id) for d in doc.dimensions}
        | {("metric", m.id) for m in doc.metrics}
        | {("calculated_metric", c.id) for c in doc.calculated_metrics}
        | {("segment", s.id) for s in doc.segments}
    )


def _assert_each_component_once(doc: SdrDocument, report: dict[str, Any]) -> None:
    counts = Counter((c["kind"], c["component_id"]) for c in report["components"])
    assert set(counts) == _input_components(doc)
    assert set(counts.values()) <= {1}


def test_top_level() -> None:
    _, report = build_ossie(docs.doc())
    assert {key: value for key, value in report.items() if key != "components"} == {
        "protocol_version": 1,
        "converter_name": "aa-auto-sdr",
        "converter_version": __version__,
        "ossie_spec_version": "0.3.0.dev0",
        "platform": "aa",
        "instance_id": "demo.prod",
    }


def test_component_rows_are_ordered_by_kind_then_id() -> None:
    _, report = build_ossie(docs.doc())
    assert report["components"] == [
        _survived("variables/evar1", "dimension"),
        _survived("variables/page", "dimension"),
        _survived("metrics/page", "metric"),
        _survived("metrics/revenue", "metric"),
        _survived("cm1", "calculated_metric"),
        _survived("s1", "segment", "no_ossie_construct"),
    ]


def test_every_input_component_appears_exactly_once() -> None:
    doc = docs.doc()
    _assert_each_component_once(doc, build_ossie(doc)[1])


def test_calculated_metric_without_definition() -> None:
    _, report = build_ossie(docs.doc(calculated_metrics=[docs.calculated_metric(definition={})]))
    assert _survived("cm1", "calculated_metric", "definition_unavailable") in report["components"]


def test_blank_id_has_no_row_and_is_counted_in_the_model() -> None:
    base = docs.doc()
    doc = docs.doc(dimensions=[*base.dimensions, docs.dimension("  ", "No ID")])
    model, report = build_ossie(doc)
    assert all(row["component_id"].strip() for row in report["components"])
    assert len(model["datasets"][0]["fields"]) == 2
    assert model["nonportable_extensions"][0]["data"]["rows_without_id"] == {"dimensions": 1}


def test_repeated_id_with_different_content_is_dropped_with_one_row() -> None:
    base = docs.doc()
    doc = docs.doc(dimensions=[*base.dimensions, docs.dimension("variables/evar1", "Another name")])
    model, report = build_ossie(doc)
    rows = [row for row in report["components"] if row["component_id"] == "variables/evar1"]
    assert rows == [_row("variables/evar1", "dimension", "DROPPED_DIAGNOSED", "repeated_id")]
    assert [field["name"] for field in model["datasets"][0]["fields"]] == ["page_2"]
    _assert_each_component_once(doc, report)


def test_repeated_id_does_not_depend_on_input_order() -> None:
    base = docs.doc()
    other = docs.dimension("variables/evar1", "Another name")
    first = build_ossie(docs.doc(dimensions=[*base.dimensions, other]))
    second = build_ossie(docs.doc(dimensions=[other, *base.dimensions]))
    assert first == second


def test_repeated_id_with_the_same_content_counts_as_one() -> None:
    base = docs.doc()
    doc = docs.doc(dimensions=[*base.dimensions, base.dimensions[0]], segments=[*base.segments, base.segments[0]])
    assert build_ossie(doc) == build_ossie(base)


def test_repeated_calculated_metric_and_segment_ids_are_dropped() -> None:
    doc = docs.doc(
        calculated_metrics=[docs.calculated_metric(), docs.calculated_metric(name="Other")],
        segments=[docs.segment(), docs.segment(name="Other")],
    )
    model, report = build_ossie(doc)
    assert _row("cm1", "calculated_metric", "DROPPED_DIAGNOSED", "repeated_id") in report["components"]
    assert _row("s1", "segment", "DROPPED_DIAGNOSED", "repeated_id") in report["components"]
    assert model["metrics"] == []
    assert model["nonportable_extensions"][0]["data"]["segments"] == []
    _assert_each_component_once(doc, report)


def test_rows_have_only_the_protocol_keys_and_outcomes() -> None:
    base = docs.doc()
    doc = docs.doc(dimensions=[*base.dimensions, docs.dimension("variables/evar1", "Another name")])
    for row in build_ossie(doc)[1]["components"]:
        assert set(row) == {"component_id", "kind", "outcome", "reason"}
        assert row["outcome"] in {"SURVIVED_VENDOR_ONLY", "DROPPED_DIAGNOSED"}
        assert row["kind"] in {"dimension", "metric", "calculated_metric", "segment"}


def test_uncollected_family_adds_no_rows() -> None:
    doc = docs.doc(segments=[], collected_components=("dimensions", "metrics", "calculated_metrics"))
    assert all(row["kind"] != "segment" for row in build_ossie(doc)[1]["components"])


def test_components_present_in_an_uncollected_family_are_still_reported() -> None:
    # A hand-built document can hold segments while its scope says they were
    # not collected. They are in the input, so they must have a row.
    doc = docs.doc(collected_components=("dimensions", "metrics", "calculated_metrics"))
    model, report = build_ossie(doc)
    assert _survived("s1", "segment", "no_ossie_construct") in report["components"]
    assert [seg["id"] for seg in model["nonportable_extensions"][0]["data"]["segments"]] == ["s1"]
    _assert_each_component_once(doc, report)


def test_report_has_no_timestamp() -> None:
    assert "2026" not in json.dumps(build_ossie(docs.doc())[1])


def test_metric_with_the_id_of_a_dimension_is_dropped_with_a_row() -> None:
    # Live IDs carry a family prefix, so this needs hand-edited input. Fields
    # and dataset metrics share one name space, and one ID names one component.
    doc = docs.doc(dimensions=[docs.dimension("shared", "As dimension")], metrics=[docs.metric("shared", "As metric")])
    model, report = build_ossie(doc)
    dataset = model["datasets"][0]
    assert [field["name"] for field in dataset["fields"]] == ["shared"]
    assert dataset["metrics"] == []
    assert _survived("shared", "dimension") in report["components"]
    assert _row("shared", "metric", "DROPPED_DIAGNOSED", "id_used_by_dimension") in report["components"]
    _assert_each_component_once(doc, report)


def test_metric_with_the_id_of_a_repeated_dimension_is_dropped_too() -> None:
    doc = docs.doc(
        dimensions=[docs.dimension("shared", "One"), docs.dimension("shared", "Two")],
        metrics=[docs.metric("shared", "As metric")],
    )
    _, report = build_ossie(doc)
    assert _row("shared", "dimension", "DROPPED_DIAGNOSED", "repeated_id") in report["components"]
    assert _row("shared", "metric", "DROPPED_DIAGNOSED", "id_used_by_dimension") in report["components"]


def test_ids_are_reported_as_exact_text() -> None:
    # sdr-grader compares IDs as exact text, with no trimming and no change of case.
    from aa_auto_sdr.api import models

    suite = models.ReportSuite(rsid=" Demo.Prod ", name="Demo", timezone=None, currency=None, parent_rsid=None)
    doc = docs.doc(report_suite=suite, dimensions=[docs.dimension(" Variables/eVar1 ", "Campaign")])
    model, report = build_ossie(doc)
    assert report["instance_id"] == " Demo.Prod "
    assert model["nonportable_extensions"][0]["data"]["id"] == " Demo.Prod "
    assert model["datasets"][0]["nonportable_extensions"][0]["data"]["id"] == " Demo.Prod "
    assert model["datasets"][0]["fields"][0]["nonportable_extensions"][0]["data"]["id"] == " Variables/eVar1 "
    assert report["components"][0]["component_id"] == " Variables/eVar1 "
