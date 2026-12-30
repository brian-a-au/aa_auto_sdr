"""Whatever Adobe answers, a fetcher gives typed models, a degraded outcome, or a typed error.

The table `FETCHERS` holds every public fetcher, and a test compares it with
the source. Each fetcher then gets every odd payload, and rows in which each
field the fetcher reads is missing or holds junk. The second half does the
same one level lower: the real SDK runs over a fake HTTP layer, and each
request it makes fails in every way."""

from __future__ import annotations

import ast
import contextlib
import copy
import dataclasses
import inspect
import itertools
import json
import logging
import math
import threading
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal, TypeVar, Union, get_args, get_origin, get_type_hints
from urllib.parse import parse_qsl, quote

import pandas as pd
import pytest
import requests

from aa_auto_sdr.api import client as client_module
from aa_auto_sdr.api import fetch
from aa_auto_sdr.api.client import AaClient
from aa_auto_sdr.api.report_suite_index import ReportSuiteIndex
from aa_auto_sdr.api.resilience import RetryPolicy, with_retries
from aa_auto_sdr.api.vrs_source import VrsSource
from aa_auto_sdr.core.credentials import Credentials
from aa_auto_sdr.core.exceptions import (
    AaAutoSdrError,
    AmbiguousMatchError,
    ApiError,
    AuthError,
    ProductCheckFailedError,
    ReportSuiteNotFoundError,
    TransientApiError,
)
from tests.contracts._harness import CREDENTIALS, RSID, RSID_2, raw_suite

SRC = Path(fetch.__file__).parent.parent
NAN = float("nan")

# --- the surface -------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Fetcher:
    family: str  # the key of its rows in the fixture
    calls: tuple[Callable[[AaClient], Any], ...]  # every way to call it


def _preloads(client: AaClient) -> list[Any]:
    rows = fetch.fetch_report_suites_raw(client)
    return [None, rows, ReportSuiteIndex(rows)]


SUITE_NAME = raw_suite()["report_suite"]["name"]
STRATEGIES = get_args(fetch.NameMatchStrategy)

FETCHERS: dict[str, Fetcher] = {
    "fetch_report_suite": Fetcher(
        "report_suite",
        tuple(
            lambda c, i=i: fetch.fetch_report_suite(c, RSID, preloaded_suites=_preloads(c)[i] if i else None)
            for i in range(3)
        ),
    ),
    "fetch_report_suite_summaries": Fetcher("report_suite", (fetch.fetch_report_suite_summaries,)),
    "fetch_report_suites_raw": Fetcher("report_suite", (fetch.fetch_report_suites_raw,)),
    "resolve_rsid": Fetcher(
        "report_suite",
        tuple(
            lambda c, i=i, name=name, how=how: fetch.resolve_rsid(
                c, name, name_match=how, preloaded_suites=_preloads(c)[i] if i else None
            )
            for i, name, how in itertools.product(range(3), (RSID, SUITE_NAME), STRATEGIES)
        ),
    ),
    "fetch_dimensions": Fetcher("dimensions", (lambda c: fetch.fetch_dimensions(c, RSID),)),
    "fetch_metrics": Fetcher("metrics", (lambda c: fetch.fetch_metrics(c, RSID),)),
    "fetch_segments": Fetcher("segments", (lambda c: fetch.fetch_segments(c, RSID),)),
    "fetch_calculated_metrics": Fetcher("calculated_metrics", (lambda c: fetch.fetch_calculated_metrics(c, RSID),)),
    "fetch_virtual_report_suites": Fetcher(
        "virtual_report_suites",
        (
            lambda c: fetch.fetch_virtual_report_suites(c, RSID),
            lambda c: fetch.fetch_virtual_report_suites(c, RSID, count_only=True),
            lambda c: fetch.fetch_virtual_report_suites(c, RSID, source=VrsSource(c)),
        ),
    ),
    "fetch_virtual_report_suite_summaries": Fetcher(
        "virtual_report_suites", (fetch.fetch_virtual_report_suite_summaries,)
    ),
    "fetch_classification_datasets": Fetcher(
        "classification_datasets", (lambda c: fetch.fetch_classification_datasets(c, RSID),)
    ),
}

