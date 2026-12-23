"""Secrets must be gone before anything is stored."""

import json
from time import perf_counter

import pytest

from fastapi_radar.utils import REDACTED, redact_text, redact_values

SECRET = "s3cr3t-value"


@pytest.mark.parametrize(
    "text",
    [
        f'{{"password": "{SECRET}", "name": "Zoë"}}',
        f'{{"user": {{"clientSecret": "{SECRET}"}}}}',
        f'{{"access_token":"{SECRET}"}}',
        f'{{"password": "a\\"{SECRET}"}}',
        f'{{"password": "{SECRET}',  # cut at max_body_size
        f"{{'api_key': '{SECRET}'}}",
        f"password={SECRET}&remember=1",
        f"https://example.com/login?token={SECRET}&page=2",
        f"https://example.com/?x-amz-signature={SECRET}",
        f"postgresql://admin:{SECRET}@localhost/shop",
        f"Authorization: Bearer {SECRET}{SECRET}",
        f"session eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.{SECRET}",
        '{"card_number": 4242424242424242, "cvv": 123}',
        f'{{"api_keys": ["a", "{SECRET}"]}}',
        f'{{"api_keys": ["a]", "{SECRET}"]}}',
        f'{{"api_keys": [["a"], "{SECRET}"]}}',
        f'{{"api_keys": ["a", "{SECRET}',
        f'{{"credentials": {{"user": "}}", "pass": "{SECRET}"}}}}',
        # Pairs inside the value of a harmless name
        f"https://example.com/login?next=/callback?token={SECRET}",
        f"https://example.com/login?next=%2Fcallback%3Ftoken%3D{SECRET}",
        f'{{"payload": "{{\\"token\\": \\"{SECRET}\\", \\"id\\": 1}}"}}',
        f'{{"payload": "{{\\"a\\": \\"x\\\\\\\\\\", \\"token\\": \\"{SECRET}\\"}}"}}',
        f"{{\"message\": \"sent {{'token': '{SECRET}'}}\"}}",
        f'{{"query": "token={SECRET}&page=1"}}',
        # A value that ends with a backslash
        f'{{"password": "C:\\\\", "token": "{SECRET}"}}',
    ],
)
def test_secrets_are_removed(text):
    redacted = redact_text(text)

    assert SECRET not in redacted
    assert "4242" not in redacted and "123}" not in redacted
    assert REDACTED in redacted


@pytest.mark.parametrize(
    "text",
    [
        '{"max_tokens": 1000, "tokenizer": "cl100k", "author": "Ada", "pinned": true}',
        "result = sorted(items, key=len)",
        "client = Client(token=settings.token)",
        "Basic functionality, bearer authentication",
        "http://localhost:8000/orders?page=2",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert redact_text(text) == text


def test_what_is_left_can_still_be_parsed():
    inner = json.dumps({"token": 'a"b\\', "id": 1})
    outer = json.dumps({"in": inner})
    text = json.dumps({"password": 'x\\"y\\', "secrets": [["]"]], "inner": inner, "outer": outer})

    redacted = json.loads(redact_text(text))

    clean = {"token": REDACTED, "id": 1}
    assert redacted["password"] == redacted["secrets"] == REDACTED
    assert json.loads(redacted["inner"]) == clean
    assert json.loads(json.loads(redacted["outer"])["in"]) == clean


def test_values_are_removed_by_name():
    values = redact_values(
        {
            "authorization": "Basic abc",
            "cookie": "session=1",
            "set-cookie": "session=1",
            "proxy-authorization": "x",
            "x-api-key": "x",
            "x-auth-token": "x",
            "x-csrf-token": "x",
            "accept": "*/*",
            "referer": "http://localhost/?token=abc",
        }
    )

    assert values.pop("accept") == "*/*"
    assert values.pop("referer") == f"http://localhost/?token={REDACTED}"
    assert set(values.values()) == {REDACTED}


def test_url_parameters_have_more_secret_names():
    assert redact_values({"key": "abc"}, in_url=True) == {"key": REDACTED}
    assert redact_values({"key": "abc"}) == {"key": "abc"}


@pytest.mark.parametrize(
    "text",
    [
        "token" * 20_000 + "!",
        '"' + "token" * 20_000,
        '"token"' * 15_000,
        "eyJ-" * 25_000,
        '"token": "' * 10_000,
        "?token" * 15_000,
        "://a:" * 20_000,
        "'token'" + " " * 100_000,
        "Bearer " * 15_000,
        "\\" * 100_000,
        '\\"' * 50_000,
        '\\\\"token\\\\": ' * 8_000,
        "?a=" * 30_000,
        '"a": "' * 20_000,
        '"token": [' * 10_000,
        '"token": ' + "[" * 100_000,
    ],
)
def test_hostile_text_takes_no_longer_than_ordinary_text(text):
    started = perf_counter()
    redact_text(text)
    redact_values({text: text})

    assert perf_counter() - started < 0.5
