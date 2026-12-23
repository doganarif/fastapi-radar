"""What the middleware records about requests and responses."""

import asyncio

import pytest
from fastapi import APIRouter, BackgroundTasks, FastAPI, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.middleware.errors import ServerErrorMiddleware

from fastapi_radar import Radar
from fastapi_radar.models import CapturedRequest
from fastapi_radar.utils import REDACTED

from .conftest import API


def test_records_a_request_and_its_response(app, client, last_request):
    @app.post("/users/{user_id}")
    def update(user_id: int, change: dict, response: Response):
        response.headers["x-version"] = "7"
        return {"id": user_id, **change}

    client.post("/users/3?notify=yes", json={"name": "Zoë"}, headers={"x-trace-id": "t-1"})

    request = last_request()
    assert request["method"] == "POST"
    assert request["path"] == "/users/3"
    assert request["route"] == "/users/{user_id}"
    assert request["query_params"] == {"notify": "yes"}
    assert request["trace_id"] == "t-1"
    assert "Zoë" in request["body"]
    assert "Zoë" in request["response_body"]
    assert request["response_headers"]["x-version"] == "7"
    assert request["status_code"] == 200
    assert request["duration_ms"] > 0
    assert request["created_at"].endswith("Z")


def test_routes_include_router_and_mount_prefixes(app, client, requests_seen):
    router, sub_app = APIRouter(prefix="/items"), FastAPI()

    @router.get("/{item_id}")
    def item(org: str, item_id: str):
        return item_id

    @sub_app.get("/deep/{name}")
    def deep(name: str):
        return name

    app.include_router(router, prefix="/orgs/{org}")
    app.mount("/sub", sub_app)
    for path in ("/orgs/7/items/3", "/sub/deep/x", "/nothing"):
        client.get(path)

    assert [request["route"] for request in requests_seen()] == [
        None,
        "/sub/deep/{name}",
        "/orgs/{org}/items/{item_id}",
    ]


def test_unhandled_exception_is_recorded_and_still_raised(app, radar, client, last_request):
    @app.get("/broken")
    def broken():
        user = None
        return user.name

    with pytest.raises(AttributeError):
        TestClient(app).get("/broken")

    request = last_request()
    exception = request["exception"]
    assert request["status_code"] == 500
    assert exception["type"] == "AttributeError"
    assert exception["function"] == "broken"
    assert exception["source"].startswith("tests/test_requests.py:")
    failing_line = int(exception["source"].rpartition(":")[2])
    assert dict(exception["code"])[failing_line].strip() == "return user.name"
    assert "site-packages" not in exception["traceback"]


async def sorry(request, error):
    return JSONResponse({"sorry": True}, status_code=503)


def sorry_in_a_thread(request, error):
    return JSONResponse({"sorry": True}, status_code=503)


@pytest.mark.parametrize("handler", [sorry, sorry_in_a_thread])
def test_the_answer_of_an_exception_handler_is_recorded(app, client, requests_seen, handler):
    app.add_exception_handler(Exception, handler)

    @app.get("/broken")
    def broken():
        raise ValueError("broken")

    assert client.get("/broken").status_code == 503

    (request,) = requests_seen()
    details = client.get(f"{API}/requests/{request['request_id']}").json()
    assert details["status_code"] == 503
    assert details["response_headers"]["content-type"] == "application/json"
    assert details["response_body"] == '{"sorry":true}'
    assert details["exception"]["type"] == "ValueError"


def test_an_exception_handler_that_fails_loses_no_request(app, client, last_request):
    @app.exception_handler(Exception)
    def fail(request, error):
        raise RuntimeError("the handler is broken, too")

    @app.get("/broken")
    def broken():
        raise ValueError("broken")

    client.get("/broken")

    assert last_request()["status_code"] == 500
    assert last_request()["exception"]["type"] == "ValueError"


def test_the_middleware_stack_stays_as_starlette_builds_it(app, radar):
    """OpenTelemetry does not instrument an app whose outermost middleware is another one."""
    app.add_exception_handler(Exception, sorry)

    assert type(app.build_middleware_stack()) is ServerErrorMiddleware
    assert app.exception_handlers[Exception] is sorry


@pytest.mark.parametrize("accept", ["text/html", "*/*"])
def test_the_traceback_page_of_debug_mode_has_no_secrets(app, client, last_request, accept):
    secret = "".join(["hun", "ter2"])  # so that the captured code does not contain it
    failing = FastAPI(debug=True)
    app.mount("/inner", failing)

    @failing.get("/broken")
    def broken():
        raise ValueError(f"password='{secret}'")

    page = client.get("/inner/broken", headers={"accept": accept})
    assert secret in page.text

    request = last_request()
    assert "ValueError" in request["response_body"]
    assert secret not in str(request)


