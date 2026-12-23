"""Regression tests for the dashboard file handler, replay and cURL export."""

import asyncio
import shlex
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse

import fastapi_radar

from .conftest import API

PACKAGE_DIR = Path(fastapi_radar.__file__).parent


@pytest.fixture(autouse=True)
def echo(app):
    @app.api_route("/echo", methods=["GET", "POST"])
    async def echo(request: Request):
        body = (await request.body()).decode()
        return {
            "value": request.query_params.get("value"),
            "body": body,
            "client": request.client.host,
            "caller": request.headers.get("authorization"),
        }


@pytest.fixture
def replay_last(client, requests_seen, last_request):
    """Replay the newest request and return what the app answered."""

    def replay(headers=None):
        request_id = requests_seen()[0]["request_id"]
        response = client.post(f"{API}/requests/{request_id}/replay", headers=headers)
        assert response.status_code == 200, response.text
        assert last_request()["request_id"] == response.json()["request_id"] != request_id
        return last_request()

    return replay


@pytest.fixture
def curl(client, requests_seen):
    def export():
        url = f"{API}/requests/{requests_seen()[0]['request_id']}/curl"
        return shlex.split(client.get(url).json()["curl"])

    return export


@pytest.mark.parametrize(
    "path",
    ["..%2f..%2fradar.py", "assets/..%2f..%2f..%2fradar.py", str(PACKAGE_DIR / "radar.py")],
)
def test_dashboard_serves_no_file_outside_dist(client, path):
    response = client.get(f"/__radar/{path}")

    assert response.status_code == 404
    assert "class Radar" not in response.text


def test_dashboard_serves_its_assets_and_pages(client):
    asset = next((PACKAGE_DIR / "dashboard" / "dist" / "assets").glob("*.js"))

    script = client.get(f"/__radar/assets/{asset.name}")
    page = client.get("/__radar/requests/some-id")

    assert "javascript" in script.headers["content-type"]
    assert '<base href="/__radar/">' in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/__radar/assets/missing.js").status_code == 404


def test_replay_never_leaves_the_app(client, replay_last):
    client.get("/echo?value=1", headers={"host": "169.254.169.254"})

    replayed = replay_last()

    assert replayed["status_code"] == 200
    assert '"value":"1"' in replayed["response_body"]


def test_replay_sends_the_body_and_the_callers_address(client, replay_last):
    client.post("/echo", json={"name": "Zoë"})

    replayed = replay_last()

    assert "Zoë" in replayed["body"]
    assert '"client":"testclient"' in replayed["response_body"]


def test_replay_carries_no_credentials(client, replay_last):
    """An admin who replays a stranger's request must not lend it their login."""
    client.get("/echo", headers={"authorization": "Bearer original", "cookie": "session=1"})

    mine = {"authorization": "Bearer admin", "cookie": "session=admin"}
    assert '"caller":null' in replay_last(headers=mine)["response_body"]


def test_replay_takes_the_same_path(app, client, replay_last):
    @app.get("/files/{name:path}")
    def file(name: str):
        return {"served": name}

    # The test client decodes paths twice, so this arrives as a%2e?b c.
    client.get("/files/a%25252e%3Fb%20c?x=1")

    replayed = replay_last()
    assert '"served":"a%2e?b c"' in replayed["response_body"]
    assert replayed["query_params"] == {"x": "1"}


def test_replay_reports_an_endpoint_that_raises(app, client, replay_last):
    @app.get("/broken")
    def broken():
        raise ValueError("broken")

    client.get("/broken")

    assert replay_last()["exception"]["type"] == "ValueError"


def test_replay_of_a_slow_endpoint_is_given_up(app, client, requests_seen, monkeypatch):
    @app.get("/slow")
    async def slow():
        await asyncio.sleep(1)

    @app.get("/impatient")
    async def impatient():
        raise asyncio.TimeoutError

    client.get("/slow")
    client.get("/impatient")
    monkeypatch.setattr("fastapi_radar.replay.REPLAY_TIMEOUT_SECONDS", 0.2)

    timeout_in_app, timeout_of_replay = [
        client.post(f"{API}/requests/{request['request_id']}/replay") for request in requests_seen()
    ]
    assert timeout_in_app.json()["status_code"] == 500
    assert timeout_of_replay.status_code == 504


def test_replay_of_a_stream_ends(app, client, replay_last):
    @app.get("/stream")
    def stream():
        return StreamingResponse(iter(["a", "b"]))

    client.get("/stream")

    assert replay_last()["status_code"] == 200


@pytest.mark.parametrize(
    "url, content, reason",
    [
        ("/echo", "x" * 20000, "not stored in full"),
        ("/echo", '{"password": "hunter2"}', "Secrets were removed"),
        ("/echo?token=abc", "", "Secrets were removed"),
        ("/echo/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln", "", "Secrets were removed"),
    ],
)
def test_a_request_that_is_not_complete_is_not_replayed(
    client, requests_seen, url, content, reason
):
    client.post(url, content=content)

    response = client.post(f"{API}/requests/{requests_seen()[0]['request_id']}/replay")

    assert response.status_code == 409
    assert reason in response.json()["detail"]


def test_curl_export_never_reads_a_file(client, curl):
    client.post("/echo", content="@/etc/passwd")

    arguments = curl()
    assert arguments[arguments.index("@/etc/passwd") - 1] == "--data-raw"


def test_curl_export_quotes_client_input(client, curl):
    injected = "x'; touch /tmp/pwned; echo '"
    client.post("/echo", headers={"x-note": injected}, content=injected)

    arguments = curl()
    assert f"x-note: {injected}" in arguments
    assert injected in arguments
    assert "touch" not in arguments