# Fetchers whose rows are not models. Their readers are in the table too, so the row rules run there.
RAW_FETCHERS = {"fetch_report_suites_raw": "hands over Adobe's rows as they came; resolve_rsid and others read them"}
# These look for one suite. "The listing has no such suite" is a true answer to a listing that could be read.
LOOKUPS = {"fetch_report_suite", "resolve_rsid"}


class Handle:
    """A stub SDK handle: every `getX` gives the same payload, and its name is noted."""

    def __init__(self, payload: Any) -> None:
        self._payload, self.called = payload, set()

    def __getattr__(self, name: str) -> Callable[..., Any]:
        assert name.startswith("get"), f"the tool called {name}, which does not read"
        self.called.add(name)
        return lambda *_a, **_k: self._payload


def _client(payload: Any) -> AaClient:
    return AaClient(handle=Handle(payload), company_id="testco", retry_policy=RetryPolicy(max_retries=0))


def _rows(family: str) -> list[dict[str, Any]]:
    """Two or more good rows of a family."""
    if family == "report_suite":
        return [raw_suite(RSID)[family], {**raw_suite(RSID_2)[family], "name": "Stage"}]
    rows = raw_suite()[family]
    return rows if len(rows) > 1 else [*rows, {**copy.deepcopy(rows[0]), "id": f"{rows[0]['id']}_2"}]


def sdk_reads(source: str) -> set[str]:
    """Names of the SDK methods that a module reads from a client handle."""
    return {
        node.attr
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) and node.value.attr == "handle"
    }


def test_every_fetcher_and_every_sdk_read_is_in_the_table() -> None:
    public = {
        name
        for name, fn in vars(fetch).items()
        if inspect.isfunction(fn) and fn.__module__ == fetch.__name__ and not name.startswith("_")
    }
    assert public == set(FETCHERS), "add each public fetcher of api/fetch.py to FETCHERS, with every way to call it"
    reads = set().union(*(sdk_reads(p.read_text(encoding="utf-8")) for p in SRC.rglob("*.py")))
    called: set[str] = set()
    for fetcher in FETCHERS.values():
        client = _client(_rows(fetcher.family))
        for call in fetcher.calls:
            call(client)
        called |= client.handle.called
    assert reads == called, "an SDK method is read in src/ and no fetcher in FETCHERS reaches it"
    assert sdk_reads("client.handle.getX(1)\nfoo.getY()") == {"getX"}


# --- a value against its annotation ------------------------------------------

JUNK: list[Any] = [None, NAN, math.inf, "", " ", "text", 7, 1.5, True, [], ["x"], [None], {}, {"k": "v"}]
# What str() makes of junk where JSON has another spelling: "None", "nan", "['x']", ...
PYTHON_TEXT = {str(v) for v in JUNK if not isinstance(v, str) and str(v) != json.dumps(v)}


def problems(value: Any, hint: Any, where: str = "result") -> Iterator[str]:
    """Every place where `value` does not have the type that `hint` states, or holds text Python made."""
    if isinstance(hint, TypeVar) or hint is Any:
        return
    origin, args = get_origin(hint), get_args(hint)
    if origin in (Union, types.UnionType):
        found = [list(problems(value, arg, where)) for arg in args]
        yield from min(found, key=len)
    elif origin is Literal:
        if value not in args:
            yield f"{where} is {value!r}, not one of {args}"
    elif dataclasses.is_dataclass(origin or hint):
        cls = origin or hint
        if type(value) is not cls:
            yield f"{where} is {type(value).__name__}, not {cls.__name__}"
            return
        known = dict(zip(getattr(cls, "__parameters__", ()), args, strict=False))
        for name, field_hint in get_type_hints(cls).items():
            inner = field_hint
            if typevars := getattr(field_hint, "__parameters__", ()):
                inner = field_hint[tuple(known.get(t, Any) for t in typevars)]
            yield from problems(getattr(value, name), inner, f"{where}.{name}")
    elif origin is tuple:
        if type(value) is not tuple or len(value) != len(args):
            yield f"{where} is {value!r}, not a tuple of {len(args)}"
            return
        for i, (item, arg) in enumerate(zip(value, args, strict=True)):
            yield from problems(item, arg, f"{where}[{i}]")
    elif origin in (list, dict):
        if type(value) is not origin:
            yield f"{where} is {type(value).__name__}, not {origin.__name__}"
            return
        for key, item in enumerate(value) if origin is list else value.items():
            yield from problems(item, args[-1], f"{where}[{key!r}]")
    elif type(value) is not (type(None) if hint is None else hint):
        yield f"{where} is {type(value).__name__} ({value!r}), not {getattr(hint, '__name__', hint)}"
    elif type(value) is str and value in PYTHON_TEXT:
        yield f"{where} is the text {value!r}, which str() made of a value that is not text"


