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

# The closing quote may be missing: bodies are cut at max_body_size.
_QUOTED_PAIR = re.compile(
    r"""(["'])([\w.\-]{1,100})\1(\s{0,20}:\s{0,20})"""
    r"""(?:"(?:[^"\\]|\\.)*(?:"|\\?\Z)|'(?:[^'\\]|\\.)*(?:'|\\?\Z)|-?\d[\d.]*)"""
)
_FORM_PAIR = re.compile(r"""(^|[?&])([\w.\-]{1,100})=[^&\s"'<>]+""")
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

    def quoted(pair: Match[str]) -> str:
        quote, name, colon = pair[1], pair[2], pair[3]
        if not is_sensitive(name):
            return pair[0]
        return f"{quote}{name}{quote}{colon}{quote}{REDACTED}{quote}"

    def form(pair: Match[str]) -> str:
        return f"{pair[1]}{pair[2]}={REDACTED}" if is_sensitive(pair[2], in_url=True) else pair[0]

    text = _FORM_PAIR.sub(form, _QUOTED_PAIR.sub(quoted, text))
    text = _JWT.sub(REDACTED, _BEARER.sub(rf"\1 {REDACTED}", text))
    return _URL_PASSWORD.sub(rf"\1{REDACTED}@", text)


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
