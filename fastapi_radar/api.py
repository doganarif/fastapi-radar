"""The JSON API behind the dashboard."""

from contextlib import AbstractContextManager
from contextvars import copy_context
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from . import views
from .agent import as_curl, describe_request
from .filters import InvalidFilter
from .models import CapturedRequest, utcnow
from .replay import NotReplayable, ReplayTimeout, replay
from .storage import delete_captured_data


def create_api_router(
    get_session: Callable[[], AbstractContextManager],
    prefix: str,
    dependencies: List[Any],
    slow_ms: float,
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["radar"], dependencies=dependencies)
    context = copy_context()  # as it is before any request

    @router.get("/overview")
    def overview() -> Dict[str, Any]:
        with get_session() as session:
            return views.get_overview(session, slow_ms)

    @router.get("/requests")
    def requests(
        filter: str = "",
        limit: int = Query(100, ge=1, le=500),
        before_id: Optional[int] = None,
        after_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        with get_session() as session:
            try:
                return views.list_requests(session, filter, limit, before_id, after_id)
            except InvalidFilter as error:
                raise HTTPException(status_code=400, detail=str(error))

    @router.get("/requests/{request_id}")
    def request_detail(request_id: str) -> Dict[str, Any]:
        with get_session() as session:
            return _found(views.get_request(session, request_id))

    @router.get("/requests/{request_id}/agent")
    def request_for_agent(request_id: str) -> Dict[str, str]:
        with get_session() as session:
            return {"text": describe_request(_found(views.get_request(session, request_id)))}

    @router.get("/requests/{request_id}/curl")
    def request_as_curl(request_id: str) -> Dict[str, str]:
        with get_session() as session:
            return {"curl": as_curl(_found(_load(session, request_id)))}

    @router.post("/requests/{request_id}/replay")
    async def replay_request(request_id: str, request: Request) -> Dict[str, Any]:
        def load() -> CapturedRequest:
            with get_session() as session:
                return _found(_load(session, request_id))

        try:
            return await replay(await run_in_threadpool(load), request, context)
        except NotReplayable as error:
            raise HTTPException(status_code=409, detail=str(error))
        except ReplayTimeout as error:
            raise HTTPException(status_code=504, detail=str(error))

    @router.get("/issues")
    def issues() -> List[Dict[str, Any]]:
        with get_session() as session:
            return views.list_issues(session, slow_ms)

    @router.get("/endpoints")
    def endpoints() -> List[Dict[str, Any]]:
        with get_session() as session:
            return views.list_endpoints(session)

    @router.get("/calls")
    def calls(kind: str = Query("sql", pattern="^(sql|http|llm)$")) -> List[Dict[str, Any]]:
        with get_session() as session:
            return views.list_calls(session, kind, slow_ms)

    @router.get("/calls/{signature}")
    def call_detail(signature: str) -> Dict[str, Any]:
        with get_session() as session:
            return _found(views.get_call(session, signature))

    @router.get("/logs")
    def logs(
        level: str = Query("", pattern=f"^({'|'.join(views.LEVELS)})?$"),
        search: str = "",
        limit: int = Query(200, ge=1, le=1000),
        before_id: Optional[int] = None,
        after_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        with get_session() as session:
            return views.list_logs(session, level, search, limit, before_id, after_id)

    @router.get("/tasks")
    def tasks() -> List[Dict[str, Any]]:
        with get_session() as session:
            return views.list_tasks(session)

    @router.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok"}

    @router.delete("/clear")
    def clear(older_than_hours: Optional[int] = Query(None, ge=1)) -> Dict[str, int]:
        before = utcnow() - timedelta(hours=older_than_hours) if older_than_hours else None
        with get_session() as session:
            return {"deleted": delete_captured_data(session, before=before)}

    return router


def _load(session: Session, request_id: str) -> Optional[CapturedRequest]:
    return session.scalar(select(CapturedRequest).where(CapturedRequest.request_id == request_id))


def _found(result: Any) -> Any:
    if result is None:
        raise HTTPException(status_code=404, detail="Not found. It may have been deleted.")
    return result
