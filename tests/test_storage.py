"""Radar's storage copes with load, old databases and failures without harming the app."""

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from fastapi_radar import Radar, storage
from fastapi_radar.models import Base, CapturedCall, CapturedLog, CapturedRequest, utcnow

from .conftest import API


@pytest.fixture(params=["duckdb file", "duckdb memory", "sqlite file"])
def storage_engine(request, tmp_path):
    if request.param == "sqlite file":
        engine = create_engine(f"sqlite:///{tmp_path}/radar.db")
    elif request.param == "duckdb file":
        engine = storage.create_duckdb_engine(f"duckdb:///{tmp_path}/radar.duckdb")
    else:
        engine = storage.create_duckdb_engine("duckdb:///:memory:")
    yield engine
    engine.dispose()


def captured(number, age=timedelta()):
    created_at = utcnow() - age
    request_id = f"request-{number}"
    return [
        CapturedRequest(
            request_id=request_id,
            method="GET",
            url="http://localhost/",
            path=f"/{number}",
            duration_ms=1,
            created_at=created_at,
        ),
        CapturedCall(
            request_id=request_id,
            kind="sql",
            label="SELECT 1",
            signature="x",
            start_ms=0,
            duration_ms=1,
            created_at=created_at,
        ),
    ]


def test_unusual_text_is_stored_like_any_other(storage_engine):
    storage.create_tables(storage_engine)
    store = storage.Storage(storage_engine, max_requests=10, retention_hours=1)
    unusual = '\'; DROP TABLE "x" \\ \n \t é 😀'
    request, call = captured(1)
    request.body, request.headers = unusual, {"a": unusual}
    call.label, call.detail = "broken \ud83d \0", {"rows": 2**40, "parameters": [unusual]}
    store.save([request, call])

    with store.session() as session:
        request, call = session.query(CapturedRequest).one(), session.query(CapturedCall).one()
        assert (request.body, request.headers) == (unusual, {"a": unusual})
        assert call.label.startswith("broken ")
        assert call.detail == {"rows": 2**40, "parameters": [unusual]}
        assert request.created_at is not None and request.duration_ms == 1


def test_sessions_do_not_share_a_transaction(storage_engine):
    Base.metadata.create_all(storage_engine)
    both_open = threading.Barrier(2, timeout=5)

    def open_transaction():
        with storage_engine.begin() as connection:
            both_open.wait()
            return connection.execute(text("select count(*) from radar_requests")).scalar()

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(open_transaction) for _ in range(2)]

    assert [result.result() for result in results] == [0, 0]


def test_concurrent_app_and_dashboard_requests_all_succeed(app, client):
    @app.get("/hello")
    def hello():
        return "hello"

    reads = ("overview", "requests", "calls", "issues")
    paths = ["/hello", *(f"{API}/{name}" for name in reads)] * 12
    with ThreadPoolExecutor(12) as pool:
        statuses = list(pool.map(lambda path: client.get(path).status_code, paths))

    assert set(statuses) == {200}
    assert client.get(f"{API}/overview").json()["requests"] == paths.count("/hello")


def test_storage_failure_does_not_fail_the_request(app, radar, client, caplog):
    @app.get("/hello")
    def hello():
        return "hello"

    radar.drop_tables()
    response = client.get("/hello?note=private-value")

    assert response.json() == "hello"
    assert "Could not store captured data" in caplog.text
    assert "private-value" not in "".join(
        record.getMessage() for record in caplog.records if record.name == "fastapi_radar"
    )


def test_repeated_response_headers_survive(app, client):
    @app.get("/cookies")
    def cookies(response: Response):
        response.set_cookie("first", "1")
        response.set_cookie("second", "2")

    assert len(client.get("/cookies").headers.get_list("set-cookie")) == 2


def test_only_the_newest_requests_are_kept(storage_engine):
    storage.create_tables(storage_engine)
    store = storage.Storage(storage_engine, max_requests=10, retention_hours=24)

    for number in range(storage.SAVES_BETWEEN_PRUNES):
        store.save(captured(number))

    with store.session() as session:
        kept = {request.path for request in session.query(CapturedRequest)}
        assert kept == {f"/{number}" for number in range(40, 50)}
        assert session.query(CapturedCall).count() == 10


