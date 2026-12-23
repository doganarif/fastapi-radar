"""Where Radar keeps what it captured."""

import json
import logging
import multiprocessing
import os
import re
import threading
import uuid
import warnings
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from .models import (
    BackgroundTask,
    Base,
    CapturedCall,
    CapturedException,
    CapturedLog,
    CapturedRequest,
    utcnow,
)
from .recording import in_radar

logger = logging.getLogger("fastapi_radar")

SAVES_BETWEEN_PRUNES = 50


class Storage:
    """Writes captured rows and removes the old ones."""

    def __init__(self, engine: Engine, max_requests: int, retention_hours: int):
        self.engine = engine
        self.max_requests = max_requests
        self.retention_hours = retention_hours
        self._session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        self._prune_lock = threading.Lock()
        self._saves = 0

    def create_tables(self) -> None:
        try:
            create_tables(self.engine)
        except DBAPIError as error:
            if not is_used_by_another_process(error):
                raise
            warnings.warn(
                f"FastAPI Radar: Another process uses '{self.engine.url.database}'. "
                "Using in-memory database, whose data only this process can show.",
                UserWarning,
            )
            _keep_in_memory(self.engine)
            create_tables(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._session_factory()
        token = in_radar.set(True)
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
            in_radar.reset(token)

    def save(self, rows: List[Any]) -> None:
        """Store what was captured. A storage failure must never fail the app."""
        try:
            with self.session() as session:
                if self.engine.dialect.name == "duckdb":
                    _insert_into_duckdb(session, rows)
                else:
                    session.add_all(rows)
                session.commit()
            self._saves += 1
            if self._saves % SAVES_BETWEEN_PRUNES == 0:
                self.prune()
        except Exception as error:
            # The error text carries the SQL parameters, i.e. the captured body and headers.
            logger.warning("Could not store captured data: %s", type(error).__name__)

    def update_request(self, request_id: str, values: Dict[str, Any]) -> None:
        with self.session() as session:
            session.query(CapturedRequest).filter_by(request_id=request_id).update(values)
            session.commit()

    def prune(self) -> int:
        """Delete what is older than the retention period or beyond the newest max_requests."""
        if not self._prune_lock.acquire(blocking=False):
            return 0
        try:
            cutoff = utcnow() - timedelta(hours=self.retention_hours)
            with self.session() as session:
                oldest_kept = session.scalar(
                    select(CapturedRequest.created_at)
                    .order_by(CapturedRequest.created_at.desc())
                    .offset(self.max_requests - 1)
                    .limit(1)
                )
                deleted = delete_captured_data(session, before=cutoff)
                if oldest_kept:
                    deleted += delete_captured_data(session, before=oldest_kept)
                return deleted
        finally:
            self._prune_lock.release()


def _insert_into_duckdb(session: Session, rows: List[Any]) -> None:
    """Add rows as one JSON text per table.

    DuckDB needs half a millisecond for each row that comes as parameters, and a request
    can have a thousand calls.
    """
    for model in {type(row): None for row in rows}:
        table = model.__tablename__
        names = [name for name in model.__table__.columns.keys() if name != "id"]
        values = [
            {name: getattr(row, name) for name in names} for row in rows if type(row) is model
        ]
        # DuckDB refuses text with half a surrogate pair.
        text_of_rows = json.dumps(values, default=str, ensure_ascii=False)
        text_of_rows = text_of_rows.encode("utf-8", errors="replace").decode()
        shape = json.dumps([dict.fromkeys(names, "VARCHAR")])
        session.connection().exec_driver_sql(
            f"INSERT INTO {table} (id, {', '.join(names)}) "  # nosec B608
            f"SELECT nextval('{table}_id_seq'), {', '.join(f'r.{name}' for name in names)} "
            f"FROM (SELECT unnest(from_json(?, '{shape}')) AS r)",
            (text_of_rows,),
        )


def delete_captured_data(session: Session, before: Optional[datetime] = None) -> int:
    """Delete everything Radar captured, or only what is older than ``before``.

    Returns the number of deleted requests.
    """
    for model in (CapturedCall, CapturedException, CapturedLog, BackgroundTask, CapturedRequest):
        query = session.query(model)
        if before is not None:
            query = query.filter(model.created_at < before)
        count = query.count()  # DuckDB does not report how many rows it deleted
        query.delete(synchronize_session=False)

    session.commit()
    return count


def create_tables(engine: Engine) -> None:
    """Create the tables, and add the columns that a database of an older version lacks."""
    try:
        Base.metadata.create_all(bind=engine)
        with engine.begin() as connection:
            for table in Base.metadata.sorted_tables:
                existing = connection.execute(select(text("*")).select_from(table).limit(0)).keys()
                for column in table.columns:
                    if column.name not in existing:
                        column_type = column.type.compile(engine.dialect)
                        connection.execute(
                            text(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {column_type}")
                        )
    except Exception as error:
        # With auto-reload, several processes create the tables at the same time.
        concurrent = re.search(r"already exists|\b(dead)?lock(ed)?\b", str(error), re.IGNORECASE)
        if not concurrent or is_used_by_another_process(error):
            raise


def create_duckdb_engine(storage_url: str, **engine_options: Any) -> Engine:
    """Create a DuckDB engine that gives every session its own connection.

    A DuckDB connection holds one transaction at a time, so concurrent requests cannot
    share one. An unnamed in-memory database is private to its connection; naming it
    lets all pooled connections see the same data.
    """
    url = make_url(storage_url)
    if url.database in (None, "", ":memory:"):
        url = url.set(database=_new_memory_database())

    # Unlimited overflow: waiting for a free connection would hold up a request.
    return create_engine(url, poolclass=QueuePool, max_overflow=-1, **engine_options)


def _new_memory_database() -> str:
    return f":memory:radar_{uuid.uuid4().hex}"


def _keep_in_memory(engine: Engine) -> None:
    """Let a DuckDB engine open a database in memory from now on.

    A new engine would do the same, but duckdb-engine cannot create one in a forked process.
    """
    database = _new_memory_database()

    @event.listens_for(engine, "do_connect")
    def use_memory(dialect: Any, record: Any, args: Any, options: Dict[str, Any]) -> None:
        options["database"] = database


def open_default_storage(db_path: Optional[str]) -> Engine:
    """Open the database named by RADAR_STORAGE_URL, or a DuckDB file."""
    storage_url = os.environ.get("RADAR_STORAGE_URL")
    if storage_url:
        if "duckdb" in storage_url:
            return create_duckdb_engine(storage_url)
        return create_engine(storage_url)

    if is_reload_worker():
        warnings.warn(
            "FastAPI Radar: Detected development mode with auto-reload. "
            "Using in-memory database to avoid file locking issues. "
            "Data will not persist between reloads.",
            UserWarning,
        )
        return open_duckdb(":memory:")
    return open_duckdb(str(duckdb_file(db_path)))


def open_duckdb(database: str) -> Engine:
    return create_duckdb_engine(
        f"duckdb:///{database}",
        connect_args={"read_only": False, "config": {"memory_limit": "500mb"}},
    )


def is_used_by_another_process(error: Exception) -> bool:
    """Whether a DuckDB file could not be opened because another process has it open."""
    message = str(error)
    return "Could not set lock" in message or "used by another process" in message


def duckdb_file(db_path: Optional[str]) -> Path:
    """The database file to use, creating the directory it is in."""
    default = Path.cwd() / "radar.duckdb"
    if not db_path:
        return default

    path = Path(db_path).resolve()
    file = path if path.suffix.lower() == ".duckdb" else path / "radar.duckdb"
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        return file
    except OSError as error:
        warnings.warn(
            f"Failed to create database path '{db_path}': {error}. Using current directory.",
            UserWarning,
        )
        return default


def is_reload_worker() -> bool:
    """Check if we're running in a reload worker process (used by fastapi dev)."""
    if os.environ.get("UVICORN_RELOAD") or os.environ.get("WERKZEUG_RUN_MAIN"):
        return True
    process_name = multiprocessing.current_process().name
    return process_name != "MainProcess" and "SpawnProcess" in process_name
