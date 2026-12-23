"""What the dashboard, the MCP tools and the agent report show, read from storage."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import ceil
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence

from sqlalchemy import distinct, func, select
from sqlalchemy.orm import Session

from .filters import REPEATED_CALL_THRESHOLD, parse_filter, repeated_calls
from .models import (
    BackgroundTask,
    CapturedCall,
    CapturedException,
    CapturedLog,
    CapturedRequest,
)
from .recording import app_path
from .utils import signature

STRIP_RESOLUTION = 300  # calls closer than 1/300 of the request are drawn as one
EXAMPLES = 10
MAX_GROUPS = 200
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

SUMMARY_COLUMNS = (
    CapturedRequest.id,
    CapturedRequest.request_id,
    CapturedRequest.method,
    CapturedRequest.path,
    CapturedRequest.route,
    CapturedRequest.status_code,
    CapturedRequest.duration_ms,
    CapturedRequest.created_at,
)


def list_requests(
    session: Session,
    filter_text: str = "",
    limit: int = 100,
    before_id: Optional[int] = None,
    after_id: Optional[int] = None,
) -> Dict[str, Any]:
    """The newest requests first, each with a strip that shows where its time went."""
    query = select(*SUMMARY_COLUMNS).where(*parse_filter(filter_text))
    if before_id is not None:
        query = query.where(CapturedRequest.id < before_id)
    if after_id is not None:
        query = query.where(CapturedRequest.id > after_id)
    rows = session.execute(query.order_by(CapturedRequest.id.desc()).limit(limit + 1)).all()
    shown = rows[:limit]

    ids = [row.request_id for row in shown]
    calls = defaultdict(list)
    for call in session.execute(
        select(
            CapturedCall.request_id,
            CapturedCall.kind,
            CapturedCall.signature,
            CapturedCall.start_ms,
            CapturedCall.duration_ms,
        )
        .where(CapturedCall.request_id.in_(ids))
        .order_by(CapturedCall.start_ms)
    ):
        calls[call.request_id].append(call)
    exceptions: Dict[str, str] = {
        row.request_id: row.exception_type
        for row in session.execute(
            select(CapturedException.request_id, CapturedException.exception_type).where(
                CapturedException.request_id.in_(ids)
            )
        )
    }

    items = [
        {
            **_summary(row),
            "exception": exceptions.get(row.request_id),
            "calls": len(calls[row.request_id]),
            "repeats": max(_repeats(calls[row.request_id]).values(), default=0),
            "strip": _strip(calls[row.request_id], row.duration_ms),
        }
        for row in shown
    ]
    return {
        "items": items,
        "has_more": len(rows) > limit,
        "newest_id": _newest_id(session, CapturedRequest),
    }


def get_request(session: Session, request_id: str) -> Optional[Dict[str, Any]]:
    """Everything captured about one request."""
    request = session.scalar(
        select(CapturedRequest).where(CapturedRequest.request_id == request_id)
    )
    if request is None:
        return None

    def rows(model: Any) -> Sequence[Any]:
        return session.scalars(
            select(model).where(model.request_id == request_id).order_by(model.id)
        ).all()

    calls = rows(CapturedCall)
    exceptions = rows(CapturedException)
    return {
        **_summary(request),
        "trace_id": request.trace_id,
        "url": request.url,
        "client_ip": request.client_ip,
        "query_params": request.query_params,
        "headers": request.headers or {},
        "body": request.body,
        "response_headers": request.response_headers or {},
        "response_body": request.response_body,
        "exception": _exception(exceptions[0]) if exceptions else None,
        "calls": [
            {
                "kind": call.kind,
                "label": call.label,
                "signature": call.signature,
                "start_ms": call.start_ms,
                "duration_ms": call.duration_ms,
                "source": call.source,
                "error": call.error,
                "detail": call.detail or {},
            }
            for call in sorted(calls, key=lambda call: call.start_ms)
        ],
        "repeats": _repeats(calls),
        "logs": [_log(log) for log in rows(CapturedLog)],
        "tasks": [_task(task) for task in rows(BackgroundTask)],
    }


def list_issues(session: Session, slow_ms: float) -> List[Dict[str, Any]]:
    """Exceptions, calls repeated within one request, and slow queries, grouped by cause."""
    issues = [
        *_group_issues("exception", _exceptions(session)),
        *_group_issues("repeated_call", _repeated_calls(session)),
        *_group_issues("slow_query", _slow_queries(session, slow_ms)),
    ]
    return sorted(issues, key=lambda issue: issue["last_seen"], reverse=True)


def _exceptions(session: Session) -> Iterator[Dict[str, Any]]:
    rows = session.execute(
        select(*SUMMARY_COLUMNS, CapturedException)
        .join(CapturedException, CapturedException.request_id == CapturedRequest.request_id)
        .order_by(CapturedRequest.id.desc())
    )
    for row in rows:
        error = row.CapturedException
        yield {
            "request": row,
            "cause": f"{error.exception_type}:{error.source or ''}",
            "title": error.exception_type,
            "message": error.exception_value,
            "source": error.source,
        }


def _repeated_calls(session: Session) -> Iterator[Dict[str, Any]]:
    repeated = repeated_calls(
        CapturedCall.request_id,
        CapturedCall.signature,
        func.min(CapturedCall.label).label("label"),
        func.min(CapturedCall.source).label("source"),
        func.count().label("times"),
    ).subquery()
    rows = session.execute(
        select(
            *SUMMARY_COLUMNS,
            *(repeated.c[name] for name in ("signature", "label", "source", "times")),
        )
        .join(repeated, repeated.c.request_id == CapturedRequest.request_id)
        .order_by(CapturedRequest.id.desc())
    )
    for row in rows:
        yield {
            "request": row,
            "cause": row.signature,
            "signature": row.signature,
            "title": row.label,
            "source": row.source,
            "worst": row.times,
        }


def _slow_queries(session: Session, slow_ms: float) -> Iterator[Dict[str, Any]]:
    rows = session.execute(
        select(
            *SUMMARY_COLUMNS,
            CapturedCall.signature,
            CapturedCall.label,
            CapturedCall.source,
            CapturedCall.duration_ms.label("query_ms"),
        )
        .join(CapturedCall, CapturedCall.request_id == CapturedRequest.request_id)
        .where(CapturedCall.kind == "sql", CapturedCall.duration_ms >= slow_ms)
        .order_by(CapturedRequest.id.desc())
    )
    for row in rows:
        yield {
            "request": row,
            "cause": row.signature,
            "signature": row.signature,
            "title": row.label,
            "source": row.source,
            "worst": row.query_ms,
        }


def _group_issues(kind: str, occurrences: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge occurrences with the same cause. They come newest first."""
    issues: Dict[str, Dict[str, Any]] = {}
    for occurrence in occurrences:
        request = occurrence["request"]
        issue = issues.setdefault(
            occurrence["cause"],
            {
                "id": signature(kind, occurrence["cause"]),
                "kind": kind,
                "title": occurrence["title"],
                "message": occurrence.get("message"),
                "source": occurrence["source"],
                "signature": occurrence.get("signature"),
                "count": 0,
                "worst": 0,  # most repeats in one request, or the longest run in milliseconds
                "last_seen": iso(request.created_at),
                "endpoints": [],
                "requests": [],
            },
        )
        issue["count"] += 1
        issue["worst"] = max(issue["worst"], occurrence.get("worst", 0))
        endpoint = f"{request.method} {request.route or request.path}"
        if endpoint not in issue["endpoints"]:
            issue["endpoints"].append(endpoint)
        _add_example(issue["requests"], request)
    return list(issues.values())


