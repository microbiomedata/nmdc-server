"""In-memory cache for the unfiltered API responses requested by the portal's landing page.

Every visit to the landing page sends the same few API requests with no filters, and each one
costs seconds of database CPU. Their answers only change when new data is ingested, and new data
only becomes visible after the backend restarts (the database URL is bound at startup). So this
middleware keeps the finished responses in memory for the life of the process.

Only the (method, path) pairs in `CACHEABLE_ROUTES` are considered, and only when the request
has no filters (see `cache_key`). `POST /api/biosample/search` is deliberately left out: its
results include per-file download counts, which change between ingests.

Responses are stored as raw bytes, after the handler and its database session are done.
This middleware must handle each response before `SessionMiddleware` and `CORSMiddleware` do,
so that the cookies and per-origin CORS headers they add are never stored here. Starlette runs
the last-registered middleware first on requests and last on responses, so `create_app`
registers this middleware before those two.
"""

import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl

from starlette.types import ASGIApp, Message, Receive, Scope, Send

CACHEABLE_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/summary"),
        ("POST", "/api/data_object/workflow_summary"),
        ("POST", "/api/bulk_download/summary"),
        ("POST", "/api/biosample/facet"),
        ("POST", "/api/data_generation/facet"),
        ("POST", "/api/study/facet"),
        ("POST", "/api/environment/geospatial"),
        ("POST", "/api/study/search"),
    }
)

# (method, path, sorted query parameters, canonical JSON body or "" for GET)
CacheKey = Tuple[str, str, Tuple[Tuple[str, str], ...], str]


def cache_key(method: str, path: str, query_string: bytes, body: bytes) -> Optional[CacheKey]:
    """Return the cache key for a request, or None if the request must not be cached.

    A request is cacheable when its route is in `CACHEABLE_ROUTES`, its `offset` query parameter
    is absent or exactly "0", and (for POSTs) its body is a JSON object whose `conditions` is
    `[]` and whose `data_object_filter` is absent or `[]`.
    """
    if (method, path) not in CACHEABLE_ROUTES:
        return None

    query = parse_qsl(query_string.decode("latin-1"), keep_blank_values=True)
    offsets = [value for name, value in query if name == "offset"]
    if offsets and offsets != ["0"]:
        return None

    canonical_body = ""
    if method == "POST":
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            # Leave bad bodies for the handler, which answers them with a 4xx.
            return None
        if not isinstance(payload, dict):
            return None
        if payload.get("conditions") != [] or payload.get("data_object_filter", []) != []:
            return None
        canonical_body = json.dumps(payload, sort_keys=True, separators=(",", ":"))

    # Sort by name only: the sort is stable, so repeated values keep their order. FastAPI uses the
    # last value of a repeated parameter, so `limit=20&limit=10` and `limit=10&limit=20` differ.
    query_key = tuple(sorted(query, key=lambda item: item[0]))
    return (method, path, query_key, canonical_body)


@dataclass(frozen=True)
class CachedResponse:
    status: int
    headers: List[Tuple[bytes, bytes]]
    body: bytes


def _is_json(headers: Iterable[Tuple[bytes, bytes]]) -> bool:
    """Whether the content type is JSON, by the rule FastAPI uses to decide to parse a body."""
    for name, value in headers:
        if name.lower() == b"content-type":
            media_type = value.split(b";")[0].strip().lower()
            return media_type == b"application/json" or (
                media_type.startswith(b"application/") and media_type.endswith(b"+json")
            )
    return False


def _may_cache(scope: Scope) -> bool:
    """Whether a request could be cacheable, judging only by its scope (not its body)."""
    if scope["type"] != "http" or (scope["method"], scope["path"]) not in CACHEABLE_ROUTES:
        return False
    # Without a JSON content type, FastAPI answers a POST with 422 instead of parsing its body.
    return scope["method"] != "POST" or _is_json(scope["headers"])


def _sets_cookie(headers: List[Tuple[bytes, bytes]]) -> bool:
    return any(name.lower() == b"set-cookie" for name, _ in headers)


def _replay(messages: List[Message], receive: Receive) -> Receive:
    """Build a substitute for the server's `receive` function, to hand to the app.

    An ASGI app reads the request by calling `receive()`, and each message it returns is gone
    once read. This middleware reads the start of the request body itself (the cache key depends
    on it), so without a substitute the app would find those messages already used up. The
    function returned here gives the app `messages` (the ones this middleware already read), in
    order, and then passes every later call through to the server's real `receive`. So the app
    sees exactly the messages it would have seen without this middleware: the rest of a body this
    middleware stopped reading, or an `http.disconnect` if the client goes away.
    """
    pending = list(messages)

    async def replay() -> Message:
        if pending:
            return pending.pop(0)
        return await receive()

    return replay


