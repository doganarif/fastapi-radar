"""Records SQL queries through SQLAlchemy events."""

from typing import Any, Dict, List, Optional, Union

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

from .recording import active_recording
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

        call = recording.start_call("sql", truncate(statement.strip(), MAX_SQL_LENGTH))
        if self.capture_parameters and parameters:
            call.detail["parameters"] = describe_parameters(
                parameters[0] if many else parameters,
                names=getattr(context.compiled, "positiontup", None),
            )
        if many:
            call.detail["parameter_sets"] = len(parameters)
        context._radar_call = (recording, call)

    def _after_execute(
        self, conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool
    ) -> None:
        recording, call = getattr(context, "_radar_call", (None, None))
        if recording:
            recording.finish_call(call)
            if cursor.rowcount >= 0:  # -1 when the driver does not know
                call.detail["rows"] = cursor.rowcount

    def _on_error(self, error: Any) -> None:
        recording, call = getattr(error.execution_context, "_radar_call", (None, None))
        if recording:
            recording.finish_call(call, error=type(error.original_exception).__name__)


def describe_parameters(
    parameters: Any, names: Optional[List[str]] = None
) -> Union[Dict[str, str], List[str]]:
    """Describe the values, without the ones whose names give them away as secrets."""
    if names and len(names) == len(parameters) and not isinstance(parameters, dict):
        parameters = dict(zip(names, parameters))
    if isinstance(parameters, dict):
        return {
            str(name): REDACTED if is_sensitive(str(name)) else describe_value(value)
            for name, value in list(parameters.items())[:MAX_PARAMETERS]
        }
    return [describe_value(value) for value in parameters[:MAX_PARAMETERS]]


def describe_value(value: Any) -> str:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(value)} bytes>"
    return redact_text(truncate(value, MAX_PARAMETER_LENGTH))
