"""Records the HTTP calls an app makes, and reads model and token counts from LLM calls.

The clients are patched once per process. Outside of a recorded request the patched
methods only pass the call on.
"""

import importlib
import importlib.util
import json
from contextlib import suppress
from functools import wraps
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlsplit

from .recording import Call, Recording, active_recording
from .utils import redact_text

MAX_LLM_BODY = 4_000_000

_LLM_ENDPOINTS = (
    "/chat/completions",
    "/completions",
    "/responses",
    "/embeddings",
    "/messages",
    ":generateContent",
    ":streamGenerateContent",
)


def capture_outgoing_calls() -> None:
    """Patch the HTTP clients that are installed: httpx, httpx2, requests and aiohttp."""
    for name in ("httpx", "httpx2"):
        if importlib.util.find_spec(name):
            httpx = importlib.import_module(name)
            _patch(httpx.Client, "send", lambda send, httpx=httpx: _httpx_send(send, httpx))
            _patch(
                httpx.AsyncClient, "send", lambda send, httpx=httpx: _httpx_async_send(send, httpx)
            )
    if importlib.util.find_spec("requests"):
        _patch(importlib.import_module("requests").Session, "request", _requests_request)
    if importlib.util.find_spec("aiohttp"):
        _patch(importlib.import_module("aiohttp").ClientSession, "_request", _aiohttp_request)


def _patch(owner: type, method: str, wrapper: Callable) -> None:
    original = getattr(owner, method)
    if not hasattr(original, "_radar_original"):
        patched = wraps(original)(wrapper(original))
        setattr(patched, "_radar_original", original)
        setattr(owner, method, patched)


def _start(
    recording: Recording, method: str, url: str, read_body: Optional[Callable[[], bytes]] = None
) -> Call:
    host, path = _host_and_path(url)
    model = _requested_model(method, path, read_body)
    if model:
        return recording.start_call("llm", model, host=host, url=redact_text(url), model=model)
    label = redact_text(f"{method.upper()} {host}{path}")
    return recording.start_call("http", label, url=redact_text(url))


def _host_and_path(url: str) -> Tuple[str, str]:
    try:
        parts = urlsplit(url)
    except ValueError:  # the client will report the malformed URL itself
        return "", url
    return parts.netloc.rpartition("@")[2], parts.path


def _finish(recording: Recording, call: Call, status: int) -> None:
    call.detail["status"] = status
    recording.finish_call(call, error=f"HTTP {status}" if status >= 400 else None)


def _httpx_send(original: Callable, httpx: Any) -> Callable:
    def send(client: Any, request: Any, **options: Any) -> Any:
        recording = active_recording()
        if recording is None:
            return original(client, request, **options)

        call = _start(recording, request.method, str(request.url), lambda: request.content)
        try:
            response = original(client, request, **options)
        except Exception as error:
            recording.finish_call(call, error=type(error).__name__)
            raise
        _finish(recording, call, response.status_code)
        if options.get("stream") and not response.is_stream_consumed:
            stream = _StreamWatcher(recording, call, response, httpx)
            response.stream = _sync_stream(httpx.SyncByteStream, response.stream, stream)
        elif call.kind == "llm":
            _add_token_counts(call, response.content)
        return response

    return send


def _httpx_async_send(original: Callable, httpx: Any) -> Callable:
    async def send(client: Any, request: Any, **options: Any) -> Any:
        recording = active_recording()
        if recording is None:
            return await original(client, request, **options)

        call = _start(recording, request.method, str(request.url), lambda: request.content)
        try:
            response = await original(client, request, **options)
        except Exception as error:
            recording.finish_call(call, error=type(error).__name__)
            raise
        _finish(recording, call, response.status_code)
        if options.get("stream") and not response.is_stream_consumed:
            stream = _StreamWatcher(recording, call, response, httpx)
            response.stream = _async_stream(httpx.AsyncByteStream, response.stream, stream)
        elif call.kind == "llm":
            _add_token_counts(call, response.content)
        return response

    return send


def _requests_request(original: Callable) -> Callable:
    def request(session: Any, method: str, url: Any, *args: Any, **options: Any) -> Any:
        recording = active_recording()
        if recording is None:
            return original(session, method, url, *args, **options)

        call = _start(recording, method, str(url))
        try:
            response = original(session, method, url, *args, **options)
        except Exception as error:
            recording.finish_call(call, error=type(error).__name__)
            raise
        _finish(recording, call, response.status_code)
        return response

    return request