def list_endpoints(session: Session) -> List[Dict[str, Any]]:
    """Each route with its traffic, errors, response times and what its time is spent on."""
    groups = defaultdict(list)
    for row in session.execute(select(*SUMMARY_COLUMNS)):
        groups[row.method, row.route].append(row)

    spent: Dict[tuple, Dict[str, float]] = defaultdict(dict)
    for row in session.execute(
        select(
            CapturedRequest.method,
            CapturedRequest.route,
            CapturedCall.kind,
            func.sum(CapturedCall.duration_ms).label("total_ms"),
        )
        .join(CapturedCall, CapturedCall.request_id == CapturedRequest.request_id)
        .group_by(CapturedRequest.method, CapturedRequest.route, CapturedCall.kind)
    ):
        spent[row.method, row.route][row.kind] = row.total_ms

    endpoints = []
    for (method, route), rows in groups.items():
        durations = sorted(_ms(row.duration_ms) for row in rows)
        endpoints.append(
            {
                "method": method,
                "route": route,
                "count": len(rows),
                "errors": sum((row.status_code or 0) >= 500 for row in rows),
                "p50_ms": _percentile(durations, 0.5),
                "p95_ms": _percentile(durations, 0.95),
                "max_ms": durations[-1],
                "total_ms": _ms(sum(durations)),
                "spent_ms": {kind: _ms(total) for kind, total in spent[method, route].items()},
                "last_seen": iso(max(row.created_at for row in rows)),
            }
        )
    return sorted(endpoints, key=lambda endpoint: endpoint["total_ms"], reverse=True)


