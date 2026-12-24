"""Apache Ossie writer. Self-registers with the registry on import.

Two files are written with the same base name: `<base>.ossie.json` is the
semantic model and `<base>.ossie.portability.json` is the portability report.
The mapping itself is the pure `sdr.ossie` module."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from aa_auto_sdr.core.atomic_io import atomic_write_text
from aa_auto_sdr.output.registry import register_writer
from aa_auto_sdr.sdr.document import SdrDocument
from aa_auto_sdr.sdr.ossie import build_ossie

logger = logging.getLogger(__name__)

MODEL_SUFFIX = ".ossie.json"
REPORT_SUFFIX = ".ossie.portability.json"


def serialize(document: dict[str, Any]) -> str:
    """Serialize a document as strict JSON with sorted keys and a trailing newline.

    NaN and Infinity are rejected (`allow_nan=False`), so they can never reach
    a file. A YAML parser reads the result as it is.
    """
    return json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


class OssieWriter:
    extension = MODEL_SUFFIX

    def write(self, doc: SdrDocument, output_path: Path) -> list[Path]:
        started = time.monotonic()
        # An rsid can hold a dot, so the base name is cut only at the model
        # suffix and never with `Path.with_suffix`.
        name = output_path.name
        base = name.removesuffix(MODEL_SUFFIX)
        model_path = output_path.with_name(base + MODEL_SUFFIX)
        report_path = output_path.with_name(base + REPORT_SUFFIX)

        # Both documents are serialized before anything is written, so a value
        # that is not strict JSON raises and leaves no file behind.
        model, report = build_ossie(doc)
        model_text = serialize(model)
        report_text = serialize(report)
        # newline="": the same bytes on every platform.
        model_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(model_path, model_text, encoding="utf-8", newline="")
        atomic_write_text(report_path, report_text, encoding="utf-8", newline="")

        duration_ms = int((time.monotonic() - started) * 1000)
        logger.info(
            "output_write format=ossie output_path=%s count=2 duration_ms=%s",
            str(model_path),
            duration_ms,
            extra={
                "format": "ossie",
                "output_path": str(model_path),
                "count": 2,
                "duration_ms": duration_ms,
                "rsid": doc.report_suite.rsid,
            },
        )
        return [model_path, report_path]


register_writer("ossie", OssieWriter())
