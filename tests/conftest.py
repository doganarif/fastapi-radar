"""Shared fixtures: an app that Radar watches, with DuckDB storage like most users have."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from fastapi_radar import Radar
from fastapi_radar.storage import create_duckdb_engine

API = "/__radar/api"


@pytest.fixture
def storage_engine():
    engine = create_duckdb_engine("duckdb:///:memory:")
    yield engine
    engine.dispose()


@pytest.fixture
def db_engine():
    """The app's own database, with three users in it."""
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)"))
        connection.execute(text("INSERT INTO users (name) VALUES ('Ada'), ('Grace'), ('Zoë')"))
    yield engine
    engine.dispose()


@pytest.fixture
def app():
    return FastAPI()


@pytest.fixture
def radar(app, db_engine, storage_engine):
    radar = Radar(app, db_engine=db_engine, storage_engine=storage_engine)
    radar.create_tables()
    return radar


@pytest.fixture
def client(radar):
    return TestClient(radar.app, raise_server_exceptions=False)


@pytest.fixture
def requests_seen(client):
    """List the captured requests, optionally filtered."""

    def list_requests(filter: str = "", **params):
        response = client.get(f"{API}/requests", params={"filter": filter, **params})
        assert response.status_code == 200, response.text
        return response.json()["items"]

    return list_requests


@pytest.fixture
def last_request(client, requests_seen):
    """Everything captured about the newest request."""

    def get_last_request():
        return client.get(f"{API}/requests/{requests_seen()[0]['request_id']}").json()

    return get_last_request