async def _read_request(receive: Receive, max_bytes: int) -> Tuple[List[Message], bool]:
    """Read the request body from `receive`, but no more than `max_bytes` of it.

    The body arrives as one or more `http.request` messages; the last has `more_body` false.
    Returns the messages read, and whether they hold the whole body. Reading stops early, with
    `False`, once the body passes `max_bytes`, or if a different message arrives (in practice
    `http.disconnect`, because the client went away).
    """
    messages: List[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            return messages, False
        size += len(message.get("body", b""))
        if size > max_bytes:
            return messages, False
        if not message.get("more_body", False):
            return messages, True


async def _send_cached(cached: CachedResponse, send: Send) -> None:
    await send(
        {"type": "http.response.start", "status": cached.status, "headers": list(cached.headers)}
    )
    await send({"type": "http.response.body", "body": cached.body})


class LandingPageCacheMiddleware:
    """Pure ASGI middleware that caches unfiltered landing-page responses in memory.

    Entries are evicted least-recently-used once there are more than `max_entries`.

    Requests with a body over `max_request_bytes` go to the app without being read in full or
    cached. An unfiltered landing-page request is about 100 bytes, so this costs nothing useful,
    and it keeps both the request bodies this middleware holds and the cache keys small.
    Responses over `max_response_bytes` are not stored.
    """

    def __init__(
        self,
        app: ASGIApp,
        max_entries: int = 64,
        max_request_bytes: int = 16_384,
        max_response_bytes: int = 5_000_000,
    ) -> None:
        self.app = app
        self.max_entries = max_entries
        self.max_request_bytes = max_request_bytes
        self.max_response_bytes = max_response_bytes
        self._entries: OrderedDict[CacheKey, CachedResponse] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not _may_cache(scope):
            await self.app(scope, receive, send)
            return

        # The cache key depends on the request body, so read the body here, before the app runs,
        # but no more than `max_request_bytes` of it. Reading uses the messages up (see
        # `_replay`), so from here on the app is called with `replay` instead of `receive`: it
        # hands the app the messages read here, then passes later reads to the real `receive`.
        messages, complete = await _read_request(receive, self.max_request_bytes)
        replay = _replay(messages, receive)
        if not complete:
            # Either the body is bigger than any unfiltered landing-page request, or the client
            # disconnected partway through sending it. Neither can be cached. Run the app as
            # usual: it reads what arrived so far from `replay`, then the rest of the body (or the
            # disconnect, which Starlette turns into `ClientDisconnect`) from the real `receive`.
            await self.app(scope, replay, send)
            return

        body = b"".join(message.get("body", b"") for message in messages)
        key = cache_key(scope["method"], scope["path"], scope["query_string"], body)
        if key is None:
            # Not cacheable (for example, it has filters or a nonzero offset). Run the app as
            # usual, with `replay` so it can still read the body, and don't store the response.
            await self.app(scope, replay, send)
            return

        cached = self._entries.get(key)
        if cached is not None:
            # Cache hit: send the stored response and skip the app (and the database) entirely.
            # Marking the entry as most recently used keeps it from being evicted soon.
            self._entries.move_to_end(key)
            await _send_cached(cached, send)
            return

        # Cache miss: run the app as usual, sending its response to the client as it is produced,
        # and keep a copy to store if the response turns out to be cacheable.
        await self._call_and_store(key, scope, replay, send)

    async def _call_and_store(
        self, key: CacheKey, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Call the app, forwarding its response unchanged, and store the response if allowed."""
        status = 0
        headers: List[Tuple[bytes, bytes]] = []
        body_chunks: List[bytes] = []
        body_size = 0
        complete = False

        async def recording_send(message: Message) -> None:
            nonlocal status, headers, body_size, complete
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = list(message.get("headers", []))
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                body_size += len(chunk)
                # Stop collecting once the response is too big to store.
                if body_size <= self.max_response_bytes:
                    body_chunks.append(chunk)
                complete = not message.get("more_body", False)
            await send(message)

        # If the app raises, nothing below runs and nothing is stored.
        await self.app(scope, receive, recording_send)

        if (
            complete
            and status == 200
            and body_size <= self.max_response_bytes
            and _is_json(headers)
            and not _sets_cookie(headers)
        ):
            self._entries[key] = CachedResponse(status, headers, b"".join(body_chunks))
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
