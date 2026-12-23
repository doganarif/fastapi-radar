"""Redaction and text helpers."""

import hashlib
import re
from functools import lru_cache
from typing import Any, Dict, Iterable, Mapping, Match, Tuple

REDACTED = "***REDACTED***"

# Every pattern here also runs on text from strangers, so each must take linear time.
_SECRET_WORDS = re.compile(
    r"passw(?:or)?d|passphrase|pwd|secret|token(?!s|iz)|api[-_]?key|credential|private[-_]?key"
    r"|credit[-_]?card|card[-_]?number|cookie|authorization|signature|x[-_]auth",
    re.IGNORECASE,
)
_SECRET_NAMES = {"auth", "cvv", "cvc", "otp", "pin", "ssn"}
_SECRET_NAMES_IN_URLS = {"key", "sig"}  # too common as names in JSON

# JSON inside a JSON string has backslashes in front of its quotes.
_QUOTED_NAME = re.compile(r"""(?<!\\)(\\*["'])([\w.\-]{1,100})\1\s{0,20}:\s{0,20}""")
_FORM_NAME = re.compile(r"""(?:^|[?&"']|%3F|%26)([\w.\-]{1,100})(?:=|%3D)""", re.IGNORECASE)
_FORM_VALUE = re.compile(r"""[^&\s"'<>]*""")
_QUOTE = re.compile(r"""(?<!\\)(\\*)(["'])""")
_BRACKET_OR_QUOTE = re.compile(r"""[\[\]{}]|(?<!\\)(\\*)(["'])""")
_NUMBER = re.compile(r"-?\d[\d.]*")
_BEARER = re.compile(r"\b(Bearer)\s+[\w\-.~+/]{16,}=*", re.IGNORECASE)
_JWT = re.compile(r"(?<![\w\-])eyJ[\w\-]+\.[\w\-]+\.[\w\-]*")
_URL_PASSWORD = re.compile(r"(://[^/\s:@]*:)[^/\s@]+@")
_SQL_PARAMETERS = re.compile(r"\[parameters: .*\]")


def is_sensitive(name: str, in_url: bool = False) -> bool:
    """Whether a header, field or parameter holds a secret, judged by its name."""
    known = name.lower() in _SECRET_NAMES or bool(_SECRET_WORDS.search(name))
    return known or (in_url and name.lower() in _SECRET_NAMES_IN_URLS)


def redact_text(text: str) -> str:
    """Remove secrets from a body, URL, log message or traceback."""
    text = _redact_form_pairs(_redact_quoted_pairs(text))
    text = _JWT.sub(REDACTED, _BEARER.sub(rf"\1 {REDACTED}", text))
    return _URL_PASSWORD.sub(rf"\1{REDACTED}@", text)


def _redact_quoted_pairs(text: str) -> str:
    """Remove secrets from JSON and from printed dictionaries, also when they are nested."""
    parts, done, position = [], 0, 0
    while name := _QUOTED_NAME.search(text, position):
        position = name.end()
        if is_sensitive(name[2]):
            end = _value_end(text, position)
            if end > position:
                parts += [text[done:position], name[1], REDACTED, name[1]]
                position = done = end
    return "".join([*parts, text[done:]])


def _value_end(text: str, start: int) -> int:
    """Where the value at ``start`` ends. Bodies may be cut in the middle of one."""
    opening = _QUOTE.match(text, start)
    if opening:
        return _string_end(text, opening)
    if text[start : start + 1] not in ("[", "{"):
        number = _NUMBER.match(text, start)
        return number.end() if number else start

    depth, position = 0, start
    while token := _BRACKET_OR_QUOTE.search(text, position):
        if token[0] in ("[", "{"):
            depth += 1
        elif token[0] in ("]", "}"):
            depth -= 1
            if not depth:
                return token.end()
        else:
            position = _string_end(text, token)
            continue
        position = token.end()
    return len(text)


def _string_end(text: str, opening: Match[str]) -> int:
    """Where the string that begins with the quote ``opening`` ends."""
    depth = len(opening[1])
    for quote in _QUOTE.finditer(text, opening.end()):
        backslashes = len(quote[1])
        # Any more backslashes than these mean that the quote belongs to the value.
        if quote[2] == opening[2] and backslashes % (2 * depth + 2) <= depth:
            return quote.end() if backslashes >= depth else quote.start()
    return len(text)


def _redact_form_pairs(text: str) -> str:
    parts, done, position = [], 0, 0
    while name := _FORM_NAME.search(text, position):
        position = name.end()
        if is_sensitive(name[1], in_url=True):
            value = _FORM_VALUE.match(text, position)
            if value and value[0]:
                parts += [text[done:position], REDACTED]
                position = done = value.end()
    return "".join([*parts, text[done:]])


def redact_values(values: Mapping[str, str], in_url: bool = False) -> Dict[str, str]:
    """Remove the values whose names give them away as secrets."""
    return {
        name: REDACTED if is_sensitive(name, in_url) else redact_text(value)
        for name, value in values.items()
    }


def hide_sql_parameters(text: str) -> str:
    """Remove the parameters that SQLAlchemy puts into its error messages."""
    return _SQL_PARAMETERS.sub("[parameters hidden]", text)


def decode_headers(headers: Iterable[Tuple[bytes, bytes]]) -> Dict[str, str]:
    """Turn ASGI headers into a dictionary, joining the ones that repeat."""
    result: Dict[str, str] = {}
    for raw_name, raw_value in headers:
        name, value = raw_name.decode("latin-1").lower(), raw_value.decode("latin-1")
        result[name] = f"{result[name]}, {value}" if name in result else value
    return result


def truncate(text: Any, max_length: int) -> str:
    text = str(text)
    if len(text) <= max_length:
        return text
    return f"{text[:max_length]}... [truncated {len(text) - max_length} characters]"


_PLACEHOLDER = re.compile(r"%\(\w+\)s|%s|\$\d+|(?<![:\w]):\w+")
_LITERAL = re.compile(r"'(?:[^']|'')*'|\b\d+(?:\.\d+)?\b")
_VALUE_LIST = re.compile(r"\(\s*\?(?:::\w+)?(?:\s*,\s*\?(?:::\w+)?)*\s*\)")
_ROW_LIST = re.compile(r"\(\?\)(?:\s*,\s*\(\?\))+")
_PATH_ID = re.compile(r"/(?:\d+|[0-9a-f]{8,}(?:-[0-9a-f]+)*)(?=/|$)", re.IGNORECASE)


@lru_cache(maxsize=1024)
def signature(kind: str, label: str) -> str:
    """An identifier shared by calls that differ only in their values."""
    if kind == "sql":
        label = _LITERAL.sub("?", _PLACEHOLDER.sub("?", label))
        label = _ROW_LIST.sub("(?)", _VALUE_LIST.sub("(?)", label))
        label = " ".join(label.split())
    elif kind == "http":
        label = _PATH_ID.sub("/:id", label)
    return hashlib.sha256(f"{kind} {label}".encode()).hexdigest()[:16]
