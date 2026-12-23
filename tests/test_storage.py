"""Radar's storage must cope with concurrent requests and never fail the app."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from sqlalchemy import text

from fastapi_radar import Radar
from fastapi_radar.models import Base, Span, Trace
from fastapi_radar.radar import create_duckdb_engine

DASHBOARD_READS = ("stats", "requests", "queries", "traces")


@pytest.fixture(params=["file", "memory"])
def duckdb_storage(request, tmp_path):
    database = tmp_path / "radar.duckdb" if request.param == "file" else ":memory:"
    engine = create_duckdb_engine(f"duckdb:///{database}")
    yield engine
    engine.dispose()


@pytest.fixture
def radar(duckdb_storage):
    app = FastAPI()
    radar = Radar(app, storage_engine=duckdb_storage)
    radar.create_tables()

    @app.get("/hello")
    def hello():
        return {"ok": True}

    @app.get("/cookies")
    def cookies(response: Response):
        response.set_cookie("first", "1")
        response.set_cookie("second", "2")
        return {"ok": True}

    return radar


def test_sessions_do_not_share_a_transaction(duckdb_storage):
    Base.metadata.create_all(duckdb_storage)
    both_open = threading.Barrier(2, timeout=5)

    def open_transaction():
        with duckdb_storage.begin() as connection:
            both_open.wait()
            return connection.execute(text("select count(*) from radar_requests")).scalar()

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(open_transaction) for _ in range(2)]

    assert [result.result() for result in results] == [0, 0]


def test_concurrent_app_and_dashboard_requests_all_succeed(radar):
    paths = ["/hello", *(f"/__radar/api/{name}" for name in DASHBOARD_READS)] * 12

    with TestClient(radar.app) as client, ThreadPoolExecutor(12) as pool:
        statuses = list(pool.map(lambda path: client.get(path).status_code, paths))
        stored = client.get("/__radar/api/stats").json()["total_requests"]

    assert set(statuses) == {200}
    assert stored == paths.count("/hello")


def test_replay_and_trace_detail_open_nested_sessions(radar):
    client = TestClient(radar.app)
    client.get("/hello")
    request_id = client.get("/__radar/api/requests").json()[0]["request_id"]
    trace_id = client.get("/__radar/api/traces").json()[0]["trace_id"]

    assert client.post(f"/__radar/api/requests/{request_id}/replay").json()["status_code"] == 200
    assert client.get(f"/__radar/api/traces/{trace_id}").status_code == 200


def test_requests_sharing_a_trace_id_extend_one_trace(radar):
    client = TestClient(radar.app)

    for _ in range(3):
        assert client.get("/hello", headers={"x-trace-id": "shared"}).status_code == 200

    with radar.get_session() as session:
        assert session.query(Trace).one().span_count == 3
        assert session.query(Span).filter(Span.trace_id == "shared").count() == 3


def test_storage_failure_does_not_fail_the_request(radar, caplog):
    Base.metadata.drop_all(radar.storage_engine)

    response = TestClient(radar.app).get("/hello?note=private-value")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "Could not store a captured request" in caplog.text
    assert "private-value" not in "".join(
        record.getMessage() for record in caplog.records if record.name == "fastapi_radar"
    )


def test_repeated_response_headers_survive(radar):
    response = TestClient(radar.app).get("/cookies")

    assert len(response.headers.get_list("set-cookie")) == 2


def test_clear_removes_everything_captured(radar):
    client = TestClient(radar.app)
    client.get("/hello")

    assert client.delete("/__radar/api/clear").status_code == 200

    with radar.get_session() as session:
        for table in Base.metadata.sorted_tables:
            assert session.query(table).count() == 0, table.name


def test_nested_dashboard_pages_resolve_their_assets(radar):
    page = TestClient(radar.app).get("/__radar/requests/some-id")

    assert '<base href="/__radar/">' in page.text


def test_unhandled_exception_is_counted_as_a_failure(radar):
    @radar.app.get("/fail")
    def fail():
        raise RuntimeError("fail")

    client = TestClient(radar.app, raise_server_exceptions=False)
    assert client.get("/fail").status_code == 500

    assert client.get("/__radar/api/requests/counts").json()["failed"] == 1
