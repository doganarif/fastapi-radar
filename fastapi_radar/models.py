"""Storage models for FastAPI Radar."""

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column, DateTime, Float, Integer, Sequence, String, Text
from sqlalchemy.orm import declarative_base
from sqlalchemy.types import TypeDecorator

Base = declarative_base()

MAX_URL_LENGTH = 500


class CleanString(TypeDecorator):
    """Text without what databases refuse: NUL characters and halves of surrogate pairs.

    One refused character would keep the whole request from being recorded.
    """

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Optional[str], dialect: Any) -> Optional[str]:
        if value is None:
            return None
        return value.replace("\0", "\ufffd").encode("utf-8", errors="replace").decode()


class CleanText(CleanString):
    impl = Text
    cache_ok = True


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def primary_key(table: str) -> Column:
    return Column(Integer, Sequence(f"{table}_id_seq"), primary_key=True, index=True)


def timestamp() -> Column:
    return Column(DateTime(timezone=True), default=utcnow, index=True)


class CapturedRequest(Base):
    __tablename__ = "radar_requests"

    id = primary_key(__tablename__)
    request_id = Column(String(36), unique=True, index=True, nullable=False)
    trace_id = Column(CleanString(64))  # the caller's x-trace-id, when it sent one
    method = Column(CleanString(10), nullable=False)
    url = Column(CleanString(MAX_URL_LENGTH), nullable=False)
    path = Column(CleanString(MAX_URL_LENGTH), nullable=False)
    route = Column(CleanString(MAX_URL_LENGTH))  # the path template, e.g. /orders/{order_id}
    query_params = Column(JSON)
    headers = Column(JSON)
    body = Column(CleanText)
    status_code = Column(Integer)
    response_body = Column(CleanText)
    response_headers = Column(JSON)
    duration_ms = Column(Float)
    client_ip = Column(CleanString(50))
    created_at = timestamp()


class CapturedCall(Base):
    """One SQL query, outgoing HTTP call or model call made while serving a request."""

    __tablename__ = "radar_calls"

    id = primary_key(__tablename__)
    request_id = Column(String(36), index=True, nullable=False)
    kind = Column(String(10), nullable=False)  # sql, http or llm
    label = Column(CleanText, nullable=False)
    signature = Column(String(16), index=True, nullable=False)  # same for calls that differ in data
    start_ms = Column(Float(53), nullable=False)
    duration_ms = Column(Float(53), nullable=False)
    source = Column(CleanString(500))  # the line of app code that made the call
    error = Column(CleanText)
    detail = Column(JSON)
    created_at = timestamp()


class CapturedException(Base):
    __tablename__ = "radar_exceptions"

    id = primary_key(__tablename__)
    request_id = Column(String(36), index=True)
    exception_type = Column(CleanString(100), nullable=False)
    exception_value = Column(CleanText)
    traceback = Column(CleanText, nullable=False)
    source = Column(CleanString(500))  # the innermost line of app code
    function = Column(CleanString(200))
    code = Column(JSON)  # the lines around it, as [number, text]
    created_at = timestamp()


class CapturedLog(Base):
    __tablename__ = "radar_logs"

    id = primary_key(__tablename__)
    logger_name = Column(CleanString(200), index=True)
    level = Column(CleanString(20), index=True)
    message = Column(CleanText, nullable=False)
    pathname = Column(CleanString(500))
    lineno = Column(Integer)
    func_name = Column(CleanString(200))
    thread_name = Column(CleanString(100))
    exc_info = Column(CleanText)
    request_id = Column(String(36), index=True, nullable=True)
    created_at = timestamp()


class BackgroundTask(Base):
    __tablename__ = "radar_background_tasks"

    id = primary_key(__tablename__)
    task_id = Column(String(36), unique=True, index=True, nullable=False)
    request_id = Column(String(36), index=True, nullable=True)
    name = Column(CleanString(200), nullable=False)
    # Set when the task ends. DuckDB before 1.2 can only update columns without an index.
    end_time = Column(DateTime(timezone=True))
    duration_ms = Column(Float)
    error = Column(CleanText)
    created_at = timestamp()
