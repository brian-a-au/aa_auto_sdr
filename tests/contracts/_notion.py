"""A stand-in for the Notion API, behind the real `notion_client` and `httpx`.

It keeps pages and databases in memory, refuses a request over a documented limit
(https://developers.notion.com/reference/request-limits), and can fail any call.
The real client sits in front of it, so its errors, retries and JSON encoding are real."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import notion_client
import pytest
from notion_client.errors import APIErrorCode, InvalidPathParameterError, NotionClientErrorBase

MAX_CHILDREN = 100
MAX_BLOCKS = 1000
MAX_TEXT = 2000
MAX_PAYLOAD = 500_000

_REAL_CLIENT = notion_client.Client
_STATUS = {
    "unauthorized": 401, "restricted_resource": 403, "object_not_found": 404, "rate_limited": 429,
    "conflict_error": 409, "internal_server_error": 500, "service_unavailable": 503, "gateway_timeout": 504,
}  # fmt: skip

Fault = Callable[[httpx.Request], httpx.Response]


def _answer(status: int, **body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


def _raises(error: Exception) -> Fault:
    def fault(_request: httpx.Request) -> httpx.Response:
        raise error

    return fault


def _leaves(cls: type) -> list[type]:
    below = [leaf for sub in cls.__subclasses__() for leaf in _leaves(sub)]
    return below or [cls]


def faults() -> dict[str, Fault]:
    """Every way a call can fail: each API error code, each transport error of httpx,
    pages from a proxy in place of JSON, and an error of the system."""
    out: dict[str, Fault] = {
        code.value: lambda _r, c=code.value: _answer(_STATUS.get(c, 400), object="error", code=c, message=f"no: {c}")
        for code in APIErrorCode
    }
    out |= {cls.__name__: _raises(cls("planted")) for cls in _leaves(httpx.RequestError)}
    out["proxy error page"] = lambda _r: httpx.Response(502, html="<h1>Bad gateway</h1>")
    out["login page of a proxy"] = lambda _r: httpx.Response(200, html="<h1>Sign in</h1>")
    out["invalid path"] = _raises(InvalidPathParameterError())
    out["system error"] = _raises(OSError(5, "planted"))
    return out


def client_errors() -> set[type]:
    return set(_leaves(NotionClientErrorBase))


def _walk(blocks: list[dict[str, Any]]) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]]]]:
    for block in blocks:
        children = block[block["type"]].get("children", [])
        yield block, children
        yield from _walk(children)


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        if isinstance(value.get("content"), str):
            yield value["content"]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _texts(item)


def broken_limit(body: dict[str, Any], size: int) -> str | None:
    """The first documented limit that a request breaks."""
    blocks = list(_walk(body.get("children", [])))
    if size > MAX_PAYLOAD:
        return f"the payload has {size} bytes, over {MAX_PAYLOAD}"
    if len(blocks) > MAX_BLOCKS:
        return f"{len(blocks)} blocks in one request, over {MAX_BLOCKS}"
    most = max([len(body.get("children", [])), *(len(c) for _, c in blocks)], default=0)
    if most > MAX_CHILDREN:
        return f"{most} children in one list, over {MAX_CHILDREN}"
    longest = max(map(len, _texts(body)), default=0)
    if longest > MAX_TEXT:
        return f"a rich text of {longest} characters, over {MAX_TEXT}"
    for block, children in blocks:
        if block["type"] == "table":
            width = block["table"]["table_width"]
            if not children or any(len(row["table_row"]["cells"]) != width for row in children):
                return "a table with no row, or with a row of another width"
    return None


@dataclass
class NotionServer:
    """Pages by ID, with their blocks. `fail` decides per call (counted from 0) whether it fails, and how."""

    schema: dict[str, Any] = field(default_factory=dict)
    pages: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    archived: set[str] = field(default_factory=set)
    calls: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    fail: Callable[[int], Fault | None] | None = None
    _next: int = 0

    def _new_id(self, kind: str) -> str:
        self._next += 1
        return f"{kind}{self._next:04}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        number = len(self.calls)
        path = request.url.path.removeprefix("/v1/")
        self.calls.append(f"{request.method} {path}")
        if self.fail and (fault := self.fail(number)):
            return fault(request)
        return self.answer(request)

    def answer(self, request: httpx.Request) -> httpx.Response:
        call = f"{request.method} {request.url.path.removeprefix('/v1/')}"
        body = json.loads(request.content) if request.content else {}
        if problem := broken_limit(body, len(request.content)):
            self.refused.append(f"{call}: {problem}")
            return _answer(400, object="error", code="validation_error", message=problem)
        for route, handler in _ROUTES.items():
            if match := re.fullmatch(route, call):
                return handler(self, body, *match.groups())
        raise AssertionError(f"NotionServer has no answer for {call}: add a route")

    def lose_answers(self, request: httpx.Request) -> httpx.Response:
        """A fault for `fail`: the server does what it is asked, and the answer to a change never arrives."""
        answer = self.answer(request)
        if request.method == "PATCH":
            raise httpx.ReadTimeout("planted")
        return answer

    def wrong_row(self, properties: dict[str, Any]) -> httpx.Response | None:
        """Notion refuses a row with a property that the database does not have, or has with another type."""
        for name, value in properties.items():
            if self.schema.get(name, {}).get("type") not in value:
                return _answer(400, object="error", code="validation_error", message=f"{name} is not a property")
        return None

    def create_page(self, body: dict[str, Any]) -> httpx.Response:
        if "data_source_id" in body["parent"]:
            if refusal := self.wrong_row(body["properties"]):
                return refusal
            page_id = self._new_id("row")
            self.rows[page_id] = body["properties"]
        else:
            page_id = self._new_id("page")
            self.pages[page_id] = []
            self.titles[page_id] = "".join(_texts(body["properties"]))
        return _answer(200, id=page_id)

    def update_page(self, body: dict[str, Any], page_id: str) -> httpx.Response:
        if body.get("archived"):
            self.archived.add(page_id)
        elif refusal := self.wrong_row(body["properties"]):
            return refusal
        else:
            self.rows[page_id] = body["properties"]
        return _answer(200, id=page_id)

    def append(self, body: dict[str, Any], page_id: str) -> httpx.Response:
        if page_id not in self.pages:
            return _answer(404, object="error", code="object_not_found", message="no page")
        self.pages[page_id] += [{**b, "id": self._new_id("block")} for b in body["children"]]
        return _answer(200, results=[])

    def children(self, _body: dict[str, Any], page_id: str) -> httpx.Response:
        blocks = [{"id": b["id"]} for b in self.pages.get(page_id, [])]
        return _answer(200, results=blocks[:MAX_CHILDREN], has_more=False, next_cursor=None)

    def delete(self, _body: dict[str, Any], block_id: str) -> httpx.Response:
        for blocks in self.pages.values():
            blocks[:] = [b for b in blocks if b["id"] != block_id]
        return _answer(200, id=block_id)

    def query(self, body: dict[str, Any], _source: str) -> httpx.Response:
        wanted = body["filter"].get("and", [body["filter"]])
        found = [
            {"id": i}
            for i, row in self.rows.items()
            if all("".join(_texts(row.get(w["property"], {}))) == w["rich_text"]["equals"] for w in wanted)
        ]
        return _answer(200, results=found)

    def change_schema(self, body: dict[str, Any], _source: str) -> httpx.Response:
        self.schema |= {name: {**spec, "type": next(iter(spec))} for name, spec in body["properties"].items()}
        return _answer(200, id="source")

    def create_database(self, body: dict[str, Any]) -> httpx.Response:
        self.change_schema(body["initial_data_source"], "source")
        return _answer(200, id="db1", url="https://www.notion.so/db1")

    def table_rows(self, page_id: str) -> list[str]:
        """The text of each cell of each table row of a page, header rows included."""
        return [t for b, _ in _walk(self.pages[page_id]) if b["type"] == "table_row" for t in _texts(b)]


_ROUTES: dict[str, Callable[..., httpx.Response]] = {
    r"POST pages": NotionServer.create_page,
    r"PATCH pages/(\w+)": NotionServer.update_page,
    r"PATCH blocks/(\w+)/children": NotionServer.append,
    r"GET blocks/(\w+)/children": NotionServer.children,
    r"DELETE blocks/(\w+)": NotionServer.delete,
    r"GET databases/(\w+)": lambda *_a: _answer(200, data_sources=[{"id": "source"}]),
    r"POST databases": NotionServer.create_database,
    r"GET data_sources/(\w+)": lambda s, *_a: _answer(200, properties=s.schema),
    r"POST data_sources/(\w+)/query": NotionServer.query,
    r"PATCH data_sources/(\w+)": NotionServer.change_schema,
}


def connect(monkeypatch: pytest.MonkeyPatch, server: NotionServer) -> None:
    """Make every `notion_client.Client` of the tool talk to `server`."""

    def client(**options: Any) -> Any:
        return _REAL_CLIENT(**options, client=httpx.Client(transport=httpx.MockTransport(server)))

    monkeypatch.setattr(notion_client, "Client", client)
