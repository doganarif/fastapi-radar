"""SQL queries, with the request and the line of code they belong to."""

import asyncio
from typing import List

import httpx
import pytest
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Column, ForeignKey, Integer, String, bindparam, insert, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session, declarative_base, relationship

from fastapi_radar import Radar, capture
from fastapi_radar.capture import QueryCapture
from fastapi_radar.recording import MAX_CALLS
from fastapi_radar.utils import REDACTED, signature

from .conftest import API


class Account(declarative_base()):
    __tablename__ = "accounts"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True)
    password = Column(String)
    parent_id = Column(ForeignKey("accounts.id"))
    children = relationship("Account")


ACCOUNTS = [{"email": f"{number}@example.com", "password": "t0ps3cret"} for number in range(3)]
UPSERT = sqlite_insert(Account).on_conflict_do_update(
    index_elements=["email"], set_={"password": "t0ps3cret"}
)


def test_query_is_recorded_with_its_parameters_and_source(app, db_engine, client, last_request):
    @app.get("/users/{user_id}")
    def user(user_id: int):
        with db_engine.connect() as connection:
            query = text("SELECT name FROM users WHERE id = :id")
            return connection.execute(query, {"id": user_id}).scalar()

    assert client.get("/users/1").json() == "Ada"

    (call,) = last_request()["calls"]
    assert call["kind"] == "sql"
    assert call["label"].startswith("SELECT name FROM users")
    assert call["source"].startswith("tests/test_calls.py:")
    assert call["detail"]["parameters"] == {"id": "1"}
    assert call["duration_ms"] >= 0
    assert call["error"] is None


def test_secret_parameters_are_recognized_by_name(app, db_engine, client, last_request):
    @app.post("/login")
    def login():
        with db_engine.connect() as connection:
            query = text("SELECT :name, :password_hash, :url")
            values = {"name": "Ada", "password_hash": "x9", "url": "http://a/?token=t0ps3cret"}
            connection.execute(query, values)

    client.post("/login")

    assert last_request()["calls"][0]["detail"]["parameters"] == {
        "name": "Ada",
        "password_hash": REDACTED,
        "url": f"http://a/?token={REDACTED}",
    }


def test_errors_do_not_show_parameters_without_names(app, db_engine, client, last_request):
    private = "".join(["hun", "ter2"])  # so that the captured code does not contain it

    @app.get("/broken")
    def broken():
        with db_engine.connect() as connection:
            connection.exec_driver_sql("INSERT INTO missing (password) VALUES (?)", (private,))

    client.get("/broken")

    request = last_request()
    assert "[parameters hidden]\n(Background on" in request["exception"]["message"]
    assert request["calls"][0]["detail"]["parameters"] == [REDACTED]
    assert private not in str(request)


def test_parameters_can_be_left_out(app, db_engine, storage_engine):
    private = "".join(["hun", "ter2"])
    Radar(
        app, db_engine=db_engine, storage_engine=storage_engine, capture_sql_bindings=False
    ).create_tables()

    @app.get("/broken")
    def broken():
        with db_engine.connect() as connection:
            connection.execute(text("SELECT :name FROM missing"), {"name": private})

    @app.exception_handler(Exception)
    def explain(request, error):
        return PlainTextResponse(str(error), status_code=500)

    client = TestClient(app, raise_server_exceptions=False)
    assert private in client.get("/broken").text

    request_id = client.get(f"{API}/requests").json()["items"][0]["request_id"]
    details = client.get(f"{API}/requests/{request_id}")
    assert details.json()["exception"]["type"] == "OperationalError"
    assert "[parameters hidden]" in details.json()["response_body"]
    assert private not in details.text


def test_failed_query_is_recorded(app, db_engine, client, last_request):
    @app.get("/broken")
    def broken():
        with db_engine.connect() as connection, pytest.raises(OperationalError):
            connection.execute(text("SELECT * FROM missing"))

    client.get("/broken")

    (call,) = last_request()["calls"]
    assert call["error"] == "OperationalError"


def test_executemany_is_one_call(app, db_engine, client, last_request):
    @app.post("/import")
    def import_users():
        with db_engine.begin() as connection:
            connection.execute(
                text("INSERT INTO users (name) VALUES (:name)"), [{"name": "a"}, {"name": "b"}]
            )

    client.post("/import")

    (call,) = last_request()["calls"]
    assert call["detail"]["parameter_sets"] == 2
    assert call["detail"]["rows"] == 2


