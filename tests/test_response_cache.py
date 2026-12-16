"""Tests for the landing-page response cache middleware.

Most of these tests use a small stand-in app that counts its calls, rather than the real app, so
they can tell whether each response came from the handler or from the cache.
"""

import json
from collections import Counter
from typing import Any, Callable, Dict, List, Optional

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from nmdc_server.response_cache import LandingPageCacheMiddleware, cache_key

UNFILTERED: Dict[str, Any] = {"conditions": []}
FILTERED = {"conditions": [{"table": "study", "field": "id", "op": "==", "value": "x"}]}


def make_client(
    geospatial: Optional[Callable[[], Response]] = None, **middleware_kwargs: Any
) -> tuple[TestClient, Counter]:
    """Build a stand-in app with some of the real landing-page paths, wrapped in the middleware.

    Each route counts its calls and echoes the raw request body, so a test can tell whether a
    response came from the handler or from the cache. `geospatial`, if given, replaces the
    response of `POST /api/environment/geospatial`.
    """
    calls: Counter = Counter()
    app = FastAPI()

    async def echo(name: str, request: Request) -> Dict[str, Any]:
        calls[name] += 1
        body = await request.body()
        return {"n": calls[name], "body": body.decode()}

    @app.get("/api/summary")
    async def summary(request: Request):
        return await echo("summary", request)

    @app.post("/api/study/search")
    async def study_search(request: Request):
        return await echo("study/search", request)

    @app.post("/api/biosample/facet")
    async def biosample_facet(request: Request):
        return await echo("biosample/facet", request)

    @app.post("/api/bulk_download/summary")
    async def bulk_download_summary(request: Request):
        return await echo("bulk_download/summary", request)

    @app.post("/api/biosample/search")
    async def biosample_search(request: Request):
        return await echo("biosample/search", request)

    @app.post("/api/environment/geospatial")
    async def environment_geospatial(request: Request):
        if geospatial is None:
            return await echo("geospatial", request)
        calls["geospatial"] += 1
        return geospatial()

    app.add_middleware(LandingPageCacheMiddleware, **middleware_kwargs)
    return TestClient(app, raise_server_exceptions=False), calls


# --- Requests that should be cached ---


def test_unfiltered_post_is_served_from_cache():
    client, calls = make_client()
    r1 = client.post("/api/study/search?offset=0&limit=10", json=UNFILTERED)
    r2 = client.post("/api/study/search?offset=0&limit=10", json=UNFILTERED)
    assert r1.status_code == r2.status_code == 200
    assert r1.json() == r2.json() == {"n": 1, "body": '{"conditions":[]}'}
    assert calls["study/search"] == 1


def test_get_summary_is_cached():
    client, calls = make_client()
    client.get("/api/summary")
    assert client.get("/api/summary").json()["n"] == 1
    assert calls["summary"] == 1


def test_empty_data_object_filter_is_cached():
    client, calls = make_client()
    body: Dict[str, Any] = {"conditions": [], "data_object_filter": []}
    client.post("/api/bulk_download/summary", json=body)
    client.post("/api/bulk_download/summary", json=body)
    assert calls["bulk_download/summary"] == 1


def test_key_ignores_json_key_order_and_whitespace():
    client, calls = make_client()
    headers = {"content-type": "application/json"}
    client.post(
        "/api/biosample/facet", content=b'{"conditions": [], "attribute": "a"}', headers=headers
    )
    client.post(
        "/api/biosample/facet", content=b'{"attribute":"a","conditions":[]}', headers=headers
    )
    assert calls["biosample/facet"] == 1


def test_different_bodies_are_cached_separately():
    client, calls = make_client()
    for attribute in ["a", "b", "a"]:
        client.post("/api/biosample/facet", json={"conditions": [], "attribute": attribute})
    assert calls["biosample/facet"] == 2


def test_cached_response_keeps_status_and_headers():
    client, calls = make_client(geospatial=lambda: JSONResponse({"x": 1}, headers={"X-Test": "1"}))
    client.post("/api/environment/geospatial", json=UNFILTERED)
    cached = client.post("/api/environment/geospatial", json=UNFILTERED)
    assert calls["geospatial"] == 1
    assert cached.status_code == 200
    assert cached.json() == {"x": 1}
    assert cached.headers["x-test"] == "1"
    assert cached.headers["content-type"] == "application/json"


