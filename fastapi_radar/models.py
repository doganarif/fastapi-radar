"""Storage models for FastAPI Radar."""

from datetime import datetime, timezone

from sqlalchemy import JSON, Column, DateTime, Float, Integer, Sequence, String, Text
from sqlalchemy.orm import declarative_base

Base = declarative_base()

MAX_URL_LENGTH = 500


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
    trace_id = Column(String(64))  # the caller's x-trace-id, when it sent one
    method = Column(String(10), nullable=False)
    url = Column(String(MAX_URL_LENGTH), nullable=False)
    path = Column(String(MAX_URL_LENGTH), nullable=False)
    route = Column(String(MAX_URL_LENGTH))  # the path template, e.g. /orders/{order_id}
    query_params = Column(JSON)
    headers = Column(JSON)
    body = Column(Text)
    status_code = Column(Integer)
    response_body = Column(Text)
    response_headers = Column(JSON)
    duration_ms = Column(Float)
    client_ip = Column(String(50))
    created_at = timestamp()


class CapturedCall(Base):
    """One SQL query, outgoing HTTP call or model call made while serving a request."""

    __tablename__ = "radar_calls"

    id = primary_key(__tablename__)
    request_id = Column(String(36), index=True, nullable=False)
    kind = Column(String(10), nullable=False)  # sql, http or llm
    label = Column(Text, nullable=False)
    signature = Column(String(16), index=True, nullable=False)  # same for calls that differ in data
    start_ms = Column(Float(53), nullable=False)
    duration_ms = Column(Float(53), nullable=False)
    source = Column(String(500))  # the line of app code that made the call
    error = Column(Text)
    detail = Column(JSON)
    created_at = timestamp()


class CapturedException(Base):
    __tablename__ = "radar_exceptions"

    id = primary_key(__tablename__)
    request_id = Column(String(36), index=True)
    exception_type = Column(String(100), nullable=False)
    exception_value = Column(Text)
    traceback = Column(Text, nullable=False)
    source = Column(String(500))  # the innermost line of app code
    function = Column(String(200))
    code = Column(JSON)  # the lines around it, as [number, text]
    created_at = timestamp()


class CapturedLog(Base):
    __tablename__ = "radar_logs"

    id = primary_key(__tablename__)
    logger_name = Column(String(200), index=True)
    level = Column(String(20), index=True)
    message = Column(Text, nullable=False)
    pathname = Column(String(500))
    lineno = Column(Integer)
    func_name = Column(String(200))
    thread_name = Column(String(100))
    exc_info = Column(Text)
    request_id = Column(String(36), index=True, nullable=True)
    created_at = timestamp()


class BackgroundTask(Base):
    __tablename__ = "radar_background_tasks"

    id = primary_key(__tablename__)
    task_id = Column(String(36), unique=True, index=True, nullable=False)
    request_id = Column(String(36), index=True, nullable=True)
    name = Column(String(200), nullable=False)
    # Set when the task ends. DuckDB before 1.2 can only update columns without an index.
    end_time = Column(DateTime(timezone=True))
    duration_ms = Column(Float)
    error = Column(Text)
    created_at = timestamp()
