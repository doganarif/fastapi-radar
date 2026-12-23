"""Secrets must be gone before anything is stored."""

import json
from time import perf_counter

import pytest

from fastapi_radar.capture import MAX_PARAMETER_LENGTH, describe_value
from fastapi_radar.utils import (
    REDACTED,
    redact_markup,
    redact_text,
    redact_values,
)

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
        f"postgresql://admin:a#b?c'd{SECRET}@localhost/shop",
        f"{{'database': 'postgresql://admin:<{SECRET}>@localhost/shop'}}",
        f"https://{SECRET}:@api.stripe.com/v1/charges",
        f"https://{SECRET}@github.com/ada/shop.git",
        f"https://api.telegram.org/bot123456:{SECRET}-0123456789/sendMessage",
        f"https://hooks.slack.com/services/T0AAAAAAA/B0AAAAAAA/{SECRET}0123456789",
        f"https://discord.com/api/webhooks/1234567890/{SECRET}-0123456789",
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
        # A quote in the value, in JSON that Python printed as part of a dictionary
        str({"payload": json.dumps({"token": f'a"{SECRET}'})}),
        # Names without quotes
        f"Signup(email='ada@example.com', password='{SECRET}')",
        f'mutation {{ login(email: "ada@example.com", password: "{SECRET}") {{ id }} }}',
        f'{{"query": "mutation {{ login(password: \\"{SECRET}\\") }}"}}',
        f"SELECT id FROM users WHERE token = '{SECRET}'",
        f"level=info token={SECRET} page=1",
        f"Login failed: user=ada, password={SECRET}, ip=127.0.0.1",
        f"Login failed (password={SECRET})",
        f"user=ada;password={SECRET};ip=127.0.0.1",
        f"DEBUG=1\nAPI_KEY={SECRET}\nPORT=80",
        "Card(cvv=1234242)",
        # Bytes, as in a printed ASGI scope
        f"{{'password': b'{SECRET}'}}",
        f"[(b'host', b'localhost'), (b'cookie', b'session={SECRET}')]",
        f"[[b'host', b'localhost'], [b'cookie', b'session={SECRET}']]",
        f"FormData([('name', 'Ada'), ('password', '{SECRET}')])",
        # Connection strings, fragments and nested form fields
        f"Server=db;UID=sa;PWD={SECRET};",
        f"Password={SECRET};",
        f"https://example.com/#access_token={SECRET}&state=1",
        f"user=ada,password={SECRET}",
        f"[token={SECRET}]",
        f"user[password]={SECRET}&page=1",
        f"user%5Bpassword%5D={SECRET}&page=1",
        f"password=h4'{SECRET}&page=1",
        f'{{"env": "DEBUG=1\\nAPI_KEY={SECRET}"}}',
        # Secrets without a telling name
        f"Authorization: Basic {SECRET}",
        f"-----BEGIN RSA PRIVATE KEY-----\n{SECRET}\n-----END RSA PRIVATE KEY-----",
        # After a text that ends like a name
        f'{{"hint":"Enter your password:","password":"{SECRET}"}}',
        f'{{"next":"/reset?token=","password":"{SECRET}"}}',
        # XML
        f"<user><name>Ada</name><password>{SECRET}</password></user>",
        f'<wsse:Password Type="text">{SECRET}</wsse:Password>',
        f"<secret><id>1</id><value>{SECRET}</value></secret>",
        f"<password><![CDATA[{SECRET}]]></password>",
        # Validation errors
        f'{{"detail":[{{"loc":["body","password"],"msg":"Too short","input":"{SECRET}"}}]}}',
        f'{{"detail":[{{"loc":["body","card","pin"],"msg":"Too long","input":["{SECRET}"]}}]}}',
        f'{{"detail":[{{"loc":["body"],"msg":"No dictionary","input":"password={SECRET}"}}]}}',
        f'{{"loc":["body","function-after[check(), Login]","password"],"input":"{SECRET}"}}',
        f"1 validation error for Login\nfunction-after[check(), Login].password\n  Too short "
        f"[type=string_too_short, input_value='{SECRET}', input_type=str]",
        f"[{{'loc': ('body', 'password'), 'msg': 'Too short', 'input': '{SECRET}'}}]",
        f"1 validation error for Signup\nlogin.password\n  Too short "
        f"[type=string_too_short, input_value='{SECRET}', input_type=str]",
        f'{{"detail": "1 validation error for Signup\\npassword\\n  Too short '
        f"[type=string_too_short, input_value='{SECRET}', input_type=str]\"}}",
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
        "client = Client(host, token=settings.token, timeout=5)",
        "client = Client(token=token, password=self._password)",
        'raise InvalidToken("Invalid token: " + reason)\nInvalidToken: Invalid token: expired',
        'if token=="":\n    return None',
        "UPDATE users SET token=?, name=? WHERE id=?",
        "SELECT id FROM users WHERE token=:token AND active",
        "User(name='Ada', token=None)",
        "<Token object at 0x10>, <Token.INT: 1>",
        "Instance <AccessToken at 0x10> is not bound to a Session; attribute refresh failed",
        '{"detail":"Send the header Authorization: Bearer <token>","code":401}',
        '{"label":"Password:","value":"x"}',
        '{"labels":["Password:", 1, "token=", null], "last": {"text": "token:"}}',
        str({"payload": '{"label": "Password:"}', "Password:": "Token:"}),
        '{"required":["password","email"]}',
        "<label for='password'>Password</label><input type='password'>",
        "Unexpected token in line 5",
        '{"detail":[{"loc":["body","age"],"msg":"Not a number","input":"abc"}]}',
        "1 validation error for User\nage\n  Wrong [type=int, input_value='x', input_type=str]",
        "Basic functionality, bearer authentication",
        "http://localhost:8000/orders?page=2",
        '{"base":"http://localhost:8000","email":"ada@example.com","id":1}',
        str({"base": "http://localhost:8000", "email": "ada@example.com"}),
        json.dumps({"in": '{"base":"http://localhost:8000","email":"ada@example.com"}'}),
        "https://example.com?email=ada@example.com",
        "https://example.com/services/billing/invoices/2026",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert redact_text(text) == text


