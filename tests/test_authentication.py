"""auth_dependency guards everything Radar serves, and nothing else."""

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.testclient import TestClient

from fastapi_radar import Radar

from .conftest import API

TOKEN = {"Authorization": "Bearer radar-token"}


def verify_token(credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer())):
    if credentials.credentials != "radar-token":
        raise HTTPException(status_code=401)


@pytest.fixture
def client(storage_engine):
    app = FastAPI()
    Radar(app, storage_engine=storage_engine, auth_dependency=verify_token).create_tables()

    @app.get("/public")
    def public():
        return "public"

    return TestClient(app)


ENDPOINTS = [
    ("GET", "/__radar/"),
    ("GET", "/__radar/requests/1"),
    *(
        ("GET", f"{API}/{path}")
        for path in (
            "overview requests requests/1 requests/1/agent requests/1/curl issues endpoints "
            "calls calls/1 logs tasks health"
        ).split()
    ),
    ("POST", f"{API}/requests/1/replay"),
    ("DELETE", f"{API}/clear"),
    ("POST", "/__radar/mcp"),
]


@pytest.mark.parametrize("method, path", ENDPOINTS)
def test_radar_needs_the_token(client, method, path):
    assert client.request(method, path).status_code in (401, 403)  # 401 since FastAPI 0.122
    wrong = client.request(method, path, headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401
    assert client.request(method, path, headers=TOKEN).status_code not in (401, 403)


def test_the_list_above_is_complete(client):
    served = {
        (method.upper(), path)
        for path, methods in client.app.openapi()["paths"].items()
        if path.startswith("/__radar")
        for method in methods
    }

    assert len(served) == len([path for _, path in ENDPOINTS if path.startswith(API)]) + 1


def test_the_app_stays_open(client):
    assert client.get("/public").status_code == 200