def _aiohttp_request(original: Callable) -> Callable:
    async def request(session: Any, method: str, url: Any, **options: Any) -> Any:
        recording = active_recording()
        if recording is None:
            return await original(session, method, url, **options)

        call = _start(recording, method, str(url))
        try:
            response = await original(session, method, url, **options)
        except Exception as error:
            recording.finish_call(call, error=type(error).__name__)
            raise
        _finish(recording, call, response.status)
        return response

    return request


class _StreamWatcher:
    """Extends a call until its response is read, and keeps what an LLM call streamed."""

    def __init__(self, recording: Recording, call: Call, response: Any, httpx: Any):
        self.recording = recording
        self.call = call
        self.headers = response.headers
        self.httpx = httpx
        self.chunks: List[bytes] = []
        self.size = 0

    def see(self, chunk: bytes) -> None:
        if self.call.kind == "llm" and self.size <= MAX_LLM_BODY:
            self.chunks.append(chunk)
            self.size += len(chunk)

    def finish(self) -> None:
        self.recording.finish_call(self.call, self.call.error)
        if self.chunks and self.size <= MAX_LLM_BODY:
            try:  # the chunks may be compressed; a response knows how to read them
                body = self.httpx.Response(200, headers=self.headers, content=b"".join(self.chunks))
            except self.httpx.DecodingError:
                return
            _add_token_counts(self.call, body.content)


def _sync_stream(base: type, source: Any, watcher: _StreamWatcher) -> Any:
    class Watched(base):  # type: ignore[valid-type,misc]
        def __iter__(self) -> Any:
            for chunk in source:
                watcher.see(chunk)
                yield chunk

        def close(self) -> None:
            source.close()
            watcher.finish()

    return Watched()


def _async_stream(base: type, source: Any, watcher: _StreamWatcher) -> Any:
    class Watched(base):  # type: ignore[valid-type,misc]
        async def __aiter__(self) -> Any:
            async for chunk in source:
                watcher.see(chunk)
                yield chunk

        async def aclose(self) -> None:
            await source.aclose()
            watcher.finish()

    return Watched()


def _requested_model(
    method: str, path: str, read_body: Optional[Callable[[], bytes]]
) -> Optional[str]:
    """The model a request asks for, None when it is not a call to a model."""
    if method.upper() != "POST" or not read_body or not path.endswith(_LLM_ENDPOINTS):
        return None
    if ":" in path.rpartition("/")[2]:  # Gemini: /v1beta/models/<model>:generateContent
        return path.rpartition("/")[2].partition(":")[0]
    try:
        model = json.loads(read_body())["model"]
    except Exception:  # a streamed body, not JSON, or no model: an ordinary HTTP call
        return None
    return model if isinstance(model, str) else None


def _add_token_counts(call: Call, body: bytes) -> None:
    # A provider may report usage in any shape; that must not break the app's own call.
    with suppress(Exception):
        for event in _json_events(body):
            tokens_in, tokens_out = _token_counts(event)
            if tokens_in:
                call.detail["tokens_in"] = tokens_in
            if tokens_out:
                call.detail["tokens_out"] = tokens_out


def _json_events(body: bytes) -> Iterator[Dict[str, Any]]:
    """The JSON object in a body, or each one in a stream of server-sent events."""
    lines = body.split(b"\n")
    streamed = [line[5:] for line in lines if line.startswith(b"data:")]
    for text in streamed or [body]:
        try:
            event = json.loads(text)
        except ValueError:  # "[DONE]", or an error page
            continue
        if isinstance(event, dict):
            yield event


def _token_counts(event: Dict[str, Any]) -> Tuple[int, int]:
    """Input and output tokens as OpenAI, Anthropic and Gemini report them."""
    gemini = event.get("usageMetadata")
    if gemini:
        written = _count(gemini, "candidatesTokenCount") + _count(gemini, "thoughtsTokenCount")
        return _count(gemini, "promptTokenCount"), written

    # Streams wrap the usage: OpenAI in "response", Anthropic in "message".
    holder = event.get("response") or event.get("message") or event
    usage = holder.get("usage") if isinstance(holder, dict) else None
    if not isinstance(usage, dict):
        return 0, 0
    read = _count(usage, "prompt_tokens", "input_tokens")
    # Anthropic counts cached input separately, OpenAI includes it.
    read += _count(usage, "cache_creation_input_tokens")
    read += _count(usage, "cache_read_input_tokens")
    return read, _count(usage, "completion_tokens", "output_tokens")


def _count(usage: Dict[str, Any], *names: str) -> int:
    """The first of these counts that is given."""
    given = (usage.get(name) for name in names)
    return next((count for count in given if count and isinstance(count, int)), 0)
