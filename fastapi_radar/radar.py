"""Main Radar class for FastAPI Radar."""

import logging
from contextlib import AbstractContextManager
from datetime import timedelta
from typing import Any, Callable, List, Optional, Union

from fastapi import Depends, FastAPI
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Session
from starlette.types import ASGIApp

from .api import create_api_router
from .capture import QueryCapture
from .log_handler import RadarLoggingHandler
from .mcp import create_mcp_router
from .middleware import RadarMiddleware, watch_exception_handler
from .models import Base, utcnow
from .outgoing import capture_outgoing_calls
from .storage import Storage, delete_captured_data, open_default_storage
from .ui import create_dashboard_router


class Radar:
    def __init__(
        self,
        app: FastAPI,
        db_engine: Optional[Union[Engine, AsyncEngine]] = None,
        storage_engine: Optional[Engine] = None,
        dashboard_path: str = "/__radar",
        max_requests: int = 1000,
        retention_hours: int = 24,
        slow_query_threshold: int = 100,
        capture_sql_bindings: bool = True,
        exclude_paths: Optional[List[str]] = None,
        theme: str = "auto",
        enable_tracing: bool = True,
        service_name: str = "fastapi-app",
        include_in_schema: bool = True,
        db_path: Optional[str] = None,
        auth_dependency: Optional[Callable] = None,
        max_body_size: int = 10000,
        enable_mcp: bool = True,
    ):
        if isinstance(storage_engine, AsyncEngine):
            raise TypeError(
                "storage_engine must be a synchronous engine because Radar stores data through "
                "synchronous sessions. Use create_engine() with a sync driver such as psycopg2. "
                "Async engines are supported for db_engine."
            )

        from . import __version__

        self.app = app
        self.db_engine = db_engine
        self.dashboard_path = dashboard_path.rstrip("/")
        self.retention_hours = retention_hours
        self.capture_sql_bindings = capture_sql_bindings
        self.exclude_paths = [*(exclude_paths or []), self.dashboard_path, "/favicon.ico"]
        self.storage = Storage(
            storage_engine or open_default_storage(db_path), max_requests, retention_hours
        )

        app.add_middleware(
            RadarMiddleware,
            storage=self.storage,
            exclude_paths=self.exclude_paths,
            max_body_size=max_body_size,
            with_sql_parameters=capture_sql_bindings,
        )
        self._watch_exception_handlers()
        if db_engine:
            QueryCapture(capture_parameters=capture_sql_bindings).register(db_engine)
        if enable_tracing:
            capture_outgoing_calls()

        dependencies: List[Any] = [Depends(auth_dependency)] if auth_dependency else []
        app.include_router(
            create_api_router(
                self.get_session, f"{self.dashboard_path}/api", dependencies, slow_query_threshold
            ),
            include_in_schema=include_in_schema,
        )
        if enable_mcp:
            app.include_router(
                create_mcp_router(
                    self.get_session,
                    f"{self.dashboard_path}/mcp",
                    dependencies,
                    slow_query_threshold,
                    title=service_name,
                    version=__version__,
                )
            )
        settings = {
            "version": __version__,
            "theme": theme,
            "mcp": enable_mcp,
            "auth": auth_dependency is not None,
        }
        app.include_router(
            create_dashboard_router(self.dashboard_path, settings, dependencies, include_in_schema)
        )

    def _watch_exception_handlers(self) -> None:
        app = self.app
        build_middleware_stack = app.build_middleware_stack

        def build_watched_stack() -> ASGIApp:
            handlers = app.exception_handlers
            app.exception_handlers = {
                key: watch_exception_handler(handler) if key in (500, Exception) else handler
                for key, handler in handlers.items()
            }
            try:
                return build_middleware_stack()
            finally:
                app.exception_handlers = handlers

        app.build_middleware_stack = build_watched_stack  # type: ignore[method-assign]

    @property
    def storage_engine(self) -> Engine:
        return self.storage.engine

    def get_session(self) -> AbstractContextManager[Session]:
        """Get a database session for radar storage."""
        return self.storage.session()

    def attach_logger(
        self,
        logger: Optional[logging.Logger] = None,
        level: int = logging.DEBUG,
    ) -> logging.Handler:
        """Attach a handler to capture Python log records into the Radar database."""
        handler = RadarLoggingHandler(
            self.get_session, level, with_sql_parameters=self.capture_sql_bindings
        )
        target = logger if logger is not None else logging.getLogger()
        if target.level == logging.NOTSET or target.level > level:
            target.setLevel(level)

        target.addHandler(handler)
        return handler

    def create_tables(self) -> None:
        """Create the database tables, or bring those of an older version up to date."""
        self.storage.create_tables()

    def drop_tables(self) -> None:
        """Drop all Radar tables."""
        Base.metadata.drop_all(bind=self.storage_engine)

    def cleanup(self, older_than_hours: Optional[int] = None) -> int:
        """Delete captured data older than the retention period."""
        cutoff = utcnow() - timedelta(hours=older_than_hours or self.retention_hours)
        with self.get_session() as session:
            return delete_captured_data(session, before=cutoff)