def test_old_data_is_deleted(radar):
    with radar.get_session() as session:
        session.add_all([*captured("old", timedelta(hours=25)), *captured("new")])
        session.add(CapturedLog(message="old", created_at=utcnow() - timedelta(hours=25)))
        session.commit()

    assert radar.storage.prune() == 1
    assert radar.cleanup() == 0
    assert radar.cleanup(older_than_hours=1) == 0

    with radar.get_session() as session:
        assert [request.path for request in session.query(CapturedRequest)] == ["/new"]
        assert session.query(CapturedCall).count() == 1
        assert session.query(CapturedLog).count() == 0


def test_database_of_an_older_version_is_brought_up_to_date(app, radar, storage_engine, client):
    radar.drop_tables()
    with storage_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE radar_exceptions (id INTEGER PRIMARY KEY, request_id VARCHAR,"
                " exception_type VARCHAR, exception_value TEXT, traceback TEXT,"
                " created_at TIMESTAMP)"
            )
        )
        connection.execute(text("INSERT INTO radar_exceptions (id, request_id) VALUES (1, 'old')"))
        if storage_engine.dialect.name == "duckdb":
            connection.execute(text("CREATE SEQUENCE radar_exceptions_id_seq START 2"))

    radar.create_tables()
    radar.create_tables()

    @app.get("/broken")
    def broken():
        raise ValueError("new")

    client.get("/broken")
    with storage_engine.connect() as connection:
        rows = connection.execute(text("SELECT id, function FROM radar_exceptions ORDER BY id"))
        assert rows.all() == [(1, None), (2, "broken")]


def test_async_storage_engine_is_refused(app):
    with pytest.raises(TypeError, match="synchronous engine"):
        Radar(app, storage_engine=create_async_engine("sqlite+aiosqlite:///:memory:"))


@pytest.mark.parametrize("given, file", [("data", "data/radar.duckdb"), ("my.duckdb", "my.duckdb")])
def test_db_path_is_a_directory_or_a_file(app, tmp_path, given, file):
    radar = Radar(app, db_path=str(tmp_path / given))
    radar.create_tables()

    assert (tmp_path / file).exists()
    radar.storage_engine.dispose()


def test_unusable_db_path_falls_back_to_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "file").touch()

    with pytest.warns(UserWarning, match="Failed to create"):
        assert storage.duckdb_file("file/inside") == tmp_path / "radar.duckdb"


def test_storage_url_from_the_environment(app, tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_STORAGE_URL", f"sqlite:///{tmp_path}/radar.db")

    assert Radar(app).storage_engine.dialect.name == "sqlite"


def test_a_file_another_process_uses_is_left_to_it(app, tmp_path):
    program = (
        "import duckdb, sys; file = duckdb.connect(sys.argv[1]); print(1, flush=True); input()"
    )
    file = str(tmp_path / "radar.duckdb")
    with subprocess.Popen(
        [sys.executable, "-c", program, file], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as other:
        other.stdout.readline()
        radar = Radar(app, db_path=str(tmp_path))
        with pytest.warns(UserWarning, match="Another process uses"):
            radar.create_tables()
        other.communicate(b"\n")

    client = TestClient(app)
    client.get("/")
    assert len(client.get(f"{API}/requests").json()["items"]) == 1


def test_a_damaged_file_is_reported(app, tmp_path):
    (tmp_path / "radar.duckdb").write_bytes(b"no database, but a block of text" * 1000)

    with pytest.raises(DBAPIError):
        Radar(app, db_path=str(tmp_path)).create_tables()


def test_reload_worker_keeps_data_in_memory(app, monkeypatch):
    monkeypatch.setenv("UVICORN_RELOAD", "true")

    with pytest.warns(UserWarning, match="auto-reload"):
        assert Radar(app).storage_engine.url.database.startswith(":memory:")
