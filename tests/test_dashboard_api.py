"""The JSON API that the dashboard reads."""

import logging

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import text

from fastapi_radar import Radar, track_background_task

from .conftest import API


@pytest.fixture
def shop(app, db_engine, client):
    """An app with one good, one slow-by-repetition and one broken endpoint."""

    @app.get("/users/{user_id}")
    def user(user_id: int):
        return user_id

    @app.get("/orders")
    def orders():
        with db_engine.connect() as connection:
            for user_id in range(6):
                connection.execute(text("SELECT * FROM users WHERE id = :id"), {"id": user_id})

    @app.post("/checkout")
    def checkout():
        raise ValueError("empty cart")

    client.get("/users/1")
    client.get("/orders")
    client.post("/checkout")
    client.get("/missing")
    return client


@pytest.mark.parametrize(
    "filter, paths",
    [
        ("", ["/missing", "/checkout", "/orders", "/users/1"]),
        ("orders", ["/orders"]),
        ("path:/users", ["/users/1"]),
        ("route:/users/{user_id}", ["/users/1"]),
        ("route:none", ["/missing"]),
        ("status:404", ["/missing"]),
        ("status:4xx", ["/missing"]),
        ("status:5", ["/checkout"]),
        ("method:post", ["/checkout"]),
        ("has:error", ["/checkout"]),
        ("has:sql", ["/orders"]),
        ("has:repeat", ["/orders"]),
        ("has:llm", []),
        ("slower:60s", []),
        ("slower:0.001ms has:sql", ["/orders"]),
        ("-status:404 -/checkout", ["/orders", "/users/1"]),
        ("-route:/orders -trace:x", ["/missing", "/checkout", "/users/1"]),
        ("-has:sql", ["/missing", "/checkout", "/users/1"]),
        ("status:", ["/missing", "/checkout", "/orders", "/users/1"]),
        ("100%_", []),
    ],
)
def test_filter(shop, requests_seen, filter, paths):
    assert [request["path"] for request in requests_seen(filter)] == paths


@pytest.mark.parametrize(
    "filter, reason",
    [
        ("color:red", "There is no filter 'color:'."),
        ("has:luck", "There is no filter 'has:luck'."),
        ("status:999", "Use a code such as 404"),
        ("status:4x4", "Use a code such as 404"),
        ("slower:x", "Use 200ms or 1.5s"),
    ],
)
def test_wrong_filter_says_what_to_change(client, filter, reason):
    response = client.get(f"{API}/requests", params={"filter": filter})

    assert response.status_code == 400
    assert reason in response.json()["detail"]


def test_list_shows_where_the_time_went(shop, requests_seen):
    checkout, orders = requests_seen("has:error")[0], requests_seen("has:repeat")[0]

    assert checkout["exception"] == "ValueError"
    assert orders["calls"] == 6
    assert orders["repeats"] == 6
    assert {kind for kind, start, duration in orders["strip"]} == {"sql"}
    assert all(start <= orders["duration_ms"] for kind, start, duration in orders["strip"])


def test_paging_and_live_updates(shop, client, requests_seen):
    first_page = client.get(f"{API}/requests?limit=3").json()
    assert first_page["has_more"] is True

    last_id, newest_id = first_page["items"][-1]["id"], first_page["items"][0]["id"]
    assert [r["path"] for r in requests_seen(before_id=last_id)] == ["/users/1"]
    assert requests_seen(after_id=newest_id) == []
    client.get("/users/9")
    assert [r["path"] for r in requests_seen(after_id=newest_id)] == ["/users/9"]


def test_issues_are_grouped_by_cause(shop, client):
    client.post("/checkout")

    issues = {issue["kind"]: issue for issue in client.get(f"{API}/issues").json()}

    assert issues.keys() == {"exception", "repeated_call"}
    assert issues["exception"]["title"] == "ValueError"
    assert issues["exception"]["message"] == "empty cart"
    assert issues["exception"]["count"] == 2
    assert issues["exception"]["endpoints"] == ["POST /checkout"]
    assert len(issues["exception"]["requests"]) == 2
    assert issues["repeated_call"]["worst"] == 6
    assert issues["repeated_call"]["count"] == 1
    assert client.get(f"{API}/overview").json() == {"requests": 5, "issues": 2, "tasks": 0}