def test_lru_evicts_least_recently_used():
    client, calls = make_client(max_entries=2)
    # "a" is used again before "c" arrives, so "b" is the least recently used entry and gets
    # evicted. (First-in-first-out eviction would evict "a" instead and end at 5 calls.)
    for attribute in ["a", "b", "a", "c", "a", "b"]:
        client.post("/api/biosample/facet", json={"conditions": [], "attribute": attribute})
    assert calls["biosample/facet"] == 4


# --- Requests that should reach the handler every time ---


def test_filtered_request_is_not_cached():
    client, calls = make_client()
    client.post("/api/study/search", json=FILTERED)
    client.post("/api/study/search", json=FILTERED)
    assert calls["study/search"] == 2


def test_data_object_filter_bypasses_cache():
    client, calls = make_client()
    body = {"conditions": [], "data_object_filter": [{"workflow": "w"}]}
    client.post("/api/bulk_download/summary", json=body)
    client.post("/api/bulk_download/summary", json=body)
    assert calls["bulk_download/summary"] == 2


def test_nonzero_offset_is_not_cached():
    client, calls = make_client()
    client.post("/api/study/search?offset=10", json=UNFILTERED)
    client.post("/api/study/search?offset=10", json=UNFILTERED)
    assert calls["study/search"] == 2


@pytest.mark.parametrize("query", ["offset=0&offset=5", "offset=00"])
def test_duplicate_or_padded_offset_is_not_cached(query):
    client, calls = make_client()
    client.post(f"/api/study/search?{query}", json=UNFILTERED)
    client.post(f"/api/study/search?{query}", json=UNFILTERED)
    assert calls["study/search"] == 2


def test_repeated_query_values_in_different_order_are_cached_separately():
    # FastAPI uses the last value of a repeated parameter, so these two requests ask for
    # different limits (10, then 20) and must not share a cache entry.
    client, calls = make_client()
    client.post("/api/study/search?offset=0&limit=20&limit=10", json=UNFILTERED)
    client.post("/api/study/search?offset=0&limit=10&limit=20", json=UNFILTERED)
    assert calls["study/search"] == 2


@pytest.mark.parametrize("content_type", [None, "text/plain", "application/x-www-form-urlencoded"])
def test_post_without_json_content_type_is_not_served_from_cache(content_type):
    # FastAPI answers these with 422 instead of parsing the body, so a warm cache must not
    # answer them with a stored 200.
    client, calls = make_client()
    client.post("/api/study/search", json=UNFILTERED)
    headers = {} if content_type is None else {"content-type": content_type}
    client.post("/api/study/search", content=b'{"conditions": []}', headers=headers)
    assert calls["study/search"] == 2


def test_json_content_type_with_parameters_is_cached():
    client, calls = make_client()
    client.post("/api/study/search", json=UNFILTERED)
    headers = {"content-type": "application/json; charset=utf-8"}
    client.post("/api/study/search", content=b'{"conditions": []}', headers=headers)
    assert calls["study/search"] == 1


def test_oversized_request_is_not_cached_and_reaches_handler_intact():
    # Unfiltered landing-page requests are tiny. A larger one (here, padded with a field the API
    # ignores) must not be cached, or junk requests could fill the cache with huge keys.
    client, calls = make_client(max_request_bytes=64)
    body = json.dumps({"conditions": [], "padding": "x" * 100})
    headers = {"content-type": "application/json"}
    r1 = client.post("/api/study/search", content=body, headers=headers)
    r2 = client.post("/api/study/search", content=body, headers=headers)
    assert calls["study/search"] == 2
    assert r1.json()["body"] == r2.json()["body"] == body


def test_route_not_on_allowlist_is_not_cached():
    client, calls = make_client()
    client.post("/api/biosample/search", json=UNFILTERED)
    client.post("/api/biosample/search", json=UNFILTERED)
    assert calls["biosample/search"] == 2


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b'"x"',
        b'{"conditions": null}',
        b'{"attribute": "a"}',
        b"[" * 100_000,  # too deeply nested for json.loads (RecursionError, not ValueError)
    ],
    ids=["empty", "not-json", "list", "string", "null-conditions", "no-conditions", "deep"],
)
def test_missing_invalid_or_non_object_body_is_not_cached(body):
    client, calls = make_client()
    headers = {"content-type": "application/json"}
    r1 = client.post("/api/study/search", content=body, headers=headers)
    r2 = client.post("/api/study/search", content=body, headers=headers)
    assert calls["study/search"] == 2
    assert r1.json()["body"] == r2.json()["body"] == body.decode()


