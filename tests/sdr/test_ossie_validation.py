"""The Ossie model against the pinned Apache Ossie schema and the Ossie SDK.

`jsonschema`, `ossie` (the Apache Ossie Python package) and `yaml` are
development dependencies. The tool itself never imports them."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from aa_auto_sdr.output.writers.ossie import serialize
from aa_auto_sdr.sdr.document import SdrDocument
from aa_auto_sdr.sdr.ossie import MAX_NAME_LENGTH, OSSIE_SPEC_COMMIT, OSSIE_SPEC_VERSION, build_ossie
from tests.sdr import _ossie_docs as docs

FIXTURES = Path(__file__).parent.parent / "fixtures" / "ossie"
SCHEMA = json.loads((FIXTURES / "ossie-schema.json").read_text(encoding="utf-8"))


def _awkward() -> SdrDocument:
    """Names that collide, a very long ID, an ID of symbols only, and empty definitions."""
    long_id = "cm" + "9" * 300
    return docs.doc(
        dimensions=[
            docs.dimension("variables/x", "X"),
            docs.dimension("variables/X", "Upper X"),
            docs.dimension("variables/!!!", ""),
            docs.dimension("variables/123", "Digits", extra={"score": float("nan")}),
        ],
        metrics=[docs.metric("metrics/x", "X metric"), docs.metric("metrics/" + "y" * 300, "Long")],
        calculated_metrics=[
            docs.calculated_metric(long_id, definition={}),
            docs.calculated_metric(long_id + "b", description=None),
        ],
        segments=[docs.segment("s1", definition={}), docs.segment("s2", description="  ")],
    )


DOCUMENTS = {
    "typical": docs.doc(),
    "empty": docs.doc(
        dimensions=[], metrics=[], segments=[], calculated_metrics=[], virtual_report_suites=[], classifications=[]
    ),
    "partial_scope": docs.doc(
        segments=[],
        calculated_metrics=[],
        virtual_report_suites=[],
        classifications=[],
        collected_components=("dimensions", "metrics"),
    ),
    "unknown_scope": docs.doc(collected_components=None),
    "awkward": _awkward(),
}


@pytest.fixture(params=sorted(DOCUMENTS))
def model(request: pytest.FixtureRequest) -> dict[str, Any]:
    return build_ossie(DOCUMENTS[request.param])[0]


def _validator() -> Any:
    jsonschema = pytest.importorskip("jsonschema")
    return jsonschema.Draft202012Validator(SCHEMA)


def test_model_passes_the_pinned_schema(model: dict[str, Any]) -> None:
    errors = [f"{list(e.absolute_path)}: {e.message}" for e in _validator().iter_errors(model)]
    assert errors == []


def test_the_schema_check_can_fail() -> None:
    broken = copy.deepcopy(build_ossie(docs.doc())[0])
    broken["datasets"][0]["fields"][0]["expression"] = {}
    broken["datasets"][0]["fields"][1]["adobe_id"] = "variables/page"
    assert len(list(_validator().iter_errors(broken))) == 2


def test_pinned_schema_is_the_version_the_tool_writes() -> None:
    assert SCHEMA["properties"]["version"]["const"] == OSSIE_SPEC_VERSION
    assert OSSIE_SPEC_COMMIT in (FIXTURES / "README.md").read_text(encoding="utf-8")


def test_model_loads_in_the_ossie_sdk(model: dict[str, Any]) -> None:
    ossie = pytest.importorskip("ossie")
    loaded = ossie.OssieSemanticModel.from_ossie_json(serialize(model))
    dataset = loaded.datasets[0]
    assert loaded.name == model["name"]
    assert len(loaded.datasets) == 1
    assert len(dataset.fields or []) == len(model["datasets"][0]["fields"])
    assert len(dataset.metrics or []) == len(model["datasets"][0]["metrics"])
    assert len(loaded.metrics or []) == len(model.get("metrics", []))


def test_names_are_valid_and_unique_without_regard_to_case(model: dict[str, Any]) -> None:
    dataset = model["datasets"][0]
    dataset_names = [item["name"] for item in (*dataset["fields"], *dataset["metrics"])]
    model_metric_names = [item["name"] for item in model.get("metrics", [])]
    for names in (dataset_names, model_metric_names):
        assert len({name.lower() for name in names}) == len(names)
    for name in (model["name"], dataset["name"], *dataset_names, *model_metric_names):
        assert name.isascii()
        assert name[0].isalpha()
        assert name.replace("_", "").isalnum()
        assert name == name.lower()
        assert len(name) <= MAX_NAME_LENGTH


def test_every_expression_is_a_non_empty_adobe_expression(model: dict[str, Any]) -> None:
    dataset = model["datasets"][0]
    for item in (*dataset["fields"], *dataset["metrics"], *model.get("metrics", [])):
        assert set(item["expression"]) == {"nonportable_dialects"}
        (entry,) = item["expression"]["nonportable_dialects"]
        assert entry["dialect"] == "ADOBE_ANALYTICS"
        assert entry["expression"].strip()


def test_a_yaml_parser_reads_the_file_as_it_is(model: dict[str, Any]) -> None:
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(serialize(model)) == model


def test_the_file_is_strict_json(model: dict[str, Any]) -> None:
    def no_constant(name: str) -> None:
        raise AssertionError(f"{name} in the file")

    assert json.loads(serialize(model), parse_constant=no_constant) == model