def test_what_is_left_can_still_be_parsed():
    assert json.loads(redact_text(r'{"message":"login with password=\"abc\" failed"}'))
    assert json.loads(redact_text(r'{"html":"<a href=\"/reset?token=abc\">Reset</a>"}'))

    unclosed = redact_text(f'{{"note":"token=\'","id":1,"access_token":"\'{SECRET}"}}')
    assert json.loads(unclosed) == {"note": "token='", "id": 1, "access_token": REDACTED}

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


@pytest.mark.parametrize(
    "text",
    [
        f"<pre>{{&#x27;password&#x27;: &#x27;{SECRET}&#x27;}}</pre>",
        f"<body>&lt;password&gt;{SECRET}&lt;/password&gt;</body>",
        f'<user password="a&quot;{SECRET}" />',
        f'<user password=", {SECRET}" />',
        f"<user><password>{SECRET}",
        f"<user><wsse:Password><![CDATA[{SECRET}",
        f"<password>a&lt;/password&gt;{SECRET}</password>",
    ],
)
def test_secrets_are_removed_from_markup(text):
    assert SECRET not in redact_markup(text)


@pytest.mark.parametrize(
    "text",
    [
        f"<user><password>{SECRET}",
        f"<user><password>{SECRET}</passw",
        f"<user><wsse:Password><![CDATA[a<b{SECRET}",
        f"<user><password><value type='text'>{SECRET}</value>",
        f"<p>&#x27;token&#x27;: &#x27;x&#x27;</p><password>a&lt;b {SECRET}",
        f"<message>&lt;password&gt;{SECRET}",
        f'{{"id": 1, "xml": "<password><value type=\\"text\\">{SECRET}',
        f'INSERT INTO messages VALUES (\'<password type="text"><value lang="en">{SECRET}',
    ],
)
def test_secrets_are_removed_from_elements_without_an_end(text):
    assert SECRET not in redact_markup(text, is_cut=True)