def test_the_checker_reports_planted_problems() -> None:
    from aa_auto_sdr.api import models

    good = models.ReportSuite("r", "n", None, None, None)
    assert list(problems([good], list[models.ReportSuite])) == []
    for bad in ("nan", None, 5, "['x']"):
        assert list(problems(models.ReportSuite("r", bad, None, None, None), models.ReportSuite))
    outcome = models.FetchOutcome.healthy([good, "row"])
    assert list(problems(outcome, models.FetchOutcome[models.ReportSuite])) == [
        "result.data[1] is str, not ReportSuite"
    ]
    assert list(problems(True, int))
    assert {"None", "nan", "['x']", "{'k': 'v'}"} <= PYTHON_TEXT


# --- payloads ----------------------------------------------------------------

ERROR_BODIES: list[Any] = [
    {"errorCode": "invalid_data", "errorDescription": "Unable to read", "errorId": "1"},
    {"error_code": "403025", "message": "Profile is not valid"},
    {"error_code": "429050", "message": "Too many requests"},
    {"error": "Request Error"},
    {"message": "Internal error"},
]
# Not a list of rows at all. A healthy empty result would read as "the suite has none".
NOT_LISTINGS: list[Any] = [None, "text", 7, True, {}, {"content": []}, *ERROR_BODIES]
# A list in which no row can be used.
NO_USABLE_ROW: list[Any] = [
    ["text"],
    [None],
    [["x"]],
    [{}],
    *([body] for body in ERROR_BODIES),
    pd.DataFrame([{"other": 1}]),
]


class Run:
    """The outcome of one fetcher call, in the three allowed forms."""

    def __init__(self, call: Callable[[AaClient], Any], payload: Any) -> None:
        self.error: Exception | None = None
        self.value: Any = None
        records: list[logging.LogRecord] = []
        handler = logging.Handler(logging.WARNING)
        handler.emit = records.append  # type: ignore[method-assign]
        fetch.logger.addHandler(handler)
        fetch.logger.propagate = False  # thousands of records would hide the failure message
        try:
            self.value = call(_client(payload))
        except Exception as exc:
            self.error = exc
        finally:
            fetch.logger.removeHandler(handler)
            fetch.logger.propagate = True
        self.rows = getattr(self.value, "data", self.value)
        self.healthy = self.error is None and getattr(self.value, "status", "healthy") == "healthy"
        self.warned = bool(records)

    def __str__(self) -> str:
        return repr(self.error) if self.error else f"{self.value!r}"[:300]

    def violations(self, name: str) -> Iterator[str]:
        """Rules that hold for every payload."""
        if self.error is not None:
            allowed = (ApiError, ReportSuiteNotFoundError, AmbiguousMatchError) if name in LOOKUPS else ApiError
            if not isinstance(self.error, allowed):
                yield f"{type(self.error).__name__} escaped: {self.error}"
            return
        if name in RAW_FETCHERS:
            return
        yield from problems(self.value, get_type_hints(getattr(fetch, name))["return"])
        models_ = [r for r in self.rows if dataclasses.is_dataclass(r)] if isinstance(self.rows, list) else []
        ids = [getattr(m, dataclasses.fields(m)[0].name) for m in models_]
        if len(ids) != len(set(ids)):
            yield f"ids are repeated: {ids}"
        try:
            json.dumps([dataclasses.asdict(m) for m in models_], allow_nan=False)
        except (TypeError, ValueError) as exc:
            yield f"the result cannot be written as JSON: {exc}"


def _report(failures: list[str]) -> None:
    shown = "\n".join(dict.fromkeys(failures))
    assert not failures, f"{len(failures)} problems. Normalize the value in api/fetch.py.\n{shown[:6000]}"