def test_errors_of_a_mounted_app_are_recorded_by_both(app, client, last_request, tmp_path):
    inner = FastAPI()
    inner_radar = Radar(inner, db_path=str(tmp_path))
    inner_radar.create_tables()
    app.mount("/inner", inner)

    @inner.get("/broken")
    def broken():
        raise ValueError("broken")

    client.get("/inner/broken")

    assert last_request()["exception"]["type"] == "ValueError"
    with inner_radar.get_session() as session:
        assert session.query(CapturedRequest).one().status_code == 500
    inner_radar.storage_engine.dispose()


def test_streamed_response_reaches_the_client_and_is_recorded_whole(app, client, last_request):
    async def numbers():
        for number in range(3):
            await asyncio.sleep(0.01)
            yield f"{number} "

    @app.get("/stream")
    def stream():
        return StreamingResponse(numbers(), media_type="text/plain")

    assert client.get("/stream").text == "0 1 2 "
    assert last_request()["response_body"] == "0 1 2 "
    assert last_request()["duration_ms"] >= 30


def test_work_done_after_the_response_belongs_to_the_request(app, db_engine, client, last_request):
    def count_users():
        with db_engine.connect() as connection:
            connection.execute(text("SELECT count(*) FROM users"))

    @app.post("/signup")
    def signup(tasks: BackgroundTasks):
        tasks.add_task(count_users)

    client.post("/signup")

    request = last_request()
    assert [call["label"] for call in request["calls"]] == ["SELECT count(*) FROM users"]
    assert request["calls"][0]["start_ms"] > request["duration_ms"]


def test_exception_after_the_response_keeps_the_status_the_client_got(app, client, last_request):
    def fail():
        raise RuntimeError("too late")

    @app.post("/signup")
    def signup(tasks: BackgroundTasks):
        tasks.add_task(fail)

    client.post("/signup")

    assert last_request()["status_code"] == 200
    assert last_request()["exception"]["type"] == "RuntimeError"


def test_bodies_are_cut_or_described_instead_of_stored_whole(app, storage_engine):
    Radar(app, storage_engine=storage_engine, max_body_size=10).create_tables()
    client = TestClient(app)

    @app.get("/{kind}")
    def answer(kind: str):
        if kind == "image":
            return Response(b"\x89PNG" * 5, media_type="image/png")
        return Response("0123456789abc", media_type="text/plain")

    client.get("/long")
    client.get("/image")

    image, long = (
        client.get(f"{API}/requests/{item['request_id']}").json()["response_body"]
        for item in client.get(f"{API}/requests").json()["items"]
    )
    assert long == "0123456789... [truncated 3 bytes]"
    assert image == "[20 bytes of image/png]"


def test_office_files_are_not_text(app, client, last_request):
    office = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @app.get("/report")
    def report():
        return Response(b"PK..", media_type=office)

    client.get("/report")

    assert last_request()["response_body"] == f"[4 bytes of {office}]"


def test_secrets_in_a_path_are_removed(client, requests_seen):
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
    client.get(f"/verify/{token}")

    (request,) = requests_seen()
    assert request["path"] == f"/verify/{REDACTED}"
    for shown in ("", "/agent", "/curl"):
        assert token not in client.get(f"{API}/requests/{request['request_id']}{shown}").text


@pytest.mark.parametrize("rejected", [{"email": "ada@example.com"}, {}])
def test_a_rejected_password_is_removed(app, client, last_request, rejected):
    class Signup(BaseModel):
        email: str
        password: str = Field(min_length=12)

    @app.post("/signup")
    def signup(new: Signup):
        return new

    answer = client.post("/signup", json={**rejected, "password": "hunter2"})

    assert answer.status_code == 422 and "hunter2" in answer.text
    assert "hunter2" not in str(last_request())


def test_excluded_paths_and_the_dashboard_are_not_recorded(app, storage_engine):
    Radar(app, storage_engine=storage_engine, exclude_paths=["/health"]).create_tables()

    @app.get("/health")
    def health():
        return "ok"

    client = TestClient(app)
    for path in ("/health", "/__radar/", f"{API}/issues", "/favicon.ico"):
        client.get(path)

    assert client.get(f"{API}/requests").json()["items"] == []


@pytest.mark.parametrize("proxy_strips_prefix", [True, False])
def test_dashboard_is_not_recorded_behind_a_proxy(app, radar, proxy_strips_prefix):
    client = TestClient(app, root_path="/shop")
    prefix = "" if proxy_strips_prefix else "/shop"

    assert client.get(f"{prefix}{API}/requests").json()["items"] == []
    assert client.get(f"{prefix}{API}/requests").json()["items"] == []


@pytest.mark.parametrize("host", ["[::1", "a b", "evil.com/path?x=", ""])
def test_a_malformed_host_is_recorded_like_any_other(client, last_request, host):
    assert client.get("/", headers={"host": host}).status_code != 500

    assert last_request()["url"].startswith("http://testserver:80/")


def test_the_app_answers_when_recording_fails(client, monkeypatch, caplog):
    def fail(*_):
        raise RuntimeError("private details")

    monkeypatch.setattr("fastapi_radar.middleware.client_ip", fail)

    assert client.get("/").status_code != 500
    assert "Could not record a request: RuntimeError" in caplog.text
    assert "private details" not in caplog.text
