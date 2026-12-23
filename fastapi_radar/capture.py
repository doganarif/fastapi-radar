"""Records SQL queries through SQLAlchemy events."""

import re
from functools import lru_cache
from typing import Any, Dict, List, Optional, Union

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

from .recording import active_recording, recording_errors_logged
from .utils import REDACTED, is_sensitive, redact_text, truncate

MAX_SQL_LENGTH = 5000
MAX_PARAMETERS = 100
MAX_PARAMETER_LENGTH = 500


class QueryCapture:
    def __init__(self, capture_parameters: bool = True):
        self.capture_parameters = capture_parameters

    def register(self, engine: Union[Engine, AsyncEngine]) -> None:
        engine = engine.sync_engine if isinstance(engine, AsyncEngine) else engine
        event.listen(engine, "before_cursor_execute", self._before_execute)
        event.listen(engine, "after_cursor_execute", self._after_execute)
        event.listen(engine, "handle_error", self._on_error)

    def _before_execute(
        self, conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool
    ) -> None:
        recording = active_recording()
        if recording is None or context is None:
            return

        with recording_errors_logged():
            label = describe_statement(truncate(statement.strip(), MAX_SQL_LENGTH))
            call = recording.start_call("sql", label)
            context._radar_call = (recording, call)
            # "many" is also true for one INSERT whose parameters are the values of all rows.
            if many and isinstance(parameters, list):
                call.detail["parameter_sets"] = len(parameters)
                parameters = parameters[0]
            if self.capture_parameters and parameters:
                names = getattr(context.compiled, "positiontup", None)
                if not names and not isinstance(parameters, dict) and mentions_secret(statement):
                    call.detail["parameters"] = [REDACTED]
                else:
                    call.detail["parameters"] = describe_parameters(parameters, names)

    def _after_execute(
        self, conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool
    ) -> None:
        recording, call = getattr(context, "_radar_call", (None, None))
        if recording:
            with recording_errors_logged():
                recording.finish_call(call)
                # SQLite only counts the rows of RETURNING once they are read.
                unread = conn.dialect.name == "sqlite" and cursor.description
                if cursor.rowcount >= 0 and not unread:  # -1 when the driver does not know
                    call.detail["rows"] = cursor.rowcount

    def _on_error(self, error: Any) -> None:
        recording, call = getattr(error.execution_context, "_radar_call", (None, None))
        if recording:
            recording.finish_call(call, error=type(error.original_exception).__name__)


@lru_cache(maxsize=1024)
def describe_statement(statement: str) -> str:
    return redact_text(statement, is_cut=len(statement) > MAX_SQL_LENGTH)


def mentions_secret(statement: str) -> bool:
    return any(map(is_sensitive, re.findall(r"\w+", statement)))


def describe_parameters(
    parameters: Any, names: Optional[List[str]] = None
) -> Union[Dict[str, str], List[str]]:
    """Describe the values, without the ones whose names give them away as secrets."""
    has_secret = any(is_sensitive(str(name)) for name in names or parameters)
    if names and not isinstance(parameters, dict):
        if len(names) == len(parameters):
            parameters = dict(zip(names, parameters))
        elif has_secret:
            return [REDACTED]  # the values of several rows, and no telling which is which
    if isinstance(parameters, dict):

        def is_secret(name: str) -> bool:
            # An upsert gives the new password as param_1, without its name.
            return is_sensitive(name) or (has_secret and name.startswith("param_"))

        return {
            str(name): REDACTED if is_secret(str(name)) else describe_value(value)
            for name, value in list(parameters.items())[:MAX_PARAMETERS]
        }
    return [describe_value(value) for value in parameters[:MAX_PARAMETERS]]


def describe_value(value: Any) -> str:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(value)} bytes>"
    text = truncate(value, MAX_PARAMETER_LENGTH)
    return redact_text(text, is_cut=len(text) > MAX_PARAMETER_LENGTH)