def test_non_200_response_is_not_cached():
    client, calls = make_client(geospatial=lambda: JSONResponse({"e": 1}, status_code=500))
    client.post("/api/environment/geospatial", json=UNFILTERED)
    client.post("/api/environment/geospatial", json=UNFILTERED)
    assert calls["geospatial"] == 2


def test_response_with_set_cookie_is_not_cached():
    def with_cookie() -> Response:
        response = JSONResponse({"x": 1})
        response.set_cookie("session", "value")
        return response

    client, calls = make_client(geospatial=with_cookie)
    client.post("/api/environment/geospatial", json=UNFILTERED)
    client.post("/api/environment/geospatial", json=UNFILTERED)
    assert calls["geospatial"] == 2


def test_non_json_response_is_not_cached():
    client, calls = make_client(geospatial=lambda: Response("ok", media_type="text/plain"))
    client.post("/api/environment/geospatial", json=UNFILTERED)
    client.post("/api/environment/geospatial", json=UNFILTERED)
    assert calls["geospatial"] == 2


def test_oversized_response_is_not_cached():
    client, calls = make_client(max_response_bytes=10)
    client.post("/api/study/search", json=UNFILTERED)
    client.post("/api/study/search", json=UNFILTERED)
    assert calls["study/search"] == 2


def test_handler_exception_is_not_cached():
    def explode() -> Response:
        raise RuntimeError("boom")

    client, calls = make_client(geospatial=explode)
    r1 = client.post("/api/environment/geospatial", json=UNFILTERED)
    r2 = client.post("/api/environment/geospatial", json=UNFILTERED)
    assert r1.status_code == r2.status_code == 500
    assert calls["geospatial"] == 2


# --- cache_key ---


def test_cache_key_values():
    assert cache_key("GET", "/api/summary", b"", b"") == ("GET", "/api/summary", (), "")
    assert cache_key("POST", "/api/biosample/search", b"", b'{"conditions": []}') is None
    assert cache_key("POST", "/api/study/search", b"limit=10&offset=0", b'{"conditions":[]}') == (
        "POST",
        "/api/study/search",
        (("limit", "10"), ("offset", "0")),
        '{"conditions":[]}',
    )
    # Query order and body whitespace don't change the key.
    assert cache_key(
        "POST", "/api/study/search", b"offset=0&limit=10", b'{ "conditions" : [] }'
    ) == cache_key("POST", "/api/study/search", b"limit=10&offset=0", b'{"conditions":[]}')


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/summary"),
        ("POST", "/api/data_object/workflow_summary"),
        ("POST", "/api/bulk_download/summary"),
        ("POST", "/api/biosample/facet"),
        ("POST", "/api/data_generation/facet"),
        ("POST", "/api/study/facet"),
        ("POST", "/api/environment/geospatial"),
        ("POST", "/api/study/search"),
    ],
)
def test_cache_key_accepts_each_landing_page_route(method, path):
    body = b"" if method == "GET" else b'{"conditions": []}'
    assert cache_key(method, path, b"", body) is not None


@pytest.mark.parametrize(
    "method,path",
    [("POST", "/api/biosample/search"), ("GET", "/api/study/search"), ("POST", "/api/summary")],
)
def test_cache_key_rejects_other_routes(method, path):
    assert cache_key(method, path, b"", b'{"conditions": []}') is None


# --- Direct ASGI tests, for cases TestClient can't produce ---


@pytest.fixture
def anyio_backend():
    return "asyncio"


JSON_START = {
    "type": "http.response.start",
    "status": 200,
    "headers": [(b"content-type", b"application/json")],
}


def http_scope() -> Dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/study/search",
        "raw_path": b"/api/study/search",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": ("testclient", 1234),
        "server": ("testserver", 80),
    }