def test_a_payload_with_no_usable_row_is_never_a_healthy_empty_result() -> None:
    failures = []
    for name, fetcher in FETCHERS.items():
        cases = [(p, True) for p in NOT_LISTINGS]
        cases += [(p, False) for p in NO_USABLE_ROW if name not in RAW_FETCHERS]
        for (payload, whole), call in itertools.product(cases, fetcher.calls):
            run = Run(call, copy.deepcopy(payload))
            found = list(run.violations(name))
            if run.healthy:
                found.append("a broken answer was reported as a good result")
            elif whole and run.error is not None and not isinstance(run.error, ApiError):
                found.append("the listing could not be read, so the error must be an ApiError")
            failures += [f"{name} {str(payload)[:60]!r}: {text} -> {run}" for text in found]
        for empty in ([], pd.DataFrame()):
            run = Run(fetcher.calls[0], empty)
            if name not in LOOKUPS and not (run.healthy and run.rows == []):
                failures.append(f"{name}: an empty listing is a good answer, got {run}")
    _report(failures)


def test_the_documented_classification_answer_is_read() -> None:
    """The sample answer in Adobe's guide to the classifications endpoint. It is an object, not a list."""
    metrics = [{"id": ["evar5"], "datasets": ["d1"]}, {"id": ["evar11"], "datasets": ["d2", "d1"]}]
    (call,) = FETCHERS["fetch_classification_datasets"].calls
    run = Run(call, {"report_suite_id": RSID, "metrics": metrics})
    assert run.healthy
    assert [row.id for row in run.rows] == ["d1", "d2"]
    assert Run(call, {"report_suite_id": RSID, "metrics": []}).healthy
    for bad in ([{"id": ["evar5"]}], ["evar5"], [{"id": ["evar5"], "datasets": [None]}]):
        assert not Run(call, {"report_suite_id": RSID, "metrics": bad}).healthy


class Recorder(dict[str, Any]):
    """A row that notes the path of each key that is read from it."""

    def __init__(self, row: dict[str, Any], seen: set[tuple[str, ...]], path: tuple[str, ...] = ()) -> None:
        super().__init__({k: Recorder(v, seen, (*path, k)) if isinstance(v, dict) else v for k, v in row.items()})
        self.seen, self.path = seen, path

    def get(self, key: str, default: Any = None) -> Any:
        self.seen.add((*self.path, key))
        return super().get(key, default)

    def __getitem__(self, key: str) -> Any:
        self.seen.add((*self.path, key))
        return super().__getitem__(key)


def _read_paths(fetcher: Fetcher) -> set[tuple[str, ...]]:
    seen: set[tuple[str, ...]] = set()
    for call in fetcher.calls:
        call(_client([Recorder(row, seen) for row in _rows(fetcher.family)]))
    return seen


def _with(row: dict[str, Any], path: tuple[str, ...], *value: Any) -> dict[str, Any]:
    """A copy of `row` with the value at `path` replaced, or removed when no value is given."""
    row = copy.deepcopy(row)
    inner = row
    for key in path[:-1]:
        inner = inner[key]
    inner.pop(path[-1], None)
    if value:
        inner[path[-1]] = value[0]
    return row


# A row with junk here belongs to no known suite, so it is rightly left out.
OWNER_KEYS = {"virtual_report_suites": {("parentRsid",)}}


def test_junk_in_any_field_gives_typed_values_and_loses_no_row() -> None:
    failures = []
    cases = 0
    for name, fetcher in FETCHERS.items():
        first, *others = _rows(fetcher.family)
        # The last one stands for a field that Adobe adds later. The tool keeps such fields.
        paths = _read_paths(fetcher) | {(key,) for key in first} | {("aFieldOfTomorrow",)}
        assert len(paths) > 3, name
        rows = [_with(first, path) for path in paths] + [
            _with(first, path, copy.deepcopy(junk)) for path, junk in itertools.product(paths, JUNK)
        ]
        lost_ok = [p in OWNER_KEYS.get(fetcher.family, ()) for p in paths]
        lost_ok += [p in OWNER_KEYS.get(fetcher.family, ()) for p, _ in itertools.product(paths, JUNK)]
        for row, may_drop in zip(rows, lost_ok, strict=True):
            for payload in ([row, *others], pd.DataFrame([row, *others])):
                for call in fetcher.calls:
                    cases += 1
                    run = Run(call, payload)
                    found = list(run.violations(name))
                    is_models = run.healthy and isinstance(run.rows, list) and name not in RAW_FETCHERS
                    if is_models and not run.warned and not may_drop and len(run.rows) != 1 + len(others):
                        found.append("a row was left out, with no warning and no degraded status")
                    failures += [f"{name} {str(row)[:200]}: {text}" for text in found]
    assert cases > 1000
    _report(failures)


