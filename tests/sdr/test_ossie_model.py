"""The Ossie model built from an SdrDocument."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from typing import Any

from aa_auto_sdr.sdr.document import RenderProvenance
from aa_auto_sdr.sdr.ossie import build_ossie, canonical_json
from tests.sdr import _ossie_docs as docs


def _model(**overrides: Any) -> dict[str, Any]:
    return build_ossie(docs.doc(**overrides))[0]


def _named(items: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(item for item in items if item["name"] == name)


def _data(node: dict[str, Any]) -> dict[str, Any]:
    (extension,) = node["nonportable_extensions"]
    assert extension["vendor_name"] == "ADOBE_ANALYTICS"
    return extension["data"]


def test_top_level() -> None:
    model = _model()
    assert model["version"] == "0.3.0.dev0"
    assert model["name"] == "demo_prod"
    assert model["description"] == "Demo Prod"
    assert model["ai_context"]["synonyms"] == ["Demo Prod", "demo.prod"]
    assert model["ai_context"]["instructions"] == (
        "Description-only model of an Adobe Analytics report suite. "
        "No expression is SQL. Each expression holds an Adobe component ID or an Adobe "
        "definition in the ADOBE_ANALYTICS dialect, and it cannot be run outside Adobe."
    )
    assert len(model["datasets"]) == 1


def test_dataset() -> None:
    dataset = _model()["datasets"][0]
    assert dataset["name"] == "demo_prod"
    assert dataset["source"] == "adobe-analytics://demo.prod"
    assert "description" not in dataset
    assert dataset["ai_context"] == {"synonyms": ["Demo Prod", "demo.prod"]}
    assert dataset["nonportable_extensions"] == [
        {"vendor_name": "ADOBE_ANALYTICS", "data": {"id": "demo.prod", "timezone": "US/Pacific", "currency": "USD"}}
    ]


def test_field() -> None:
    field = _named(_model()["datasets"][0]["fields"], "evar1")
    assert field["label"] == "Campaign"
    assert field["description"] == "Tracking code"
    assert field["dimension"] == {}
    assert "datatype" not in field
    assert field["expression"] == {
        "nonportable_dialects": [{"dialect": "ADOBE_ANALYTICS", "expression": "variables/evar1"}]
    }
    assert field["ai_context"] == {"synonyms": ["Campaign", "variables/evar1"]}
    # The blank parent and the empty extra are left out. False is kept.
    assert _data(field) == {
        "id": "variables/evar1",
        "type": "string",
        "category": "Conversion",
        "pathable": False,
        "tags": ["mkt"],
    }


def test_field_without_description_has_no_description_key() -> None:
    # variables/page is named page_2, because metrics/page sorts first and keeps "page".
    assert "description" not in _named(_model()["datasets"][0]["fields"], "page_2")


def test_dataset_metric() -> None:
    metric = _named(_model()["datasets"][0]["metrics"], "revenue")
    assert "label" not in metric
    assert "dimension" not in metric
    assert metric["expression"] == {
        "nonportable_dialects": [{"dialect": "ADOBE_ANALYTICS", "expression": "metrics/revenue"}]
    }
    assert metric["ai_context"] == {"synonyms": ["Revenue", "metrics/revenue"]}
    assert _data(metric) == {"id": "metrics/revenue", "type": "currency", "precision": 2, "segmentable": True}


def test_fields_and_dataset_metrics_share_one_name_space() -> None:
    dataset = _model()["datasets"][0]
    assert [field["name"] for field in dataset["fields"]] == ["evar1", "page_2"]
    assert [metric["name"] for metric in dataset["metrics"]] == ["page", "revenue"]


def test_model_metric() -> None:
    (metric,) = _model()["metrics"]
    expression = metric["expression"]["nonportable_dialects"][0]
    assert metric["name"] == "cm1"
    assert metric["description"] == "Average order value"
    assert expression["dialect"] == "ADOBE_ANALYTICS"
    assert expression["expression"] == canonical_json(docs.CM_DEFINITION)
    assert " " not in expression["expression"]
    assert metric["ai_context"]["synonyms"] == ["AOV", "cm1"]
    assert metric["ai_context"]["instructions"].startswith("Calculated metric. Formula: ")
    assert "revenue" in metric["ai_context"]["instructions"]
    assert _data(metric) == {
        "id": "cm1",
        "format": "currency",
        "polarity": "positive",
        "precision": 2,
        "owner_id": 7,
        "rsid": "demo.prod",
    }


def test_model_metric_names_have_their_own_name_space() -> None:
    model = _model(calculated_metrics=[docs.calculated_metric("page")])
    assert model["metrics"][0]["name"] == "page"


def test_model_metric_with_empty_definition_uses_the_id() -> None:
    (metric,) = _model(calculated_metrics=[docs.calculated_metric(definition={})])["metrics"]
    assert metric["expression"]["nonportable_dialects"][0]["expression"] == "cm1"
    assert "instructions" not in metric["ai_context"]


def test_model_extension() -> None:
    data = _data(_model())
    assert data["id"] == "demo.prod"
    (seg,) = data["segments"]
    assert seg["id"] == "s1"
    assert seg["name"] == "Mobile"
    assert seg["description"] == "Mobile visits"
    assert seg["container_context"] == "visits"
    assert seg["definition"] == canonical_json(docs.SEGMENT_DEFINITION)
    assert isinstance(seg["definition_summary"], str)
    assert seg["definition_summary"]
    assert seg["owner_id"] == 7
    assert seg["rsid"] == "demo.prod"
    assert data["virtual_report_suites"] == [{"id": "vrs1", "name": "VRS One", "parent_rsid": "demo.prod"}]
    assert data["classification_datasets"] == [{"id": "cd1", "name": "Dataset One", "rsid": "demo.prod"}]
    assert data["capture"] == {"captured_at": "2026-04-25T17:30:00+00:00", "tool_version": "1.26.1"}
    assert "not_included" not in data
    assert "rows_without_id" not in data
    assert "fetch_status" not in data


def test_uncollected_families_are_left_out_and_named() -> None:
    model = _model(
        segments=[],
        calculated_metrics=[],
        virtual_report_suites=[],
        classifications=[],
        collected_components=("dimensions", "metrics"),
    )
    data = _data(model)
    assert "metrics" not in model
    assert "segments" not in data
    assert "virtual_report_suites" not in data
    assert "classification_datasets" not in data
    assert data["not_included"] == {
        "calculated_metrics": "not_requested",
        "classifications": "not_requested",
        "segments": "not_requested",
        "virtual_report_suites": "not_requested",
    }
    assert len(model["datasets"][0]["fields"]) == 2
    assert len(model["datasets"][0]["metrics"]) == 2


def test_collected_but_empty_families_are_empty_lists() -> None:
    model = _model(segments=[], calculated_metrics=[])
    assert model["metrics"] == []
    assert _data(model)["segments"] == []


def test_unknown_scope_includes_every_family() -> None:
    model = _model(collected_components=None)
    assert len(model["metrics"]) == 1
    assert len(_data(model)["segments"]) == 1
    assert "not_included" not in _data(model)


def test_empty_document_still_has_fields_and_metrics_lists() -> None:
    dataset = _model(dimensions=[], metrics=[])["datasets"][0]
    assert dataset["fields"] == []
    assert dataset["metrics"] == []


def test_fetch_status_is_carried() -> None:
    from aa_auto_sdr.sdr.document import FetchOutcomeMeta

    status = {"virtual_report_suites": FetchOutcomeMeta(status="degraded", expansion_level=None)}
    assert _data(_model(fetch_status=status))["fetch_status"] == {"virtual_report_suites": {"status": "degraded"}}


def test_rendered_provenance_does_not_change_the_model() -> None:
    rendered = RenderProvenance(rendered_at=datetime(2026, 12, 1, tzinfo=UTC), tool_version="9.9.9")
    assert _model(rendered=rendered) == _model()


def test_input_order_does_not_change_the_model() -> None:
    base = docs.doc()
    shuffled = dataclasses.replace(base, dimensions=base.dimensions[::-1], metrics=base.metrics[::-1])
    assert build_ossie(shuffled)[0] == build_ossie(base)[0]


def test_nan_and_non_json_values_in_extension_data() -> None:
    extra = {"score": float("nan"), "inf": float("inf"), "when": datetime(2026, 1, 1)}
    model = _model(dimensions=[docs.dimension("variables/evar1", "Campaign", extra=extra)])
    assert _data(model["datasets"][0]["fields"][0])["extra"] == {
        "score": None,
        "inf": None,
        "when": "2026-01-01 00:00:00",
    }
    json.dumps(model, allow_nan=False)


def test_nan_inside_a_definition_is_null_in_canonical_json() -> None:
    assert canonical_json({"b": float("nan"), "a": "é"}) == '{"a":"é","b":null}'


def test_no_sql_key_anywhere() -> None:
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            assert "sql" not in node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(_model())


def test_blank_friendly_name_is_not_a_label_or_a_synonym() -> None:
    field = _model(dimensions=[docs.dimension("variables/evar1", "  ")])["datasets"][0]["fields"][0]
    assert "label" not in field
    assert field["ai_context"] == {"synonyms": ["variables/evar1"]}
