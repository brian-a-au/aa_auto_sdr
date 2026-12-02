"""A hand-built SdrDocument shared by the Ossie tests."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from typing import Any

from aa_auto_sdr.api import models
from aa_auto_sdr.sdr.document import COMPONENT_FAMILIES, SdrDocument

CM_DEFINITION = {
    "func": "calc-metric",
    "formula": {
        "func": "divide",
        "col1": {"func": "metric", "name": "metrics/revenue"},
        "col2": {"func": "metric", "name": "metrics/orders"},
    },
}
SEGMENT_DEFINITION = {"container": {"context": "visits", "func": "container"}, "func": "segment"}


def dimension(component_id: str, name: str, **fields: Any) -> models.Dimension:
    base: dict[str, Any] = {
        "type": "string",
        "category": None,
        "parent": "",
        "pathable": False,
        "description": None,
    }
    return models.Dimension(id=component_id, name=name, **{**base, **fields})


def metric(component_id: str, name: str, **fields: Any) -> models.Metric:
    base: dict[str, Any] = {
        "type": "int",
        "category": None,
        "precision": 0,
        "segmentable": True,
        "description": None,
    }
    return models.Metric(id=component_id, name=name, **{**base, **fields})


def calculated_metric(component_id: str = "cm1", **fields: Any) -> models.CalculatedMetric:
    base: dict[str, Any] = {
        "name": "AOV",
        "description": "Average order value",
        "rsid": "demo.prod",
        "owner_id": 7,
        "polarity": "positive",
        "precision": 2,
        "type": "currency",
        "definition": CM_DEFINITION,
    }
    return models.CalculatedMetric(id=component_id, **{**base, **fields})


def segment(component_id: str = "s1", **fields: Any) -> models.Segment:
    base: dict[str, Any] = {
        "name": "Mobile",
        "description": "Mobile visits",
        "rsid": "demo.prod",
        "owner_id": 7,
        "definition": SEGMENT_DEFINITION,
    }
    return models.Segment(id=component_id, **{**base, **fields})


def doc(**overrides: Any) -> SdrDocument:
    base = SdrDocument(
        report_suite=models.ReportSuite(
            rsid="demo.prod", name="Demo Prod", timezone="US/Pacific", currency="USD", parent_rsid=None
        ),
        dimensions=[
            dimension("variables/evar1", "Campaign", description="Tracking code", category="Conversion", tags=["mkt"]),
            dimension("variables/page", "Page"),
        ],
        metrics=[
            metric("metrics/revenue", "Revenue", type="currency", precision=2),
            metric("metrics/page", "Page Metric"),
        ],
        segments=[segment()],
        calculated_metrics=[calculated_metric()],
        virtual_report_suites=[
            models.VirtualReportSuite(
                id="vrs1", name="VRS One", parent_rsid="demo.prod", timezone=None, description=None
            )
        ],
        classifications=[models.ClassificationDataset(id="cd1", name="Dataset One", rsid="demo.prod")],
        captured_at=datetime(2026, 4, 25, 17, 30, tzinfo=UTC),
        tool_version="1.26.1",
        collected_components=COMPONENT_FAMILIES,
    )
    return dataclasses.replace(base, **overrides)
