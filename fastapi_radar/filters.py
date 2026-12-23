"""The filter language of the request list, e.g. ``status:5xx slower:200ms /orders``."""

import re
from typing import Any, List

from sqlalchemy import ColumnElement, Select, exists, false, func, not_, or_, select

from .models import CapturedCall, CapturedException, CapturedRequest

REPEATED_CALL_THRESHOLD = 5

FILTER_HELP = (
    "Use part of a path, status:500, status:4xx, method:POST, route:/orders/{id}, slower:200ms, "
    "has:error, has:sql, has:http, has:llm, has:repeat, call:<signature> or trace:<id>. "
    "A minus sign in front excludes, as in -/health."
)


class InvalidFilter(ValueError):
    """The message tells the person who typed the filter what to change."""


def parse_filter(text: str) -> List[ColumnElement[bool]]:
    """Turn a filter into conditions on CapturedRequest."""
    conditions = []
    for word in text.split():
        excluded = word.startswith("-") and len(word) > 1
        term = word[1:] if excluded else word
        name, colon, value = term.partition(":")
        if not colon or "/" in name:
            condition = _path_contains(term)
        elif value:
            condition = _named_condition(name.lower(), value)
        else:
            continue  # "status:" while the value is still being typed
        # A request without a route is not on route /a, but NULL = '/a' is neither true nor false.
        conditions.append(not_(func.coalesce(condition, false())) if excluded else condition)
    return conditions


def _named_condition(name: str, value: str) -> ColumnElement[bool]:
    if name == "path":
        return _path_contains(value)
    if name == "route":
        return CapturedRequest.route == (None if value == "none" else value)
    if name == "method":
        return CapturedRequest.method == value.upper()
    if name == "trace":
        return CapturedRequest.trace_id == value
    if name == "call":
        return _has(CapturedCall, CapturedCall.signature == value)
    if name == "status":
        return _status(value.lower())
    if name == "slower":
        return CapturedRequest.duration_ms > _milliseconds(value.lower())
    if name == "has":
        return _contains(value.lower())
    raise InvalidFilter(f"There is no filter '{name}:'.")


def _path_contains(text: str) -> ColumnElement[bool]:
    return CapturedRequest.path.contains(text, autoescape=True)


def _status(value: str) -> ColumnElement[bool]:
    digits = value.rstrip("x")
    if not re.fullmatch(r"[1-5]\d{0,2}", digits) or len(value) > 3:
        raise InvalidFilter(f"'{value}' is not a status. Use a code such as 404, or 4xx.")
    size = 10 ** (3 - len(digits))
    lowest = int(digits) * size
    return CapturedRequest.status_code.between(lowest, lowest + size - 1)


def _milliseconds(value: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(m?s?)", value)
    if not match:
        raise InvalidFilter(f"'{value}' is not a duration. Use 200ms or 1.5s.")
    return float(match[1]) * (1000 if match[2] == "s" else 1)


def _contains(value: str) -> ColumnElement[bool]:
    if value == "error":
        return or_(CapturedRequest.status_code >= 500, _has(CapturedException))
    if value in ("sql", "http", "llm"):
        return _has(CapturedCall, CapturedCall.kind == value)
    if value == "repeat":
        return CapturedRequest.request_id.in_(repeated_calls(CapturedCall.request_id))
    raise InvalidFilter(f"There is no filter 'has:{value}'.")


def _has(model: Any, *conditions: ColumnElement[bool]) -> ColumnElement[bool]:
    return exists().where(model.request_id == CapturedRequest.request_id, *conditions)


def repeated_calls(*columns: Any) -> Select:
    """The calls that one request made again and again, one row per request and signature.

    Model calls are left out: an agent that asks a model several times works as intended.
    """
    return (
        select(*columns)
        .where(CapturedCall.kind.in_(("sql", "http")))
        .group_by(CapturedCall.request_id, CapturedCall.signature)
        .having(func.count() >= REPEATED_CALL_THRESHOLD)
    )
