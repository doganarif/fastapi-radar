"""Logging handler that stores log records for the dashboard."""

import logging
import traceback
from datetime import datetime, timezone
from typing import Callable

from .models import CapturedLog
from .recording import MAX_LOGS, active_recording, current_recording, in_radar
from .utils import redact_text


class RadarLoggingHandler(logging.Handler):
    """A logging handler that persists log records to the FastAPI Radar database.

    Usage::

        radar = Radar(app)
        radar.attach_logger()            # root logger, all levels
        radar.attach_logger(level=logging.WARNING)
    """

    def __init__(self, get_session: Callable, level: int = logging.NOTSET):
        super().__init__(level)
        self._get_session = get_session

    def emit(self, record: logging.LogRecord) -> None:
        # Radar's own work, and Radar reporting that its storage failed.
        if in_radar.get() or record.name == "fastapi_radar":
            return
        try:
            log = self._describe(record)
            recording = active_recording()
            if recording is None:
                with self._get_session() as session:
                    session.add(log)
                    session.commit()
            elif len(recording.logs) < MAX_LOGS:  # stored together with the request
                recording.logs.append(log)
        except Exception:
            self.handleError(record)

    def _describe(self, record: logging.LogRecord) -> CapturedLog:
        exc_info = record.exc_info and "".join(traceback.format_exception(*record.exc_info))
        message = self.format(record) if self.formatter else record.getMessage()
        recording = current_recording.get()
        return CapturedLog(
            logger_name=record.name[:200],
            level=record.levelname,
            message=redact_text(message),
            pathname=record.pathname[:500],
            lineno=record.lineno,
            func_name=record.funcName,
            thread_name=record.threadName,
            exc_info=redact_text(exc_info) if exc_info else None,
            request_id=recording.request_id if recording else None,
            created_at=datetime.fromtimestamp(record.created, tz=timezone.utc),
        )
