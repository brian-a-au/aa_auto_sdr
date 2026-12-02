"""The Ossie writer: two files, strict JSON, same bytes every run."""

from __future__ import annotations

from pathlib import Path

import pytest

from aa_auto_sdr.output import registry
from aa_auto_sdr.output.writers import ossie as writer_module
from aa_auto_sdr.output.writers.ossie import MODEL_SUFFIX, REPORT_SUFFIX, OssieWriter, serialize
from aa_auto_sdr.sdr.ossie import build_ossie
from tests.sdr import _ossie_docs as docs


def test_writes_two_files_and_returns_both(tmp_path: Path) -> None:
    paths = OssieWriter().write(docs.doc(), tmp_path / "demo.prod.ossie.json")
    assert paths == [tmp_path / "demo.prod.ossie.json", tmp_path / "demo.prod.ossie.portability.json"]
    model, report = build_ossie(docs.doc())
    assert paths[0].read_bytes() == serialize(model).encode("utf-8")
    assert paths[1].read_bytes() == serialize(report).encode("utf-8")


def test_only_the_two_files_are_left_in_the_folder(tmp_path: Path) -> None:
    OssieWriter().write(docs.doc(), tmp_path / "demo.prod.ossie.json")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["demo.prod.ossie.json", "demo.prod.ossie.portability.json"]


def test_a_target_without_the_suffix_gets_both_suffixes(tmp_path: Path) -> None:
    # An rsid can hold a dot, so the base name is never cut at a dot.
    paths = OssieWriter().write(docs.doc(), tmp_path / "my.suite")
    assert [p.name for p in paths] == ["my.suite" + MODEL_SUFFIX, "my.suite" + REPORT_SUFFIX]


def test_creates_the_output_folder(tmp_path: Path) -> None:
    paths = OssieWriter().write(docs.doc(), tmp_path / "new" / "demo.prod.ossie.json")
    assert all(p.is_file() for p in paths)


def test_serialize_form() -> None:
    assert serialize({"b": "é", "a": [1]}) == '{\n  "a": [\n    1\n  ],\n  "b": "é"\n}\n'


def test_serialize_rejects_nan() -> None:
    with pytest.raises(ValueError, match="Out of range float"):
        serialize({"a": float("nan")})


def test_nothing_is_written_when_serialization_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(writer_module, "build_ossie", lambda _doc: ({"ok": 1}, {"a": float("nan")}))
    with pytest.raises(ValueError, match="Out of range float"):
        OssieWriter().write(docs.doc(), tmp_path / "x.ossie.json")
    assert list(tmp_path.iterdir()) == []


def test_same_bytes_on_a_second_run(tmp_path: Path) -> None:
    first = OssieWriter().write(docs.doc(), tmp_path / "a" / "demo.prod.ossie.json")
    second = OssieWriter().write(docs.doc(), tmp_path / "b" / "demo.prod.ossie.json")
    assert [p.read_bytes() for p in first] == [p.read_bytes() for p in second]


def test_files_end_with_one_newline_and_are_utf8(tmp_path: Path) -> None:
    doc = docs.doc(dimensions=[docs.dimension("variables/evar1", "Campagne été")])
    model_path, _ = OssieWriter().write(doc, tmp_path / "demo.prod.ossie.json")
    raw = model_path.read_bytes()
    assert raw.endswith(b"}\n")
    assert not raw.endswith(b"\n\n")
    assert "Campagne été".encode() in raw


def test_registry_knows_the_format_and_no_alias_holds_it() -> None:
    assert registry.resolve_formats("ossie") == ["ossie"]
    for alias in ("all", "reports", "data", "ci"):
        assert "ossie" not in registry.resolve_formats(alias)
    registry.bootstrap()
    assert registry.get_writer("ossie").extension == ".ossie.json"