def test_repeated_rows_in_any_order_give_one_result() -> None:
    failures = []
    for name, fetcher in FETCHERS.items():
        first, *others = _rows(fetcher.family)
        id_key = next(iter(first))
        changed = {
            k: (f"other {v}" if isinstance(v, str) and k not in (id_key, "parentRsid") else v) for k, v in first.items()
        }
        rows = [first, *others, first, changed, {**first, "added": 1}]
        orders = [rows[i:] + rows[:i] for i in range(len(rows))] + [rows[::-1]]
        for call in fetcher.calls:
            results = {}
            for order in orders:
                run = Run(call, copy.deepcopy(order))
                failures += [f"{name}: {text}" for text in run.violations(name)]
                seen = sorted(map(repr, run.rows)) if isinstance(run.rows, list) else repr(run.error or run.value)
                results[repr(seen)] = order
            if len(results) > 1:
                failures.append(f"{name}: the result depends on the order of the rows: {list(results)}")
    _report(failures)


def test_text_that_python_made_of_a_missing_value_matches_no_suite() -> None:
    """A suite with no name is not a suite named "nan"."""
    failures = []
    for junk, how, frame in itertools.product(JUNK, STRATEGIES, (False, True)):
        if str(junk) not in PYTHON_TEXT or isinstance(junk, bool):  # names match in any case, so "True" finds "true"
            continue
        for field in ("name", "rsid"):
            rows = [{**raw_suite()["report_suite"], field: junk}, _rows("report_suite")[1]]
            client = _client(pd.DataFrame(rows) if frame else rows)
            for preload in _preloads(client):
                with contextlib.suppress(ReportSuiteNotFoundError):
                    found = fetch.resolve_rsid(client, str(junk), name_match=how, preloaded_suites=preload)
                    failures.append(f"{str(junk)!r} matched {found} by {field} ({how})")
    _report(failures)


# --- the real SDK over a fake HTTP layer -------------------------------------

BODY_403 = {"error_code": "403025", "message": "Profile is not valid"}
BODY_404 = {"errorCode": "not_found", "errorDescription": "Not found", "errorId": "1"}
BODY_429 = {"error_code": "429050", "message": "Too many requests"}
LONG = "x" * 5000


@dataclasses.dataclass(frozen=True)
class Fault:
    status: int = 200
    body: Any = None  # str is sent as it is, anything else as JSON
    raises: type[Exception] | None = None


FAULTS: dict[str, Fault] = {
    "401": Fault(401, BODY_403),
    "403": Fault(403, BODY_403),
    "404": Fault(404, BODY_404),
    "429": Fault(429, BODY_429),
    "500": Fault(500, "<html>error</html>"),
    "503": Fault(503, "<html>error</html>"),
    "html": Fault(200, "<html>sign in to the network</html>"),
    "empty": Fault(200, ""),
    "null": Fault(200, None),
    "text": Fault(200, "text in quotes"),
    "list": Fault(200, ["x"]),
    "object": Fault(200, {}),
    "error": Fault(200, BODY_404),
    "connection": Fault(raises=requests.ConnectionError),
    "timeout": Fault(raises=requests.Timeout),
}
FAULTS["text"] = Fault(200, json.dumps("text in quotes"))
NO_ANSWER = {name for name, f in FAULTS.items() if f.raises}
# Faults after which the same request can work, so the tool must ask again.
BUSY = {"429", "500", "503"} | NO_ANSWER

TOKEN, DISCOVERY = "token", "discovery/me"


