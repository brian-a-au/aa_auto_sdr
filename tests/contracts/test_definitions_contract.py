"""Every node Adobe writes in a definition is read, and no reference in it is lost.

`NODES` holds one sample per node kind. A test compares it with the kinds that
`sdr/definitions.py` handles, so neither side can change alone. The samples
are then put into each other's operand slots, because Adobe nests them freely."""

from __future__ import annotations

import ast
import copy
import itertools
import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aa_auto_sdr.sdr import definitions, quality

FIXTURE = Path(__file__).parent.parent / "fixtures" / "definitions" / "aa_definitions.json"

ATTR = {"func": "attr", "name": "variables/evar1"}
EVENT = {"func": "event", "name": "metrics/orders"}
METRIC = {"func": "metric", "name": "metrics/visits"}
STRING_TESTS = [f"{no}{op}" for op in ("streq", "contains", "starts-with", "ends-with") for no in ("", "not-")]
NUMBER_TESTS = ["eq", "ne", "gt", "lt", "ge", "le"]

# One sample per `func`, by the place it stands in.
FORMULAS: dict[str, dict[str, Any]] = {
    "metric": METRIC,
    "number": {"func": "number", "val": 2.5},
    **{
        f: {"func": f, "col1": METRIC, "col2": METRIC} for f in ("add", "subtract", "multiply", "divide", *NUMBER_TESTS)
    },
    **{f: {"func": f, "col": METRIC} for f in ("negate", "abs", "round", "ceil", "floor")},
    "if": {"func": "if", "cond": METRIC, "then": METRIC, "else": METRIC},
    "segment": {"func": "segment", "segment_id": "s300_aa", "metric": METRIC},
}
CONTAINER = {"func": "container", "context": "hits", "pred": {"func": "exists", "val": ATTR}}
PREDICATES: dict[str, dict[str, Any]] = {
    "container": CONTAINER,
    "and": {"func": "and", "preds": [CONTAINER, CONTAINER]},
    "or": {"func": "or", "preds": [CONTAINER, CONTAINER]},
    "not": {"func": "not", "pred": CONTAINER},
    "without": {"func": "without", "pred": CONTAINER},
    "segment": {"func": "segment", "segment_id": "s300_bb"},
    **{f: {"func": f, "str": "x", "val": ATTR} for f in STRING_TESTS},
    **{f: {"func": f, "num": 3, "val": ATTR} for f in NUMBER_TESTS},
    **{f: {"func": f, "list": ["x", "y"], "val": ATTR} for f in ("streq-in", "not-streq-in")},
    **{f: {"func": f, "val": ATTR} for f in ("exists", "not-exists")},
    **{f: {"func": f, "evt": EVENT} for f in ("event-exists", "not-event-exists")},
}
SUBJECTS: dict[str, dict[str, Any]] = {"attr": ATTR, "event": EVENT, "total": {"func": "total", "evt": EVENT}}
# Read for its reference only. A summary shows it as unparsed.
UNSUMMARIZED: dict[str, tuple[dict[str, Any], str]] = {
    "segment-ref": ({"func": "segment-ref", "id": "s300_cc"}, "the definition docs promise no summary for it"),
    "sequence": ({"func": "sequence", "stream": [CONTAINER]}, "steps in time order have no one-line form"),
}
OPERANDS = {"col1", "col2", "col", "cond", "then", "else", "metric"}
CONTEXTS = ("hits", "visits", "visitors")