@pytest.mark.parametrize(
    "add_accounts",
    [
        lambda session: session.add_all([Account(**account) for account in ACCOUNTS]),
        lambda session: session.execute(insert(Account), ACCOUNTS),
        lambda session: session.scalars(insert(Account).returning(Account.id), ACCOUNTS).all(),
        lambda session: session.scalars(UPSERT.returning(Account.id), ACCOUNTS).all(),
        lambda session: [session.execute(UPSERT, [account]) for account in ACCOUNTS],
    ],
)
def test_every_way_to_insert_rows_works_and_hides_secrets(
    app, db_engine, client, last_request, add_accounts
):
    Account.metadata.create_all(db_engine)

    @app.post("/import")
    def import_accounts():
        with Session(db_engine) as session:
            add_accounts(session)
            session.commit()

    assert client.post("/import").status_code == 200

    request = client.get(f"{API}/requests/{last_request()['request_id']}")
    assert request.json()["calls"]
    assert "t0ps3cret" not in request.text
    with Session(db_engine) as session:
        assert session.query(Account).count() == 3


def test_the_query_runs_when_recording_fails(app, db_engine, client, monkeypatch, caplog):
    @app.get("/users")
    def users():
        with db_engine.connect() as connection:
            return connection.execute(text("SELECT :one"), {"one": 1}).scalar()

    monkeypatch.setattr(capture, "describe_parameters", lambda *_: 1 / 0)

    assert client.get("/users").json() == 1
    assert "Could not record a request: ZeroDivisionError" in caplog.text


def test_what_started_the_server_is_not_the_source_of_a_query(app, db_engine, last_request):
    """FastAPI may load relations for the response, after the endpoint has returned."""
    Account.metadata.create_all(db_engine)
    session = Session(db_engine)
    session.add(Account(id=1))
    session.commit()

    class Family(BaseModel):
        model_config = ConfigDict(from_attributes=True)
        children: List[int]

    @app.get("/family", response_model=Family)
    async def family():
        return session.get(Account, 1)

    async def serve():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app)) as browser:
            return await browser.get("http://test/family")

    assert asyncio.run(serve()).json() == {"children": []}

    account, children = last_request()["calls"]
    assert account["source"].startswith("tests/test_calls.py:")
    assert children["source"] is None


def test_async_queries_know_the_line_that_awaited_them(app, client, last_request, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/app.db")
    QueryCapture().register(engine)

    async def run_query():
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    @app.get("/async")
    async def endpoint():
        await run_query()

    client.get("/async")

    (call,) = last_request()["calls"]
    line = int(call["source"].rpartition(":")[2])
    assert call["source"].startswith("tests/test_calls.py:")
    assert run_query.__code__.co_firstlineno < line <= run_query.__code__.co_firstlineno + 2


def test_queries_outside_of_requests_are_ignored(db_engine, radar, client):
    with db_engine.connect() as connection:
        connection.execute(text("SELECT 1"))

    assert client.get(f"{API}/calls").json() == []


def test_radars_own_queries_are_ignored_on_a_shared_engine(app, db_engine):
    Radar(app, db_engine=db_engine, storage_engine=db_engine).create_tables()

    @app.get("/hello")
    def hello():
        return "hello"

    client = TestClient(app)
    client.get("/hello")

    assert client.get(f"{API}/requests").json()["items"][0]["calls"] == 0


def test_a_request_cannot_record_endless_calls(app, db_engine, client, last_request):
    @app.get("/many")
    def many():
        with db_engine.connect() as connection:
            for _ in range(MAX_CALLS + 5):
                connection.execute(text("SELECT 1"))

    client.get("/many")

    assert len(last_request()["calls"]) == MAX_CALLS


def test_signature_ignores_values_but_not_structure():
    def sql(query):
        return signature("sql", query)

    assert sql("SELECT * FROM t WHERE id = 1") == sql("SELECT *\n  FROM t WHERE id = 27")
    assert sql("SELECT * FROM t WHERE a = 'it''s'") == sql("SELECT * FROM t WHERE a = %(a_1)s")
    assert sql("SELECT * FROM t WHERE id IN (?, ?)") == sql("SELECT * FROM t WHERE id IN (?, ?, ?)")
    assert sql("INSERT INTO t VALUES (?, ?)") == sql("INSERT INTO t VALUES ($1, $2), ($3, $4)")
    assert sql("SELECT * FROM t WHERE id = 1") != sql("SELECT * FROM u WHERE id = 1")
    assert signature("http", "GET api/users/12") == signature("http", "GET api/users/13")
    assert signature("http", "GET api/users/12") != signature("http", "GET api/users/me")


def test_expanding_parameters_share_a_signature(app, db_engine, client):
    query = text("SELECT * FROM users WHERE id IN :ids").bindparams(
        bindparam("ids", expanding=True)
    )

    @app.get("/users")
    def users(count: int):
        with db_engine.connect() as connection:
            connection.execute(query, {"ids": list(range(count))})

    client.get("/users?count=2")
    client.get("/users?count=9")

    (group,) = client.get(f"{API}/calls").json()
    assert group["count"] == 2