class FakeAdobe:
    """Answers every HTTP request of the process. `fault` breaks one request, for `times` calls.

    No row has the field `absent`.
    """

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.broken = ""
        self.fault = Fault()
        self.times = 0
        self.absent = ""

    def key(self, request: requests.PreparedRequest) -> str:
        """The name of a request: its path, and its page for a later page."""
        url = request.url or ""
        if "/ims/token" in url:
            return TOKEN if TOKEN not in self.requests else f"{TOKEN} 2"
        path = url.split("?")[0].split("analytics.adobe.io/")[1]
        page = next((p[5:] for p in url.partition("?")[2].split("&") if p.startswith("page=")), "0")
        return f"{path} page {page}" if page != "0" else path

    def send(self, request: requests.PreparedRequest, **_kwargs: Any) -> requests.Response:
        key = self.key(request)
        self.requests.append(key)
        if key == self.broken and self.times > 0:
            self.times -= 1
            if self.fault.raises:
                # A real error text can repeat the request: the URL, the token, and the form of a sign-in.
                form = f"{request.body} {dict(parse_qsl(str(request.body)))}" if request.body else ""
                raise self.fault.raises(f"{request.url} {request.headers.get('Authorization')} {form} {LONG}")
            return self._response(request, self.fault.status, self.fault.body)
        query = dict(parse_qsl((request.url or "").partition("?")[2]))
        return self._response(request, 200, self._good(key, query.get("expansion", "").split(","), self.absent))

    @staticmethod
    def _response(request: requests.PreparedRequest, status: int, body: Any) -> requests.Response:
        response = requests.Response()
        response.status_code = status
        response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
        response.request, response.url = request, request.url or ""
        return response

    @staticmethod
    def _good(key: str, asked: list[str], absent: str = "") -> Any:
        path, _, page = key.partition(" page ")
        if path.startswith(TOKEN):
            return {"access_token": "made.up.token", "expires_in": 86_400}
        if path == DISCOVERY:
            return {"imsOrgs": [{"companies": [{"globalCompanyId": "testco", "companyName": "Test"}]}]}
        family = next(f for part, f in _LISTINGS.items() if part in path)
        unasked = _ON_REQUEST.get(family, set()) - set(asked) | {absent}
        rows = [{k: v for k, v in row.items() if k not in unasked} for row in _rows(family)]
        if family in UNPAGED:
            return rows
        number = int(page or 0)
        return {"content": rows[number : number + 1], "totalPages": len(rows), "lastPage": number == len(rows) - 1}


# Part of the path -> family. The first match counts.
_LISTINGS = {
    "virtualreportsuites": "virtual_report_suites",
    "collections/suites": "report_suite",
    "classifications": "classification_datasets",
    "calculatedmetrics": "calculated_metrics",
    "segments": "segments",
    "dimensions": "dimensions",
    "metrics": "metrics",
}
# Fields that Adobe sends only when `expansion` in the URL names them.
_ON_REQUEST = {
    "virtual_report_suites": {
        *("parentRsid", "timezone", "timezoneZoneinfo", "segmentList", "description", "modified"),
        *("compatibility", "curatedComponents", "type"),
    },
    "report_suite": {"name", "parentRsid", "currency", "calendarType", "timezoneZoneinfo"},
    "segments": {"created", "modified", "tags", "compatibility", "definition"},
    "calculated_metrics": {"definition", "modified", "tags", "categories", "compatibility"},
    "dimensions": {"tags"},
    "metrics": {"tags"},
}
UNPAGED = {"dimensions", "metrics", "classification_datasets"}
CREDS = Credentials(**{k.lower(): v for k, v in CREDENTIALS.items()}, source="env")
RETRIES = 2


@pytest.fixture
def adobe(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAdobe]:
    import aanalytics2.config as sdk_config

    fake = FakeAdobe()
    monkeypatch.setattr(requests.Session, "send", lambda _self, request, **kw: fake.send(request, **kw))
    monkeypatch.setattr("time.sleep", lambda _s: None)
    saved = [(d, dict(d)) for d in (sdk_config.config_object, sdk_config.header)]
    yield fake
    for live, before in saved:
        live.clear()
        live.update(before)


def _sign_in() -> AaClient:
    return AaClient.from_credentials(CREDS, retry_policy=RetryPolicy(max_retries=RETRIES))