def handled_funcs(source: str) -> set[str]:
    """The node kinds a module compares a `func` with, in tuples, tables and plain comparisons."""
    tree = ast.parse(source)
    tables: dict[str, set[str]] = {}

    def texts(node: ast.expr) -> set[str]:
        if isinstance(node, ast.Name):
            return tables.get(node.id, set())
        items = node.keys if isinstance(node, ast.Dict) else getattr(node, "elts", [node])
        return {i.value for i in items if isinstance(i, ast.Constant) and isinstance(i.value, str)}

    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name):
                tables[target.id] = texts(node.value)
    # `_BINARY.update({... for ... in _COMPARISONS.items()})`
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        if (
            isinstance(call.func, ast.Attribute)
            and call.func.attr == "update"
            and isinstance(call.func.value, ast.Name)
        ):
            names = {n.id for a in call.args for n in ast.walk(a) if isinstance(n, ast.Name)}
            tables[call.func.value.id] |= set().union(*(tables.get(n, set()) for n in names))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            left = ast.unparse(node.left)
            if left == "func" or left.startswith("_func("):
                found |= set().union(*(texts(c) for c in node.comparators))
    return found


def test_the_samples_are_the_node_kinds_the_module_handles() -> None:
    samples = {*FORMULAS, *PREDICATES, *SUBJECTS, *UNSUMMARIZED}
    handled = handled_funcs(Path(definitions.__file__).read_text(encoding="utf-8"))
    unread = {"sequence"}  # shown as unparsed, and its parts are walked
    assert handled | unread == samples, (
        "add a sample for a new node kind; a kind that Adobe writes must not lose its reading. "
        f"Only in the module: {handled - samples}. Only here: {samples - handled - unread}."
    )
    code = "T = {'a': 1}\nif func == 'x' or func in T or func in ('b',) or _func(n) != 'c' or other == 'd': pass"
    assert handled_funcs(code) == {"x", "a", "b", "c"}


def _formulas() -> Iterator[dict[str, Any]]:
    """Each formula sample, alone and with every other expression in each of its operand slots."""
    for sample in FORMULAS.values():
        yield sample
        for slot in OPERANDS & set(sample):
            for operand in (*FORMULAS.values(), 0, 100, -1.5):
                yield {**sample, slot: operand}


def _predicates() -> Iterator[dict[str, Any]]:
    """Each predicate sample, alone, with each subject, and around every other predicate."""
    for sample in PREDICATES.values():
        yield sample
        for slot, subject in itertools.product({"val", "evt"} & set(sample), SUBJECTS.values()):
            yield {**sample, slot: subject}
        for inner in PREDICATES.values():
            if "preds" in sample:
                yield {**sample, "preds": [inner, CONTAINER, inner]}
            if "pred" in sample:
                yield {**sample, "pred": inner}


def test_every_nesting_of_known_nodes_has_a_full_summary() -> None:
    failures = []
    formulas, predicates = list(_formulas()), list(_predicates())
    assert len(formulas) > 300
    assert len(predicates) > 100
    for formula in formulas:
        text = definitions.summarize_formula({"func": "calc-metric", "formula": formula})
        if not text or "[unparsed" in text:
            failures.append(f"{json.dumps(formula)} -> {text!r}")
    for predicate, context in itertools.product(predicates, CONTEXTS):
        container = {"func": "container", "context": context, "pred": predicate}
        text = definitions.summarize_segment({"func": "segment", "container": container})
        if not text or "[unparsed" in text:
            failures.append(f"{json.dumps(container)} -> {text!r}")
    assert not failures, f"{len(failures)} definitions are not read in sdr/definitions.py\n" + "\n".join(failures[:20])


def nodes_in(value: Any) -> Iterator[dict[str, Any]]:
    """Every object anywhere in a JSON value."""
    if isinstance(value, dict):
        yield value
    for child in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from nodes_in(child)