def make_receive(*chunks: bytes) -> Callable:
    """Deliver the request body as several http.request messages, then report a disconnect."""
    messages: List[Dict[str, Any]] = [
        {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
        for i, chunk in enumerate(chunks)
    ]

    async def receive() -> Dict[str, Any]:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    return receive


def make_send(sent: List[Dict[str, Any]]) -> Callable:
    async def send(message: Dict[str, Any]) -> None:
        sent.append(message)

    return send


async def read_body(receive: Callable) -> bytes:
    body = b""
    while True:
        message = await receive()
        body += message.get("body", b"")
        if not message.get("more_body"):
            return body


@pytest.mark.anyio
async def test_chunked_request_body_is_buffered_and_replayed():
    seen: List[bytes] = []

    async def inner(scope, receive, send):
        seen.append(await read_body(receive))
        await send(JSON_START)
        await send({"type": "http.response.body", "body": b"{}"})

    middleware = LandingPageCacheMiddleware(inner)
    for _ in range(2):
        sent: List[Dict[str, Any]] = []
        await middleware(http_scope(), make_receive(b'{"conditi', b'ons": []}'), make_send(sent))
        assert sent[-1]["body"] == b"{}"
    assert seen == [b'{"conditions": []}']


@pytest.mark.anyio
async def test_oversized_request_body_is_streamed_to_the_app_not_buffered():
    chunks = [b'{"conditions": [], "padding": "', b"x" * 100, b'"}']
    receive = make_receive(*chunks)
    reads = 0

    async def counting_receive() -> Dict[str, Any]:
        nonlocal reads
        reads += 1
        return await receive()

    reads_before_app: List[int] = []
    seen: List[bytes] = []

    async def inner(scope, receive, send):
        reads_before_app.append(reads)
        seen.append(await read_body(receive))
        await send(JSON_START)
        await send({"type": "http.response.body", "body": b"{}"})

    # The first chunk (31 bytes) is already over the limit, so the middleware should stop reading
    # there and leave the rest of the body for the app to read from the client.
    middleware = LandingPageCacheMiddleware(inner, max_request_bytes=20)
    await middleware(http_scope(), counting_receive, make_send([]))
    assert reads_before_app == [1]
    assert seen == [b"".join(chunks)]


@pytest.mark.anyio
async def test_client_disconnect_while_sending_body_reaches_the_app():
    messages: List[Dict[str, Any]] = [
        {"type": "http.request", "body": b'{"conditi', "more_body": True},
        {"type": "http.disconnect"},
    ]
    remaining = list(messages)

    async def receive() -> Dict[str, Any]:
        return remaining.pop(0)

    seen: List[Dict[str, Any]] = []

    async def inner(scope, receive, send):
        while True:
            seen.append(await receive())
            if seen[-1]["type"] == "http.disconnect":
                return

    # The app sees exactly what it would have seen without the middleware: the part of the body
    # that arrived, then the disconnect.
    await LandingPageCacheMiddleware(inner)(http_scope(), receive, make_send([]))
    assert seen == messages


@pytest.mark.anyio
async def test_partial_response_is_not_stored():
    calls = 0

    async def inner(scope, receive, send):
        nonlocal calls
        calls += 1
        await read_body(receive)
        await send(JSON_START)
        await send({"type": "http.response.body", "body": b'{"a"', "more_body": True})
        raise RuntimeError("connection lost")

    middleware = LandingPageCacheMiddleware(inner)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            await middleware(http_scope(), make_receive(b'{"conditions": []}'), make_send([]))
    assert calls == 2


@pytest.mark.anyio
async def test_unfinished_response_is_not_stored():
    # Unlike the test above, the app returns normally, so only the missing final body message
    # (more_body=False) shows that the response is incomplete.
    calls = 0

    async def inner(scope, receive, send):
        nonlocal calls
        calls += 1
        await read_body(receive)
        await send(JSON_START)
        await send({"type": "http.response.body", "body": b'{"a"', "more_body": True})

    middleware = LandingPageCacheMiddleware(inner)
    for _ in range(2):
        await middleware(http_scope(), make_receive(b'{"conditions": []}'), make_send([]))
    assert calls == 2


@pytest.mark.anyio
async def test_lifespan_scope_passes_through():
    received: List[Dict[str, Any]] = []

    async def inner(scope, receive, send):
        received.append(scope)

    scope = {"type": "lifespan", "asgi": {"version": "3.0"}}
    await LandingPageCacheMiddleware(inner)(scope, make_receive(), make_send([]))
    assert received == [scope]
