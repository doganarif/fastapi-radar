"""Regression tests for the dashboard file handler, replay and cURL export."""

import shlex
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import fastapi_radar
from fastapi_radar import Radar

PACKAGE_DIR = Path(fastapi_radar.__file__).parent


@pytest.fixture
def client(storage_engine):
    app = FastAPI()
    radar = Radar(app, storage_engine=storage_engine)
    radar.create_tables()

    @app.get("/echo")
    async def echo(request: Request, value: str = ""):
        return {"served_by": "app", "value": value, "client": request.client.host}

    @app.get("/broken")
    async def broken():
        raise ValueError("broken")

    return TestClient(app, raise_server_exceptions=False)


def captured_request_id(client: TestClient) -> str:
    return client.get("/__radar/api/requests").json()[0]["request_id"]


def test_dashboard_serves_no_file_outside_dist(client):
    outside = PACKAGE_DIR / "traversal_probe.js"
    outside.write_text("leaked", encoding="utf-8")
    try:
        for path in ("..%2ftraversal_probe.js", "..%2f..%2ftraversal_probe.js", str(outside)):
            response = client.get(f"/__radar/{path}")
            assert "leaked" not in response.text
            assert response.status_code == 404
    finally:
        outside.unlink()


def test_dashboard_still_serves_its_own_assets(client):
    asset = next((PACKAGE_DIR / "dashboard" / "dist" / "assets").glob("*.js"))

    response = client.get(f"/__radar/assets/{asset.name}")

    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]


def test_replay_never_leaves_the_app(client):
    client.get("/echo?value=1", headers={"host": "169.254.169.254"})

    replay = client.post(f"/__radar/api/requests/{captured_request_id(client)}/replay")

    assert replay.status_code == 200
    assert replay.json()["status_code"] == 200
    assert '"served_by":"app"' in replay.json()["body"]
    assert '"value":"1"' in replay.json()["body"]


def test_replay_reports_an_endpoint_that_raises(client):
    client.get("/broken")

    replay = client.post(f"/__radar/api/requests/{captured_request_id(client)}/replay")

    assert replay.status_code == 200
    assert replay.json()["status_code"] == 500


def test_replay_keeps_the_callers_address(client):
    client.get("/echo")

    replay = client.post(f"/__radar/api/requests/{captured_request_id(client)}/replay")

    assert '"client":"testclient"' in replay.json()["body"]


def test_curl_export_never_reads_a_file(client):
    client.request("GET", "/echo", content="@/etc/passwd")

    curl = client.get(f"/__radar/api/requests/{captured_request_id(client)}/curl").json()["curl"]

    arguments = shlex.split(curl)
    assert arguments[arguments.index("@/etc/passwd") - 1] == "--data-raw"


def test_curl_export_quotes_client_input(client):
    injected = "x'; touch /tmp/pwned; echo '"
    client.request("GET", "/echo", headers={"x-note": injected}, content=injected)

    curl = client.get(f"/__radar/api/requests/{captured_request_id(client)}/curl").json()["curl"]

    arguments = shlex.split(curl)
    assert f"x-note: {injected}" in arguments
    assert injected in arguments
    assert "touch" not in arguments
