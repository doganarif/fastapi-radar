"""The MCP endpoint, in the stateless protocol and in the handshake of older clients."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_radar import Radar
from fastapi_radar.mcp import STATELESS_VERSION, TOOLS

URL = "/__radar/mcp"
META = {
    "io.modelcontextprotocol/protocolVersion": STATELESS_VERSION,
    "io.modelcontextprotocol/clientCapabilities": {},
}


def message(method, params=None, **extra):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}, **extra}


@pytest.fixture
def call(client):
    """Call a method the way a current client does."""

    def send(method, headers=None, **params):
        standard = {"mcp-protocol-version": STATELESS_VERSION, "mcp-method": method}
        if "name" in params:
            standard["mcp-name"] = params["name"]
        return client.post(
            URL, json=message(method, {"_meta": META, **params}), headers=standard | (headers or {})
        )

    return send


@pytest.fixture
def tool(call):
    """Run a tool and return its text and whether it failed."""

    def run(name, **arguments):
        result = call("tools/call", name=name, arguments=arguments).json()["result"]
        return result["content"][0]["text"], result["isError"]

    return run


def test_discover(call):
    result = call("server/discover").json()["result"]

    assert result["resultType"] == "complete"
    assert result["supportedVersions"][0] == STATELESS_VERSION
    assert result["capabilities"] == {"tools": {}}
    assert result.keys() >= {"ttlMs", "cacheScope", "instructions"}


def test_every_tool_is_listed_and_read_only(call):
    result = call("tools/list").json()["result"]

    assert [tool["name"] for tool in result["tools"]] == [tool["name"] for tool in TOOLS]
    assert all(tool["annotations"]["readOnlyHint"] for tool in result["tools"])
    assert result.keys() >= {"resultType", "ttlMs", "cacheScope"}


def test_an_agent_finds_and_reads_a_failure(app, client, tool):
    @app.post("/checkout")
    def checkout():
        raise ValueError("empty cart")

    client.post("/checkout")

    issues = json.loads(tool("list_issues")[0])
    report, failed = tool("get_request", request_id=issues[0]["requests"][0])
    assert not failed
    assert "ValueError: empty cart" in report


def test_list_tools_answer_with_json(app, client, tool):
    @app.get("/hello")
    def hello():
        return "hello"

    client.get("/hello")

    (request,) = json.loads(tool("list_requests", filter="status:200", limit=5)[0])
    assert request["path"] == "/hello"
    assert json.loads(tool("list_endpoints")[0])[0]["route"] == "/hello"
    assert json.loads(tool("list_calls", kind="sql")[0]) == []
    assert json.loads(tool("search_logs", level="ERROR", search="x")[0]) == []


@pytest.mark.parametrize(
    "name, arguments, hint",
    [
        ("get_request", {}, "request_id is required"),
        ("get_request", {"request_id": 5}, "type string"),
        ("get_request", {"request_id": "x"}, "no request with this ID"),
        ("list_requests", {"limit": 0}, "from 1 to 200"),
        ("list_requests", {"limit": True}, "type integer"),
        ("list_requests", {"color": "red"}, "no argument 'color'"),
        ("list_requests", {"filter": "color:red"}, "no filter 'color:'"),
        ("list_calls", {"kind": "ftp"}, "sql, http, llm"),
    ],
)
def test_wrong_arguments_are_explained_to_the_agent(tool, name, arguments, hint):
    text, failed = tool(name, **arguments)

    assert failed
    assert hint in text


@pytest.mark.parametrize("version", ["2025-11-25", "2025-06-18", "2025-03-26"])
def test_older_clients_shake_hands(client, version):
    hello = message(
        "initialize", {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "x"}}
    )
    result = client.post(URL, json=hello).json()["result"]
    assert result["protocolVersion"] == version
    assert result["serverInfo"]["name"] == "fastapi-radar"

    ready = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    response = client.post(URL, json=ready)
    assert (response.status_code, response.content) == (202, b"")

    headers = {"mcp-protocol-version": version}
    listed = client.post(URL, json=message("tools/list"), headers=headers).json()["result"]
    assert listed.keys() == {"tools"}


@pytest.mark.parametrize(
    "headers, status, code",
    [
        ({"mcp-protocol-version": "2099-01-01"}, 400, -32022),
        ({"mcp-protocol-version": "2025-06-18"}, 200, None),
        ({"mcp-method": "tools/list"}, 400, -32020),
        ({"mcp-name": "list_requests"}, 400, -32020),
        ({"origin": "http://evil.example"}, 403, -32600),
        ({"origin": "http://testserver"}, 403, -32600),
        ({"content-type": "text/plain"}, 415, -32600),
    ],
)
def test_headers_are_checked(call, headers, status, code):
    response = call("tools/call", name="list_issues", headers=headers)

    assert response.status_code == status
    assert response.json().get("error", {}).get("code") == code


def test_protocol_errors(client, call):
    unknown = call("resources/list")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, -32601)
    assert call("tools/call", name="drop_tables").json()["error"]["code"] == -32602
    for body, code in (
        ("{", -32700),
        ("[]", -32600),
        ('{"id": 1, "method": "x", "params": 1}', -32602),
        ('{"id": 1, "method": "x", "params": {"_meta": [1]}}', -32602),
    ):
        response = client.post(URL, content=body, headers={"content-type": "application/json"})
        assert (response.status_code, response.json()["error"]["code"]) == (400, code)
    headers = {"mcp-protocol-version": STATELESS_VERSION, "mcp-method": "tools/list"}
    no_capabilities = {"_meta": {"io.modelcontextprotocol/protocolVersion": STATELESS_VERSION}}
    response = client.post(URL, json=message("tools/list", no_capabilities), headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (400, -32602)


def test_there_is_no_stream_or_session(client):
    for method in ("GET", "DELETE"):
        response = client.request(method, URL)
        assert (response.status_code, response.headers["allow"]) == (405, "POST")


def test_can_be_turned_off(storage_engine):
    app = FastAPI()
    Radar(app, storage_engine=storage_engine, enable_mcp=False).create_tables()

    assert TestClient(app).post(URL, json=message("tools/list")).status_code == 405
