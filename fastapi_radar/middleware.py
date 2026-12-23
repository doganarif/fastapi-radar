"""Records HTTP requests and responses."""

import inspect
import linecache
import re
import traceback
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qsl, quote

import anyio
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .models import MAX_URL_LENGTH, CapturedCall, CapturedException, CapturedRequest
from .recording import Recording, app_path, current_recording, recording_errors_logged
from .storage import Storage
from .utils import (
    decode_headers,
    hide_sql_parameters,
    redact_markup,
    redact_text,
    redact_values,
)

LINES_AROUND = 4  # of code shown around the failing line

_HOST = re.compile(r"([\w.\-]+|\[[\da-fA-F:.]+\])(:\d{1,5})?")
_TEXT_TYPES = (
    *("text/", "json", "/xml", "+xml"),
    *("javascript", "x-www-form-urlencoded", "graphql"),
)
_UNANSWERED = "radar_unanswered"  # where the scope keeps the exchanges that have failed


class CapturedBody:
    """Keeps the beginning of a body while it streams past."""

    def __init__(self, limit: int):
        self.limit = limit
        self.size = 0
        self._chunks: List[bytes] = []
        self._kept = 0

    def add(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self._kept < self.limit:
            self._chunks.append(chunk[: self.limit - self._kept])
            self._kept += len(self._chunks[-1])

    def text(self, headers: Dict[str, str]) -> Optional[str]:
        if not self.size:
            return None

        content_type = headers.get("content-type", "text/plain")
        encoding = headers.get("content-encoding", "identity")
        if encoding != "identity" or not any(kind in content_type for kind in _TEXT_TYPES):
            described = content_type if encoding == "identity" else f"{encoding} {content_type}"
            return f"[{self.size} bytes of {described}]"

        body = b"".join(self._chunks).decode("utf-8", errors="ignore")
        is_markup = "html" in content_type or "xml" in content_type
        is_cut = self.size > self._kept
        body = redact_markup(body, is_cut) if is_markup else redact_text(body, is_cut)
        if is_cut:
            body += f"... [truncated {self.size - self._kept} bytes]"
        return body


class CapturedExchange:
    """One request and its response, as seen between the server and the app."""

    def __init__(self, scope: Scope, receive: Receive, send: Send, radar: "RadarMiddleware"):
        self.recording = Recording(scope.get("radar_request_id"))
        self.scope = scope
        self.root_path = scope.get("root_path", "")
        self.path = scope["path"]
        self.request_body = CapturedBody(radar.max_body_size)
        self.response_body = CapturedBody(radar.max_body_size)
        self.response_headers: Dict[str, str] = {}
        self.status_code: Optional[int] = None
        self.duration_ms: Optional[float] = None
        self.exception: Optional[CapturedException] = None
        self._receive = receive
        self._send = send
        self._radar = radar
        self._request_stored = False

    async def receive(self) -> Message:
        message = await self._receive()
        if message["type"] == "http.request":
            self.request_body.add(message.get("body", b""))
        return message

    async def send(self, message: Message) -> None:
        self.see(message)
        await self._send(message)
        if self.duration_ms is not None:
            await self.store()

    def see(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            self.status_code = message["status"]
            self.response_headers = decode_headers(message.get("headers", []))
        elif message["type"] == "http.response.body":
            self.response_body.add(message.get("body", b""))
            if not message.get("more_body", False):
                self.duration_ms = self.recording.elapsed_ms()

    async def store(self) -> None:
        """Store what has happened since the last time."""

        def save() -> None:
            with recording_errors_logged():
                rows = self.take_rows()
                if rows:
                    self._radar.storage.save(rows)

        with anyio.CancelScope(shield=True):
            await run_in_threadpool(save)

    async def store_answer(self) -> None:
        """Store the answer to a request that has been stored without one."""

        def update() -> None:
            with recording_errors_logged():
                self._radar.storage.update_request(self.recording.request_id, self._answer())

        with anyio.CancelScope(shield=True):
            await run_in_threadpool(update)

    def fail(self, error: Exception) -> None:
        self.exception = describe_exception(error, self._radar.with_sql_parameters)
        self.exception.request_id = self.recording.request_id
        self.exception.created_at = self.recording.started_at

    def take_rows(self) -> List[Any]:
        """The rows that have not been stored yet."""
        rows: List[Any] = []
        if not self._request_stored:
            rows.append(self._request_row())
            self._request_stored = True

        recording = self.recording
        for call in recording.calls:
            rows.append(
                CapturedCall(
                    request_id=recording.request_id,
                    created_at=recording.started_at,
                    kind=call.kind,
                    label=call.label,
                    signature=call.signature,
                    source=call.source,
                    error=call.error,
                    detail=call.detail,
                    start_ms=call.start_ms,
                    duration_ms=(
                        recording.elapsed_ms() - call.start_ms
                        if call.duration_ms is None
                        else call.duration_ms
                    ),
                )
            )
        rows.extend(recording.logs)
        recording.calls, recording.logs = [], []

        if self.exception:
            rows.append(self.exception)
            self.exception = None
        return rows

    def _request_row(self) -> CapturedRequest:
        connection = HTTPConnection(self.scope)
        headers = decode_headers(self.scope["headers"])
        query = self.scope.get("query_string", b"").decode("latin-1")
        url = f"{base_url(self.scope, headers)}{quote(self.path)}"
        return CapturedRequest(
            request_id=self.recording.request_id,
            trace_id=headers.get("x-trace-id", "")[:64] or None,
            method=self.scope["method"][:10],
            url=redact_text(f"{url}?{query}" if query else url)[:MAX_URL_LENGTH],
            path=redact_text(self.path)[:MAX_URL_LENGTH],
            route=route_template(self.scope, self.root_path),
            query_params=redact_values(dict(parse_qsl(query)), in_url=True) or None,
            headers=redact_values(headers),
            body=self.request_body.text(headers),
            duration_ms=(
                self.recording.elapsed_ms() if self.duration_ms is None else self.duration_ms
            ),
            client_ip=client_ip(connection, headers),
            created_at=self.recording.started_at,
            **self._answer(),
        )

    def _answer(self) -> Dict[str, Any]:
        body = self.response_body.text(self.response_headers)
        if body and not self._radar.with_sql_parameters:
            body = hide_sql_parameters(body)
        return {
            "status_code": self.status_code,
            "response_headers": redact_values(self.response_headers),
            "response_body": body,
        }


class RadarMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        storage: Storage,
        exclude_paths: List[str],
        max_body_size: int = 10000,
        with_sql_parameters: bool = True,
    ):
        self.app = app
        self.storage = storage
        self.exclude_paths = tuple(exclude_paths)
        self.max_body_size = max_body_size
        self.with_sql_parameters = with_sql_parameters

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self._is_excluded(scope):
            await self.app(scope, receive, send)
            return

        exchange = CapturedExchange(scope, receive, send, self)
        token = current_recording.set(exchange.recording)
        try:
            await self.app(scope, exchange.receive, exchange.send)
        except Exception as error:
            if exchange.status_code is None:
                exchange.status_code = 500  # unless an exception handler answers something else
                scope.setdefault(_UNANSWERED, []).append(exchange)
            with recording_errors_logged():
                exchange.fail(error)
            raise
        finally:
            current_recording.reset(token)
            # Background tasks ran after the response; this stores what they did.
            await exchange.store()
            exchange.recording.closed = True

    def _is_excluded(self, scope: Scope) -> bool:
        path, root_path = scope["path"], scope.get("root_path", "")
        if path.startswith(self.exclude_paths):
            return True
        # Some servers put the prefix of a proxy in front of the path.
        return path.startswith(f"{root_path}/") and path[len(root_path) :].startswith(
            self.exclude_paths
        )


def watch_exception_handler(handler: Callable) -> Callable:
    """Correct the requests that failed once the app's handler for all exceptions has answered.

    Starlette calls that handler outside of all middleware that an app can add.
    """
    is_async = inspect.iscoroutinefunction(handler) or inspect.iscoroutinefunction(
        getattr(handler, "__call__", None)
    )

    async def watched_handler(request: Request, error: Exception) -> ASGIApp:
        answer = (
            await handler(request, error)
            if is_async
            else await run_in_threadpool(handler, request, error)
        )

        async def respond(scope: Scope, receive: Receive, send: Send) -> None:
            exchanges: List[CapturedExchange] = scope.pop(_UNANSWERED, [])

            async def see_and_send(message: Message) -> None:
                for exchange in exchanges:
                    exchange.see(message)
                await send(message)

            await answer(scope, receive, see_and_send)
            for exchange in exchanges:
                await exchange.store_answer()

        return respond

    return watched_handler


def base_url(scope: Scope, headers: Dict[str, str]) -> str:
    """The scheme and host of a request. The client can send anything as the host."""
    host = headers.get("host", "")
    if not _HOST.fullmatch(host):
        name, port = scope.get("server") or ("localhost", None)
        host = f"[{name}]" if ":" in name else name
        host = f"{host}:{port}" if port else host
    return f"{scope.get('scheme', 'http')}://{host}"


def route_template(scope: Scope, root_path: str) -> Optional[str]:
    """The path of the matched route, e.g. ``/orders/{order_id}``."""
    # Recent FastAPI versions keep the prefix of an included router out of the route itself.
    route = scope.get("fastapi", {}).get("effective_route_context") or scope.get("route")
    path = getattr(route, "path", None)
    if path is None:
        return None
    mounted_at = scope.get("root_path", "")[len(root_path) :]
    return f"{mounted_at}{path}"[:MAX_URL_LENGTH]


def client_ip(connection: HTTPConnection, headers: Dict[str, str]) -> str:
    forwarded = headers.get("x-forwarded-for", "").split(",")[0].strip()
    direct = connection.client.host if connection.client else "unknown"
    return (forwarded or headers.get("x-real-ip") or direct)[:50]


def describe_exception(error: Exception, with_sql_parameters: bool) -> CapturedException:
    """Turn an exception into a row, with the code around the innermost line of the app."""

    def clean(text: str) -> str:
        if not with_sql_parameters:
            text = hide_sql_parameters(text)
        return redact_text(text)

    # The frames before the app's first line are only the server calling it.
    start = error.__traceback__
    while start and not app_path(start.tb_frame.f_code.co_filename):
        start = start.tb_next
    trace = traceback.format_exception(type(error), error, start or error.__traceback__)
    exception = CapturedException(
        exception_type=type(error).__name__[:100],
        exception_value=clean(str(error)),
        traceback=clean("".join(trace)),
    )

    app_frames = [
        (path, frame.f_code, line)
        for frame, line in traceback.walk_tb(start)
        if (path := app_path(frame.f_code.co_filename))
    ]
    if app_frames:
        path, code, line = app_frames[-1]
        exception.source = f"{path}:{line}"[:500]
        exception.function = code.co_name[:200]
        exception.code = [
            [number, clean(text).rstrip("\n")]
            for number in range(max(1, line - LINES_AROUND), line + LINES_AROUND + 1)
            if (text := linecache.getline(code.co_filename, number))
        ]
    return exception