def list_calls(session: Session, kind: str, slow_ms: float) -> List[Dict[str, Any]]:
    """Calls of one kind grouped by signature, the ones that took the most time first."""
    repeats: Dict[str, int] = {}
    for row in session.execute(repeated_calls(CapturedCall.signature, func.count().label("times"))):
        repeats[row.signature] = max(repeats.get(row.signature, 0), row.times)

    total_ms = func.sum(CapturedCall.duration_ms)
    rows = session.execute(
        select(
            CapturedCall.signature,
            func.min(CapturedCall.label).label("label"),
            func.min(CapturedCall.source).label("source"),
            func.count().label("count"),
            func.count(distinct(CapturedCall.request_id)).label("requests"),
            func.count(CapturedCall.error).label("errors"),
            total_ms.label("total_ms"),
            func.max(CapturedCall.duration_ms).label("max_ms"),
        )
        .where(CapturedCall.kind == kind)
        .group_by(CapturedCall.signature)
        .order_by(total_ms.desc())
        .limit(MAX_GROUPS)
    ).all()  # DuckDB drops an unread result when the next query runs
    tokens = _tokens_by_signature(session) if kind == "llm" else {}
    return [
        {
            **row._mapping,
            "total_ms": _ms(row.total_ms),
            "avg_ms": _ms(row.total_ms / row.count),
            "repeats": repeats.get(row.signature, 0),
            "slow": kind == "sql" and row.max_ms >= slow_ms,
            **tokens.get(row.signature, {}),
        }
        for row in rows
    ]


def get_call(session: Session, signature: str) -> Optional[Dict[str, Any]]:
    """Where a query or outgoing call comes from, and the latest requests that made it."""
    rows = session.execute(
        select(
            *SUMMARY_COLUMNS,
            CapturedCall.kind,
            CapturedCall.label,
            CapturedCall.source,
            CapturedCall.duration_ms.label("call_ms"),
        )
        .join(CapturedCall, CapturedCall.request_id == CapturedRequest.request_id)
        .where(CapturedCall.signature == signature)
        .order_by(CapturedRequest.id.desc())
    ).all()
    if not rows:
        return None

    requests: List[Dict[str, Any]] = []
    for row in rows:
        _add_example(requests, row)
    durations = sorted(row.call_ms for row in rows)
    return {
        "signature": signature,
        "kind": rows[0].kind,
        "label": rows[0].label,
        "count": len(rows),
        "p50_ms": _percentile(durations, 0.5),
        "p95_ms": _percentile(durations, 0.95),
        "max_ms": durations[-1],
        "sources": [
            {"source": source, "count": count}
            for source, count in Counter(row.source for row in rows).most_common()
            if source
        ],
        "requests": requests,
    }


