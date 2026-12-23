"""Secrets must be gone before anything is stored."""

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
