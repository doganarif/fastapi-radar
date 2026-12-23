"""Middleware for capturing HTTP requests and responses."""

import json
import logging
import time
import traceback
import uuid
from contextvars import ContextVar
from typing import Callable, Optional

from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from .models import CapturedException, CapturedRequest
from .tracing import TraceContext, TracingManager, create_trace_context, set_trace_context
from .utils import get_client_ip, redact_sensitive_data, serialize_headers, truncate_body

logger = logging.getLogger("fastapi_radar")

request_context: ContextVar[Optional[str]] = ContextVar("request_id", default=None)


class RadarMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        get_session: Callable,
        exclude_paths: list[str] = None,
        max_body_size: int = 10000,
        capture_response_body: bool = True,
        enable_tracing: bool = True,
        service_name: str = "fastapi-app",
    ):
        super().__init__(app)
        self.get_session = get_session
        self.exclude_paths = exclude_paths or []
        self.max_body_size = max_body_size
        self.capture_response_body = capture_response_body
        self.enable_tracing = enable_tracing
        self.service_name = service_name
        self.tracing_manager = TracingManager(get_session) if enable_tracing else None

    async def dispatch(self, request: Request, call_next) -> Response:
        if self._should_skip(request):
            return await call_next(request)

        request_id = str(uuid.uuid4())
        request_context.set(request_id)
        start_time = time.time()

        # Create tracing context for this request
        trace_ctx = None
        root_span_id = None

        if self.enable_tracing and self.tracing_manager:
            existing_trace_id = request.headers.get("x-trace-id")
            parent_span_id = request.headers.get("x-parent-span-id")

            if existing_trace_id:
                # Child span for existing trace
                trace_ctx = TraceContext(existing_trace_id, self.service_name)
            else:
                # Create a new trace
                trace_ctx = create_trace_context(self.service_name)

            # Set tracing context
            set_trace_context(trace_ctx)

            # Create root span
            root_span_id = trace_ctx.create_span(
                operation_name=f"{request.method} {request.url.path}",
                parent_span_id=parent_span_id,
                span_kind="server",
                tags={
                    "http.method": request.method,
                    "http.url": str(request.url),
                    "http.path": request.url.path,
                    "http.query": (str(request.query_params) if request.query_params else None),
                    "user_agent": request.headers.get("user-agent"),
                    "request_id": request_id,
                },
            )

            trace_ctx.set_current_span(root_span_id)

        request_body = await self._get_request_body(request)

        captured_request = CapturedRequest(
            request_id=request_id,
            method=request.method,
            url=str(request.url)[:500],
            path=request.url.path[:500],
            query_params=dict(request.query_params) if request.query_params else None,
            headers=serialize_headers(request.headers),
            body=(
                redact_sensitive_data(truncate_body(request_body, self.max_body_size))
                if request_body
                else None
            ),
            client_ip=get_client_ip(request),
        )

        response = None
        exception_data = None

        try:
            response = await call_next(request)

            captured_request.status_code = response.status_code
            captured_request.response_headers = serialize_headers(response.headers)

            if self.capture_response_body:
                body_iterator = response.body_iterator

                async def capture_response():
                    response_body = ""
                    capturing = True
                    async for chunk in body_iterator:
                        yield chunk
                        if capturing:
                            response_body += chunk.decode("utf-8", errors="ignore")
                            try:
                                with self.get_session() as session:
                                    captured_request.response_body = redact_sensitive_data(
                                        truncate_body(response_body, self.max_body_size)
                                    )
                                    session.add(captured_request)
                                    session.commit()
                            except SQLAlchemyError:
                                # CapturedRequest record has been deleted.
                                capturing = False
                            else:
                                capturing = len(response_body) < self.max_body_size

                # Swap the iterator only: rebuilding the response would drop repeated
                # headers such as Set-Cookie.
                response.body_iterator = capture_response()

        except Exception as e:
            captured_request.status_code = 500  # what the client gets for an unhandled error
            exception_data = CapturedException(
                request_id=request_id,
                exception_type=type(e).__name__,
                exception_value=str(e),
                traceback=traceback.format_exc(),
            )

            # Record exception in span
            if trace_ctx and root_span_id:
                trace_ctx.add_span_log(
                    root_span_id,
                    f"Exception occurred: {str(e)}",
                    level="error",
                    exception_type=type(e).__name__,
                )

            raise

        finally:
            duration = round((time.time() - start_time) * 1000, 2)
            captured_request.duration_ms = duration

            # Finish span tracking
            if trace_ctx and root_span_id:
                status = "error" if exception_data else "ok"
                trace_ctx.finish_span(
                    root_span_id,
                    status=status,
                    tags={
                        "http.status_code": response.status_code if response else None,
                        "duration_ms": duration,
                    },
                )

            self._persist(captured_request, exception_data, trace_ctx)
            request_context.set(None)

        return response

    def _persist(
        self,
        captured_request: CapturedRequest,
        exception_data: Optional[CapturedException],
        trace_ctx: Optional[TraceContext],
    ) -> None:
        """Store what was captured. A storage failure must never fail the app's request."""
        try:
            with self.get_session() as session:
                session.add(captured_request)
                if exception_data:
                    session.add(exception_data)
                session.commit()

            if trace_ctx and self.tracing_manager:
                self.tracing_manager.save_trace_context(trace_ctx)
        except SQLAlchemyError as error:
            # The error text carries the SQL parameters, i.e. the captured body and headers.
            logger.warning("Could not store a captured request: %s", type(error).__name__)

    def _should_skip(self, request: Request) -> bool:
        path = request.url.path
        for exclude_path in self.exclude_paths:
            if path.startswith(exclude_path):
                return True
        return False

    async def _get_request_body(self, request: Request) -> Optional[str]:
        try:
            body = await request.body()
            if body:
                content_type = request.headers.get("content-type", "")
                if "application/json" in content_type:
                    try:
                        return json.dumps(json.loads(body), indent=2)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        pass
                return body.decode("utf-8", errors="ignore")
        except Exception:  # nosec B110 - Intentionally silent for body parsing failures
            pass
        return None
