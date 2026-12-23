"""HTTP and model calls the app makes while it serves a request."""

import gzip
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from fastapi_radar.utils import REDACTED

from .conftest import API

OPENAI = "https://api.openai.com/v1"
EVENT_STREAM = {"content-type": "text/event-stream"}


@pytest.fixture(params=["httpx", "httpx2"])
def httpx(request):
    return pytest.importorskip(request.param)


@pytest.fixture
def answer(app, httpx, client, last_request):
    """Let the app make one call that is answered as given, and return what was recorded."""

    def run(url, *, stream=False, status=200, request=None, **response):
        transport = httpx.MockTransport(lambda _: httpx.Response(status, **response))

        @app.post("/call")
        async def call():
            async with httpx.AsyncClient(transport=transport) as http:
                if not stream:
                    return (await http.post(url, json=request)).text
                async with http.stream("POST", url, json=request) as streamed:
                    return "".join([text async for text in streamed.aiter_text()])

        body = client.post("/call").json()
        (recorded,) = last_request()["calls"]
        return body, recorded

    return run


def events(*payloads):
    lines = [f"data: {json.dumps(payload)}\r\n\r\n" for payload in payloads]
    return "".join([*lines, "data: [DONE]\r\n\r\n"]).encode()


def test_http_call_without_its_secrets(answer):
    _, call = answer("https://me:pass@api.example.com/users/7?api_key=abc&page=2", status=404)

    assert call["kind"] == "http"
    assert call["label"] == "POST api.example.com/users/7"
    assert call["error"] == "HTTP 404"
    assert call["source"].startswith("tests/test_outgoing.py:")
    assert "pass" not in call["detail"]["url"] and "abc" not in call["detail"]["url"]
    assert "page=2" in call["detail"]["url"]


def test_secrets_in_the_path_are_removed(answer):
    _, call = answer("https://id.example.com/introspect/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOjF9.c2ln")

    assert call["label"] == f"POST id.example.com/introspect/{REDACTED}"


def test_connection_error_is_recorded_and_raised(app, httpx, client, last_request):
    def refuse(request):
        raise httpx.ConnectError("refused")

    @app.get("/call")
    def call():
        with httpx.Client(transport=httpx.MockTransport(refuse)) as http:
            with pytest.raises(httpx.ConnectError):
                http.get("https://api.example.com/")

    assert client.get("/call").status_code == 200
    assert last_request()["calls"][0]["error"] == "ConnectError"


@pytest.mark.parametrize(
    "path, request_body, response, expected",
    [
        (
            f"{OPENAI}/chat/completions",
            {"model": "gpt-5"},
            {"usage": {"prompt_tokens": 12, "completion_tokens": 5}},
            ("gpt-5", 12, 5),
        ),
        (
            f"{OPENAI}/embeddings",
            {"model": "text-embedding-3"},
            {"usage": {"prompt_tokens": 8, "total_tokens": 8}},
            ("text-embedding-3", 8, None),
        ),
        (
            "https://api.anthropic.com/v1/messages",
            {"model": "claude-opus-5-6"},
            {"usage": {"input_tokens": 3, "cache_read_input_tokens": 100, "output_tokens": 9}},
            ("claude-opus-5-6", 103, 9),
        ),
        (
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3:generateContent",
            {},
            {
                "usageMetadata": {
                    "promptTokenCount": 4,
                    "candidatesTokenCount": 2,
                    "thoughtsTokenCount": 6,
                }
            },
            ("gemini-3", 4, 8),
        ),
    ],
)
def test_model_calls_have_model_and_tokens(answer, path, request_body, response, expected):
    _, call = answer(path, request=request_body, json=response)

    detail = call["detail"]
    assert call["kind"] == "llm"
    assert (detail["model"], detail.get("tokens_in"), detail.get("tokens_out")) == expected


@pytest.mark.parametrize(
    "path, stream, expected",
    [
        (
            f"{OPENAI}/chat/completions",
            events(
                {"choices": [{"delta": {"content": "Hi"}}], "usage": None},
                {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5}},
            ),
            (12, 5),
        ),
        (
            f"{OPENAI}/responses",
            events(
                {"type": "response.output_text.delta", "delta": "Hi"},
                {
                    "type": "response.completed",
                    "response": {"usage": {"input_tokens": 7, "output_tokens": 4}},
                },
            ),
            (7, 4),
        ),
        (
            "https://api.anthropic.com/v1/messages",
            events(
                {
                    "type": "message_start",
                    "message": {"usage": {"input_tokens": 20, "output_tokens": 1}},
                },
                {"type": "message_delta", "usage": {"output_tokens": 15}},
            ),
            (20, 15),
        ),
    ],
)
@pytest.mark.parametrize("compressed", [False, True])
def test_streamed_model_calls(answer, path, stream, expected, compressed):
    headers = {**EVENT_STREAM, **({"content-encoding": "gzip"} if compressed else {})}
    content = gzip.compress(stream) if compressed else stream

    async def arriving():
        for start in range(0, len(content), 7):
            yield content[start : start + 7]

    body, call = answer(
        path, stream=True, request={"model": "m"}, content=arriving(), headers=headers
    )

    assert body.encode() == stream  # the app got every byte
    assert (call["detail"]["tokens_in"], call["detail"]["tokens_out"]) == expected


@pytest.mark.parametrize("usage", ["many", {"prompt_tokens": "12", "completion_tokens": []}, [1]])
def test_strange_usage_breaks_neither_the_app_nor_the_dashboard(answer, client, usage):
    body, call = answer(f"{OPENAI}/responses", request={"model": "m"}, json={"usage": usage})

    assert json.loads(body) == {"usage": usage}
    assert call["kind"] == "llm"
    assert client.get(f"{API}/calls", params={"kind": "llm"}).status_code == 200


def test_a_post_without_a_model_is_an_http_call(answer):
    _, call = answer("https://survey.example.com/responses", request={"answer": 1}, json={})

    assert call["kind"] == "http"


def test_calls_outside_of_requests_only_pass_through(httpx, radar, client):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text="fine"))

    with httpx.Client(transport=transport) as http:
        assert http.get("https://api.example.com/").text == "fine"

    assert client.get(f"{API}/calls?kind=http").json() == []


@pytest.fixture
def server():
    """A real HTTP server that redirects /old to /new."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302 if self.path == "/old" else 200)
            self.send_header("location", "/new")
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_requests_library(app, server, client, last_request):
    requests = pytest.importorskip("requests")

    @app.get("/call")
    def call():
        return requests.get(f"http://{server}/old").status_code

    assert client.get("/call").json() == 200
    (recorded,) = last_request()["calls"]
    assert recorded["label"] == f"GET {server}/old"
    assert recorded["detail"]["status"] == 200


def test_aiohttp_library(app, server, client, last_request):
    aiohttp = pytest.importorskip("aiohttp")

    @app.get("/call")
    async def call():
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://{server}/new") as response:
                return response.status

    assert client.get("/call").json() == 200
    assert last_request()["calls"][0]["label"] == f"GET {server}/new"


def test_clients_are_patched_once():
    from fastapi_radar.outgoing import capture_outgoing_calls

    httpx = importlib.import_module("httpx")
    capture_outgoing_calls()
    patched = httpx.Client.send
    capture_outgoing_calls()

    assert httpx.Client.send is patched