# (caller, request, fault) that is asked once even when the answer is busy, with the reason.
ASKED_ONCE = {
    **dict.fromkeys(
        itertools.product(("sign-in",), (TOKEN, f"{TOKEN} 2"), BUSY),
        "the SDK signs in once, and a wrong secret must not be sent again and again",
    ),
    **dict.fromkeys(
        itertools.product(
            ("fetch_virtual_report_suites",), ("api/testco/reportsuites/virtualreportsuites",), BUSY - NO_ANSWER
        ),
        "KeyError('content') is also what a tenant with no virtual suites gives, each time",
    ),
}


def _expected(key: str, fault: str) -> tuple[type[Exception], ...]:
    """The error classes that say what went wrong with a request."""
    if fault in NO_ANSWER or "api/" in key:
        return (ApiError,)
    if key == DISCOVERY:
        refused = (AuthError,) if fault in ("401", "403") else (ApiError,)
        return (ProductCheckFailedError,) if fault in BUSY else refused
    return (AuthError,) if fault in ("401", "403", "404") else (AuthError, ApiError)


def _break_each_request(adobe: FakeAdobe, call: Callable[[], Any], label: str) -> Iterator[str]:
    """Break each request that `call` makes, in every way, and yield what breaks the rules."""
    adobe.requests, adobe.broken = [], ""
    good = call()
    keys = list(dict.fromkeys(adobe.requests))
    assert keys, f"{label} made no request"
    for key, (fault, answer) in itertools.product(keys, FAULTS.items()):
        case = f"{label}: {key} answers {fault}"
        in_sign_in = "api/" not in key
        adobe.broken, adobe.fault, adobe.requests, adobe.times = key, answer, [], 10**6
        try:
            value = call()
        except Exception as exc:
            if not isinstance(exc, _expected(key, fault)) or type(exc).__name__.startswith("_"):
                yield f"{case}: got {type(exc).__name__}, not {_expected(key, fault)}: {exc}"[:400]
            elif in_sign_in and isinstance(exc, ApiError) and exc.no_answer != (fault in NO_ANSWER):
                yield f"{case}: no_answer is {exc.no_answer}"
            if in_sign_in and len(str(exc)) > 500:
                yield f"{case}: the message has {len(str(exc))} characters"
            yield from (f"{case}: {leak}" for leak in _leaks(str(exc)))
        else:
            if getattr(value, "status", "healthy") == "healthy":
                yield f"{case}: reported as a good result {value!r}"[:300]

        busy = fault in BUSY and (label, key, fault) not in ASKED_ONCE
        tries = adobe.requests.count(key)
        if (busy or in_sign_in or fault in BUSY) and tries != (RETRIES + 1 if busy else 1):
            yield f"{case}: asked {tries} times with {RETRIES} retries, or correct ASKED_ONCE"
        if busy:
            adobe.requests, adobe.times = [], 1
            try:
                healed = call()
            except AaAutoSdrError as exc:
                yield f"{case} once: not asked again: {exc}"[:300]
            else:
                if repr(healed) != repr(good):
                    yield f"{case} once: the result is not the complete one: {healed!r}"[:300]


def test_a_failed_request_is_a_typed_error_and_never_a_short_listing(
    adobe: FakeAdobe, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="aa_auto_sdr")
    failures = list(_break_each_request(adobe, lambda: _sign_in().company_id, "sign-in"))
    assert set(adobe.requests) == {TOKEN, f"{TOKEN} 2", DISCOVERY}
    adobe.broken = ""
    client = _sign_in()
    for name, fetcher in FETCHERS.items():
        failures += _break_each_request(adobe, lambda call=fetcher.calls[0]: call(client), name)
        assert fetcher.family in UNPAGED or any(" page " in k for k in adobe.requests), f"{name} read one page only"
    for record in caplog.records:
        text = f"{record.getMessage()} {[v for v in vars(record).values() if isinstance(v, str)]}"
        failures += [f"log record {record.msg!r}: {leak}" for leak in _leaks(text)]
    _report(failures)


