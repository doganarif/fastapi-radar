"""What happens while one request is served, kept in memory until it is stored."""

import logging
import os
import re
import sys
import sysconfig
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from time import perf_counter
from types import FrameType
from typing import Any, Dict, Iterator, List, Optional

from greenlet import getcurrent

from .models import CapturedLog, utcnow
from .utils import signature

logger = logging.getLogger("fastapi_radar")

MAX_CALLS = 1000
MAX_LOGS = 1000

_LIBRARY_DIRS = tuple(
    {
        os.path.realpath(sysconfig.get_path(name)) + os.sep
        for name in ("stdlib", "platstdlib", "purelib", "platlib")
    }
    | {os.path.dirname(os.path.realpath(__file__)) + os.sep}
)
# What called these is middleware or the server, not the code that serves the request.
_OUTSIDE = re.compile(
    r"(?:fastapi|starlette)\.routing|fastapi_radar\.middleware|asyncio\.(?:events|runners)"
    r"|(?:uvicorn|hypercorn|granian)(?:\..+)?"
)


@dataclass
class Call:
    """A SQL query, outgoing HTTP call or model call. ``duration_ms`` is None while it runs."""

    kind: str
    label: str
    signature: str
    start_ms: float
    source: Optional[str]
    duration_ms: Optional[float] = None
    error: Optional[str] = None
    detail: Dict[str, Any] = field(default_factory=dict)


class Recording:
    """The calls and logs of one request, in the order they happened."""

    def __init__(self, request_id: Optional[str] = None):
        self.request_id = request_id or str(uuid.uuid4())
        self.started_at = utcnow()
        self.calls: List[Call] = []
        self.logs: List[CapturedLog] = []
        self.closed = False  # tasks started by the request may outlive it
        self._start = perf_counter()

    def elapsed_ms(self) -> float:
        return round((perf_counter() - self._start) * 1000, 2)

    def start_call(self, kind: str, label: str, **detail: Any) -> Call:
        call = Call(
            kind=kind,
            label=label,
            signature=signature(kind, label),
            start_ms=self.elapsed_ms(),
            source=calling_line(),
            detail=detail,
        )
        if len(self.calls) < MAX_CALLS:
            self.calls.append(call)
        return call

    def finish_call(self, call: Call, error: Optional[str] = None) -> None:
        call.duration_ms = round(self.elapsed_ms() - call.start_ms, 2)
        call.error = error


current_recording: ContextVar[Optional[Recording]] = ContextVar("radar_recording", default=None)
# True while Radar uses its own database, whose queries and logs are not the app's.
in_radar: ContextVar[bool] = ContextVar("in_radar", default=False)


def active_recording() -> Optional[Recording]:
    """The recording of the request being served, None outside of requests."""
    recording = current_recording.get()
    return None if recording is None or recording.closed or in_radar.get() else recording


@contextmanager
def recording_errors_logged() -> Iterator[None]:
    """Whatever goes wrong in Radar, the app must answer as if it was not there."""
    try:
        yield
    except Exception as error:
        logger.warning("Could not record a request: %s", type(error).__name__)


@lru_cache(maxsize=4096)
def app_path(filename: str) -> Optional[str]:
    """The path of a file of the app relative to the working directory, None for library code."""
    path = os.path.realpath(filename)
    if filename.startswith("<") or path.startswith(_LIBRARY_DIRS):
        return None
    if "site-packages" in path or "dist-packages" in path:
        return None

    working_dir = os.getcwd() + os.sep
    return path[len(working_dir) :] if path.startswith(working_dir) else path


def calling_line() -> Optional[str]:
    """The innermost line of app code on the stack, e.g. ``app/orders.py:22``."""
    frame: Optional[FrameType] = sys._getframe(1)
    greenlet = getcurrent()
    while frame:
        path = app_path(frame.f_code.co_filename)
        if path:
            return f"{path}:{frame.f_lineno}"
        if _OUTSIDE.fullmatch(frame.f_globals.get("__name__") or ""):
            return None
        frame = frame.f_back
        if frame is None and greenlet.parent:
            # SQLAlchemy runs async queries in a greenlet; the app's code is in its parent.
            greenlet = greenlet.parent
            frame = greenlet.gr_frame
    return None
