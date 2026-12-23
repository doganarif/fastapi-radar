"""Background task monitoring for FastAPI Radar."""

import inspect
import logging
import uuid
from contextlib import contextmanager
from functools import wraps
from time import perf_counter
from typing import Any, Callable, Iterator, Optional

from .models import BackgroundTask, utcnow
from .recording import current_recording
from .utils import hide_sql_parameters, redact_text

logger = logging.getLogger("fastapi_radar")


def track_background_task(get_session: Callable):
    """Decorator to track background tasks.

    A task added while a request is served belongs to that request::

        @track_background_task(radar.get_session)
        def send_receipt(order_id: int): ...
    """

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            with _tracked(get_session, func.__name__, kwargs.pop("_radar_request_id", None)):
                return await func(*args, **kwargs)

        @wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            with _tracked(get_session, func.__name__, kwargs.pop("_radar_request_id", None)):
                return func(*args, **kwargs)

        return async_wrapper if inspect.iscoroutinefunction(func) else sync_wrapper

    return decorator


@contextmanager
def _tracked(get_session: Callable, name: str, request_id: Optional[str]) -> Iterator[None]:
    recording = current_recording.get()
    task = BackgroundTask(
        task_id=str(uuid.uuid4()),
        request_id=request_id or (recording.request_id if recording else None),
        name=name[:200],
    )
    _store(get_session, task)
    start = perf_counter()
    try:
        yield
    except BaseException as error:  # a cancelled task did not complete either
        message = redact_text(hide_sql_parameters(str(error)))
        task.error = message or type(error).__name__
        raise
    finally:
        task.end_time = utcnow()
        task.duration_ms = round((perf_counter() - start) * 1000, 2)
        _store(get_session, task)


def _store(get_session: Callable, task: BackgroundTask) -> None:
    """A storage failure must never fail the task."""
    try:
        with get_session() as session:
            session.add(task)
            session.commit()
    except Exception as error:
        logger.warning("Could not store a background task: %s", type(error).__name__)