def test_each_fetcher_asks_for_every_field_that_it_reads(adobe: FakeAdobe) -> None:
    """Through the real SDK, a fetcher gives what it gives for rows that hold every field."""
    client = _sign_in()
    for name, fetcher in FETCHERS.items():
        whole = _client(_rows(fetcher.family))
        for number, call in enumerate(fetcher.calls):
            sent, expected = repr(call(client)), repr(call(whole))
            assert sent == expected, f"{name}, call {number}: ask the SDK for the full rows, e.g., extended_info=True"
    kept = {row["id"]: row for row in FakeAdobe._good("api/testco/segments", ["tags"])["content"]}
    assert all("tags" in row and "definition" not in row for row in kept.values())


def _outcome(call: Callable[[AaClient], Any], client: AaClient) -> str:
    try:
        return repr(call(client))
    except AaAutoSdrError as exc:
        return type(exc).__name__


def test_a_field_that_adobe_leaves_out_of_every_row_stops_no_fetch(adobe: FakeAdobe) -> None:
    """The SDK can look for a column that Adobe did not send. The result is what the rows without the field give."""
    client = _sign_in()
    cases, failures = 0, []
    for name, fetcher in FETCHERS.items():
        rows = _rows(fetcher.family)
        for adobe.absent in sorted({field for row in rows for field in row}):
            kept = [{k: v for k, v in row.items() if k != adobe.absent} for row in rows]
            for call in fetcher.calls:
                cases += 1
                try:
                    sent = _outcome(call, client)
                except Exception as exc:
                    sent = f"{type(exc).__name__} escaped"
                if sent != (expected := _outcome(call, _client(kept))):
                    failures.append(f"{name} with no {adobe.absent!r}: {sent[:200]}\n    and not {expected[:200]}")
    assert cases > 100
    _report(failures)


def _leaks(text: str) -> Iterator[str]:
    """The secret, or more of the client ID than its mask shows."""
    if CREDS.secret in text or quote(CREDS.secret, safe="") in text:
        yield "the text holds the secret"
    windows = {CREDS.client_id[i : i + 6] for i in range(len(CREDS.client_id) - 5)}
    if any(w in text for w in windows):
        yield f"the text shows more of the client ID than the mask: {text[:200]}"


def test_the_leak_check_reports_a_planted_leak() -> None:
    assert list(_leaks(f"secret {CREDS.secret}"))
    assert list(_leaks(CREDS.client_id[:8]))
    assert not list(_leaks(client_module.mask_client_id(CREDS.client_id)))


# --- the retry policy --------------------------------------------------------

# Longer than this, time.sleep() raises on some platform (Windows waits at most 2**32 ms).
LONGEST_SLEEP = min(threading.TIMEOUT_MAX, 4_294_967)


def test_every_accepted_retry_policy_gives_delays_that_can_be_slept(monkeypatch: pytest.MonkeyPatch) -> None:
    delays: list[float] = []
    monkeypatch.setattr("aa_auto_sdr.api.resilience.time.sleep", delays.append)

    def busy() -> None:
        raise TransientApiError("busy")

    numbers = [-1.0, 0.0, 5e-324, 1e-9, 0.5, 10.0, 86_400.0, 1e10, 1e308, NAN, math.inf]
    accepted = 0
    failures = []
    for retries, base, cap in itertools.product((-1, 0, 1, 5000), numbers, numbers):
        try:
            policy = RetryPolicy(max_retries=retries, base_delay=base, max_delay=cap)
        except ValueError:
            continue
        accepted += 1
        for jitter in (0.0, 1.0):
            delays.clear()
            monkeypatch.setattr(
                "aa_auto_sdr.api.resilience.random.uniform", lambda a, b, jitter=jitter: a + (b - a) * jitter
            )
            try:
                with_retries(busy, policy=policy)
            except TransientApiError:
                pass
            except Exception as exc:
                failures.append(f"{policy}: {type(exc).__name__} at retry {len(delays)}: {exc}")
                continue
            if len(delays) != max(retries, 0):
                failures.append(f"{policy}: {len(delays)} retries")
            bad = [d for d in delays if not (math.isfinite(d) and 0 <= d <= min(cap, LONGEST_SLEEP))]
            if bad:
                failures.append(f"{policy}: a delay of {bad[0]} seconds")
    assert accepted > 10
    assert not failures, "RetryPolicy must refuse the value, or with_retries must bound the delay\n" + "\n".join(
        failures[:20]
    )