def test_slow_queries_are_issues(app, db_engine, storage_engine):
    Radar(
        app, db_engine=db_engine, storage_engine=storage_engine, slow_query_threshold=0
    ).create_tables()

    @app.get("/users")
    def users():
        with db_engine.connect() as connection:
            connection.execute(text("SELECT * FROM users"))

    client = TestClient(app)
    client.get("/users")

    (issue,) = client.get(f"{API}/issues").json()
    assert (issue["kind"], issue["title"]) == ("slow_query", "SELECT * FROM users")
    assert client.get(f"{API}/calls").json()[0]["slow"] is True


def test_endpoints(shop, client):
    client.get("/users/2")

    endpoints = {(e["method"], e["route"]): e for e in client.get(f"{API}/endpoints").json()}

    users = endpoints["GET", "/users/{user_id}"]
    assert users["count"] == 2
    assert 0 < users["p50_ms"] <= users["p95_ms"] <= users["max_ms"]
    assert endpoints["POST", "/checkout"]["errors"] == 1
    assert endpoints["GET", "/orders"]["spent_ms"].keys() == {"sql"}
    assert endpoints["GET", None]["count"] == 1


def test_calls_and_where_they_come_from(shop, client, requests_seen):
    (group,) = client.get(f"{API}/calls?kind=sql").json()
    assert (group["count"], group["requests"], group["repeats"]) == (6, 1, 6)

    detail = client.get(f"{API}/calls/{group['signature']}").json()
    assert detail["count"] == 6
    assert detail["sources"][0]["count"] == 6
    assert [request["path"] for request in detail["requests"]] == ["/orders"]
    assert [r["path"] for r in requests_seen(f"call:{group['signature']}")] == ["/orders"]


def test_logs(radar, client):
    logger = logging.getLogger("shop.orders")
    handler = radar.attach_logger(logger)
    try:
        logger.info("order 1 paid")
        logger.error("order 2 failed 100%")
    finally:
        logger.removeHandler(handler)

    def messages(**params):
        return [log["message"] for log in client.get(f"{API}/logs", params=params).json()["items"]]

    assert messages() == ["order 2 failed 100%", "order 1 paid"]
    assert messages(level="WARNING") == ["order 2 failed 100%"]
    assert messages(search="ORDER 1") == ["order 1 paid"]
    assert messages(search="%") == ["order 2 failed 100%"]
    assert client.get(f"{API}/logs?level=LOUD").status_code == 422


def test_tasks(app, radar, client):
    @track_background_task(radar.get_session)
    def send_receipt():
        raise RuntimeError("no printer")

    @track_background_task(radar.get_session)
    async def count_stock():
        return 3

    @app.post("/checkout")
    def checkout(tasks: BackgroundTasks):
        tasks.add_task(count_stock)
        tasks.add_task(send_receipt)

    client.post("/checkout")

    receipt, stock = client.get(f"{API}/tasks").json()
    assert (receipt["name"], receipt["status"]) == ("send_receipt", "failed")
    assert receipt["error"] == "no printer"
    assert (stock["name"], stock["status"]) == ("count_stock", "completed")
    request_id = client.get(f"{API}/requests").json()["items"][0]["request_id"]
    assert receipt["request_id"] == stock["request_id"] == request_id


def test_unknown_ids_are_not_found(client):
    for path in ("requests/x", "requests/x/agent", "requests/x/curl", "calls/x"):
        assert client.get(f"{API}/{path}").status_code == 404
    assert client.post(f"{API}/requests/x/replay").status_code == 404


def test_clear(shop, client):
    assert client.delete(f"{API}/clear").json() == {"deleted": 4}
    assert client.get(f"{API}/overview").json() == {"requests": 0, "issues": 0, "tasks": 0}