def test_placeholders_do_not_look_like_elements_without_an_end():
    text = '{"description": "Send Bearer <token>", "id": 1, "name": "ab'

    assert redact_text(text, is_cut=True) == text


def test_long_parameters_are_cut_before_secrets_are_looked_for():
    document = f"<user><password>{SECRET}{'x' * MAX_PARAMETER_LENGTH}</password></user>"

    assert describe_value(document) == f"<user><password>{REDACTED}"


def test_ordinary_markup_is_left_alone():
    text = "<p>1 &lt; 2 &amp;&amp; &quot;yes&quot;</p><p>Bearer &lt;token&gt;</p><p>1</p>"

    assert redact_markup(text) == text


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Signup(password='x y', id=1)", f"Signup(password='{REDACTED}', id=1)"),
        ('login(password: \\"x\\")', f'login(password: \\"{REDACTED}\\")'),
        ('{"pin": 1234, "id": 1}', f'{{"pin": "{REDACTED}", "id": 1}}'),
        ("{'token': b'x', 'id': 1}", f"{{'token': b'{REDACTED}', 'id': 1}}"),
        ("Card(cvv=123, id=1)", f"Card(cvv={REDACTED}, id=1)"),
        ("<pin>1234</pin><id>1</id>", f"<pin>{REDACTED}</pin><id>1</id>"),
    ],
)
def test_only_the_value_is_replaced(text, expected):
    assert redact_text(text) == expected


def test_values_of_sql_statements_are_removed():
    values = r"[parameters: (1, \"x]\")]"
    error = rf'{{"detail":"no such table: a\n{values}\n(Background on this error)","id":1}}'

    assert json.loads(redact_text(error)) == {
        "detail": "no such table: a\n[parameters hidden]\n(Background on this error)",
        "id": 1,
    }
    assert redact_text("[raw sql] ('a', 'b')") == "[raw sql] [parameters hidden]"


def test_common_passwords_are_no_code():
    assert redact_text("user=ada, password=secret123, ip=::1") == (
        f"user=ada, password={REDACTED}, ip=::1"
    )


def test_numbered_names_are_recognized():
    values = redact_values({"pin_1": "1234", "ssn__0": "078", "cvv_m0": "123", "crypt_1": "abc"})

    assert set(values.values()) == {REDACTED}
    assert redact_values({"spin_1": "1234"}) == {"spin_1": "1234"}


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
        "://" + "a" * 100_000,
        "/services/a/" * 8_000,
        "[parameters: ]" * 7_000,
        "[parameters: " + "]\\" * 50_000,
        "[generated in " * 7_000,
        "'token'" + " " * 100_000,
        "Bearer " * 15_000,
        "\\" * 100_000,
        '\\"' * 50_000,
        '\\\\"token\\\\": ' * 8_000,
        "?a=" * 30_000,
        '"a": "' * 20_000,
        '"token": [' * 10_000,
        '"token": ' + "[" * 100_000,
        'token="' * 14_000 + "\n",
        "".join("token=" + "\\" * depth + "' " for depth in range(440)) + "\n",
        "<token>" * 14_000,
        "<token " * 14_000,
        "<token>" * 7_000 + "</token>" * 6_000,
        '"loc":["token"]' * 6_000,
        '"loc":["token"]' * 6_000 + '"input":true',
        "\ntoken\n  " * 10_000,
        "\ntoken\n  " * 10_000 + "input_value=",
        " token=" * 14_000,
        "(token={" * 12_000 + "}",
        "(token=" * 14_000 + ")" * 1_000,
        "[parameters: " * 8_000,
        "('token', " * 10_000,
        "token=\\" * 12_000 + '"',
        "?token=" + "\\" * 50_000,
        "<token><![CDATA[" * 6_000,
        "-----BEGIN PRIVATE KEY-----" * 3_000,
        "Authorization: " * 6_000,
        '"loc":[' + "[(" * 50_000,
        "\n" + "a" * 150 + "\n  x" * 600,
    ],
)
def test_hostile_text_takes_no_longer_than_ordinary_text(text):
    started = perf_counter()
    redact_markup(text, is_cut=True)
    redact_values({text: text})

    assert perf_counter() - started < 0.5