def _saved_definitions() -> dict[str, dict[str, Any]]:
    """The definitions in the fixture file, as Adobe wrote them, by family."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_every_node_of_the_saved_definitions_is_read() -> None:
    summarize = {"calculated_metrics": definitions.summarize_formula, "segments": definitions.summarize_segment}
    saved = _saved_definitions()
    assert set(saved) == set(summarize)
    seen: set[str] = set()
    for family, by_name in saved.items():
        for name, definition in by_name.items():
            funcs = {n["func"] for n in nodes_in(definition) if "func" in n}
            seen |= funcs
            unparsed = set(re.findall(r"\[unparsed: ([^\]]+)\]", summarize[family](definition)))
            assert unparsed == funcs & set(UNSUMMARIZED), f"{family} {name}: not read: {unparsed}"
    assert len(seen) > 10


# --- references ---------------------------------------------------------------

# Text that a person wrote. It can look like an ID and is not a reference.
FREE_TEXT = {"str", "list", "description"}
ID_FORM = re.compile(r"(metrics|variables)/.+|s300\d*_\w+|cm300\d*_\w+")


def ids_in(definition: Any) -> set[str]:
    """Every ID in the JSON, found by its form and not by the kind of its node."""
    return {
        value
        for node in nodes_in(definition)
        for key, value in node.items()
        if key not in FREE_TEXT and isinstance(value, str) and ID_FORM.fullmatch(value)
    }


def test_no_reference_is_lost_even_inside_a_node_the_tool_does_not_know() -> None:
    known: list[Any] = [d for by_name in _saved_definitions().values() for d in by_name.values()]
    known += [*_formulas(), *_predicates(), *(node for node, _ in UNSUMMARIZED.values())]
    # A kind that Adobe adds later, around a known node and with an ID of its own.
    new: list[Any] = [{"func": "new-kind", "parts": [{"deeper": copy.deepcopy(node)}]} for node in known]
    new += [{"func": "new-kind", key: ident} for key, ident in NEW_KIND_IDS]
    new += [{key: ident} for key, ident in NEW_KIND_IDS]
    failures = []
    for definition in known + new:
        found = definitions.extract_references(definition)
        missing = ids_in(definition) - {*found.metrics, *found.segments, *found.dimensions}
        if missing:
            failures.append(f"{json.dumps(definition)}: {sorted(missing)}")
        if wrong := [d for d in found.dimensions if d.startswith("metrics/")] + [
            m for m in found.metrics if m.startswith("variables/")
        ]:
            failures.append(f"{json.dumps(definition)}: {wrong} in the wrong family")
    assert sum(bool(ids_in(d)) for d in known) > 400
    assert ids_in({"func": "x", "name": "metrics/a", "str": "metrics/b"}) == {"metrics/a"}
    assert not failures, f"{len(failures)} lost references: extend extract_references\n" + "\n".join(failures[:20])


NEW_KIND_IDS = [("name", "metrics/new"), ("name", "variables/new"), ("segment_id", "s300_new")]


# --- the case style of a name --------------------------------------------------

WORDS = [["visits"], ["evar1"], ["page", "views"], ["time", "per", "visit"], ["a", "b2", "cart"]]


def _names() -> set[str]:
    caps = [[w.capitalize() for w in words] for words in WORDS]
    return {
        *("_".join(w) for w in WORDS),
        *("-".join(w) for w in WORDS),
        *(w[0] + "".join(c[1:]) for w, c in zip(WORDS, caps, strict=True)),
        *("".join(c) for c in caps),
        *(" ".join(c) for c in caps),
        *(" ".join([c[0], *w[1:]]) for w, c in zip(WORDS, caps, strict=True)),
    }


def test_the_naming_audit_agrees_with_the_case_styles_of_a_policy() -> None:
    """The audit and the policy both name a case style. One name must not get two different answers."""
    buckets = set(quality.audit_naming(SimpleNamespace())["case_styles"]) - {"other"}
    assert buckets
    assert buckets < set(quality.CASE_STYLES)
    checked, title = 0, set()
    for name in _names():
        if name == name.upper():
            continue  # the detector puts names in capitals, such as RSID, in "other"
        styles = {b for b in buckets if quality.matches_case_style(name, b)}
        detected = quality._detect_case_style(name)
        if len(styles) == 1:  # a word such as "visits" fits more than one style
            checked += 1
            assert {detected} == styles, f"{name!r} follows {styles}, and the audit says {detected}"
        if quality.matches_case_style(name, "Title Case"):
            title.add(detected)
    assert checked > 10
    assert len(title) == 1, f"names in Title Case, as Adobe writes them, are split over {title}"
