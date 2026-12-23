"""Regression tests for the dashboard file handler, replay and cURL export."""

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


def test_dashboard_serves_no_file_outside_dist(client):
    outside = PACKAGE_DIR / "traversal_probe.js"
    outside.write_text("leaked", encoding="utf-8")
    try:
        for path in (
            "..%2f..%2ftraversal_probe.js",
            "assets/..%2f..%2f..%2ftraversal_probe.js",
            str(outside),
        ):
            response = client.get(f"/__radar/{path}")
            assert "leaked" not in response.text
            assert response.status_code == 404
    finally:
        outside.unlink()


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


@pytest.mark.parametrize(
    "own, sent", [({"authorization": "Bearer mine"}, '"Bearer mine"'), ({}, "null")]
)
def test_replay_uses_the_callers_credentials_not_the_redacted_ones(client, replay_last, own, sent):
    client.get("/echo", headers={"authorization": "Bearer original"})

    assert f'"caller":{sent}' in replay_last(headers=own)["response_body"]


def test_replay_reports_an_endpoint_that_raises(app, client, replay_last):
    @app.get("/broken")
    def broken():
        raise ValueError("broken")

    client.get("/broken")

    assert replay_last()["exception"]["type"] == "ValueError"


def test_replay_of_a_stream_ends(app, client, replay_last):
    @app.get("/stream")
    def stream():
        return StreamingResponse(iter(["a", "b"]))

    client.get("/stream")

    assert replay_last()["status_code"] == 200


def test_a_request_that_was_cut_is_not_replayed(client, requests_seen):
    client.post("/echo", content="x" * 20000)

    response = client.post(f"{API}/requests/{requests_seen()[0]['request_id']}/replay")

    assert response.status_code == 409
    assert "not stored in full" in response.json()["detail"]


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
