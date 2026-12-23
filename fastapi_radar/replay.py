"""Sends a captured request to the app again.

The request is handed to the app in-process. The captured URL contains the client's Host
header, so it must never be fetched over the network.

Anyone can send the app a request and wait for an admin to replay it. So nothing that tells
the app who the admin is may reach the replay: no credentials, address, state or context.
"""

import asyncio
import re
import uuid
from contextvars import Context
from typing import Any, Dict, Optional
from urllib.parse import quote, urlsplit

from starlette.requests import Request
from starlette.types import Message, Scope

from .models import MAX_URL_LENGTH, CapturedRequest
from .utils import REDACTED

REPLAY_TIMEOUT_SECONDS = 30
LIFESPAN_STATE = (
    "radar_lifespan_state"  # where the scope keeps what the lifespan of the app yielded
)

_INCOMPLETE_BODY = re.compile(r"\.\.\. \[truncated \d+ bytes\]\Z|\A\[\d+ bytes of .*\]\Z")
_NOT_REPLAYED = {"host", "content-length", "connection", "keep-alive", "transfer-encoding"}


class NotReplayable(Exception):
    """The message tells the person who asked for the replay why there is none."""


class ReplayTimeout(Exception):
    pass


async def replay(captured: CapturedRequest, caller: Request, context: Context) -> Dict[str, Any]:
    """Run the captured request through the app that serves ``caller``."""
    text = captured.body or ""
    if len(captured.url) >= MAX_URL_LENGTH or _INCOMPLETE_BODY.search(text):
        raise NotReplayable("The request was not stored in full, so it cannot be sent again.")
    if any(REDACTED in part for part in (text, captured.url, captured.path)):
        raise NotReplayable("Secrets were removed from this request, so it cannot be sent again.")

    body = text.encode()
    status_code: Optional[int] = None
    body_sent = False
    response_complete = asyncio.Event()

    async def receive() -> Message:
        nonlocal body_sent
        if body_sent:  # whoever asks again is waiting for the client to leave
            await response_complete.wait()
            return {"type": "http.disconnect"}
        body_sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: Message) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body" and not message.get("more_body", False):
            response_complete.set()

    scope = _scope(captured, caller, len(body))

    async def run() -> None:
        nonlocal status_code
        try:
            await caller.app(scope, receive, send)
        except Exception:  # the middleware has recorded it, like for any other request
            status_code = status_code or 500

    try:
        task = context.copy().run(asyncio.ensure_future, run())
        await asyncio.wait_for(task, REPLAY_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        raise ReplayTimeout(f"The replay took longer than {REPLAY_TIMEOUT_SECONDS} seconds.")
    return {"request_id": scope["radar_request_id"], "status_code": status_code}


def _scope(captured: CapturedRequest, caller: Request, content_length: int) -> Scope:
    url = urlsplit(str(captured.url))
    headers = [("host", url.netloc), ("content-length", str(content_length))]
    for name, value in (captured.headers or {}).items():
        if name not in _NOT_REPLAYED and REDACTED not in value:
            headers.append((name, value))

    return {
        "type": "http",
        "asgi": caller.scope.get("asgi", {"version": "3.0"}),
        "http_version": "1.1",
        "method": captured.method,
        "scheme": url.scheme,
        "path": captured.path,
        "raw_path": quote(str(captured.path)).encode(),
        "query_string": url.query.encode(),
        "root_path": caller.scope.get("root_path", ""),
        "headers": [(name.encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        "client": ("replay", 0),
        "server": caller.scope.get("server"),
        "state": dict(caller.scope.get(LIFESPAN_STATE, {})),
        "radar_request_id": str(uuid.uuid4()),
    }