def list_logs(
    session: Session,
    level: str = "",
    search: str = "",
    limit: int = 200,
    before_id: Optional[int] = None,
    after_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Log records of at least ``level``, the newest first."""
    query = select(CapturedLog)
    if level:
        query = query.where(CapturedLog.level.in_(LEVELS[LEVELS.index(level.upper()) :]))
    if search:
        query = query.where(CapturedLog.message.icontains(search, autoescape=True))
    if before_id is not None:
        query = query.where(CapturedLog.id < before_id)
    if after_id is not None:
        query = query.where(CapturedLog.id > after_id)
    logs = session.scalars(query.order_by(CapturedLog.id.desc()).limit(limit + 1)).all()
    return {
        "items": [_log(log) for log in logs[:limit]],
        "has_more": len(logs) > limit,
        "newest_id": _newest_id(session, CapturedLog),
    }


def list_tasks(session: Session, limit: int = 200) -> List[Dict[str, Any]]:
    tasks = session.scalars(select(BackgroundTask).order_by(BackgroundTask.id.desc()).limit(limit))
    return [_task(task) for task in tasks]


def get_overview(session: Session, slow_ms: float) -> Dict[str, Any]:
    def count(model: Any) -> int:
        return session.scalar(select(func.count()).select_from(model)) or 0

    return {
        "requests": count(CapturedRequest),
        "issues": len(list_issues(session, slow_ms)),
        "tasks": count(BackgroundTask),
    }


def iso(moment: Optional[datetime]) -> Optional[str]:
    """Some databases drop the time zone, others return the server's. Always answer in UTC."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _newest_id(session: Session, model: Any) -> int:
    """Lets the dashboard notice that the data was deleted or that the app restarted."""
    return session.scalar(select(func.max(model.id))) or 0


def _summary(request: Any) -> Dict[str, Any]:
    return {
        "id": request.id,
        "request_id": request.request_id,
        "method": request.method,
        "path": request.path,
        "route": request.route,
        "status_code": request.status_code,
        "duration_ms": _ms(request.duration_ms),
        "created_at": iso(request.created_at),
    }


def _add_example(examples: List[Dict[str, Any]], request: Any) -> None:
    if len(examples) < EXAMPLES and all(e["id"] != request.id for e in examples):
        examples.append(_summary(request))


def _exception(error: CapturedException) -> Dict[str, Any]:
    return {
        "type": error.exception_type,
        "message": error.exception_value,
        "source": error.source,
        "function": error.function,
        "code": error.code or [],
        "traceback": error.traceback,
    }


def _log(log: CapturedLog) -> Dict[str, Any]:
    return {
        "id": log.id,
        "request_id": log.request_id,
        "level": log.level,
        "logger": log.logger_name,
        "message": log.message,
        "source": app_path(log.pathname or "") and f"{app_path(log.pathname)}:{log.lineno}",
        "traceback": log.exc_info,
        "created_at": iso(log.created_at),
    }


def _task(task: BackgroundTask) -> Dict[str, Any]:
    return {
        "id": task.id,
        "request_id": task.request_id,
        "name": task.name,
        "status": "failed" if task.error else "completed" if task.end_time else "running",
        "duration_ms": _ms(task.duration_ms),
        "error": task.error,
        "created_at": iso(task.created_at),
    }


def _tokens_by_signature(session: Session) -> Dict[str, Dict[str, int]]:
    tokens: Dict[str, Dict[str, int]] = {}
    for name, detail in session.execute(
        select(CapturedCall.signature, CapturedCall.detail).where(CapturedCall.kind == "llm")
    ):
        total = tokens.setdefault(name, {"tokens_in": 0, "tokens_out": 0})
        for direction in total:
            total[direction] += (detail or {}).get(direction, 0)
    return tokens


def _repeats(calls: Iterable[Any]) -> Dict[str, int]:
    """How often each repeated call ran, by signature."""
    counts = Counter(call.signature for call in calls if call.kind != "llm")
    return {name: count for name, count in counts.items() if count >= REPEATED_CALL_THRESHOLD}


def _strip(calls: Iterable[Any], duration_ms: float) -> List[List[Any]]:
    """The calls of a request as ``[kind, start_ms, duration_ms]``, with tiny gaps closed."""
    gap = duration_ms / STRIP_RESOLUTION
    strip: List[List[Any]] = []
    for call in calls:
        end = call.start_ms + call.duration_ms
        if call.start_ms > duration_ms:
            break  # made by a background task, after the response
        last = strip[-1] if strip else None
        if last and last[0] == call.kind and call.start_ms - (last[1] + last[2]) < gap:
            last[2] = round(max(end, last[1] + last[2]) - last[1], 2)
        else:
            strip.append([call.kind, call.start_ms, call.duration_ms])
    return strip


def _ms(value: Optional[float]) -> float:
    """Databases of older versions store durations in single precision."""
    return round(value or 0, 2)


def _percentile(ordered: Sequence[float], share: float) -> float:
    return ordered[ceil(len(ordered) * share) - 1]
