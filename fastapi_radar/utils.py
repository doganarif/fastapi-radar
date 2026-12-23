"""Redaction and text helpers."""

import hashlib
import re
from functools import lru_cache
from typing import Any, Dict, Iterable, Mapping, Tuple

REDACTED = "***REDACTED***"

_SENSITIVE = (
    r"[\w.\-]*(?:passw(?:or)?d|passphrase|pwd|secret|token(?!s|iz)|api[-_]?key|credential"
    r"|private[-_]?key|credit[-_]?card|card[-_]?number|cookie|authorization|signature)[\w.\-]*"
    r"|auth|cvv|cvc|otp|pin|ssn"
)
_SENSITIVE_NAME = re.compile(rf"(?:{_SENSITIVE}|x[-_]auth[\w\-]*)\Z", re.IGNORECASE)
# The closing quote may be missing: bodies are cut at max_body_size.
_QUOTED_PAIR = re.compile(
    rf"""(["'])({_SENSITIVE})\1(\s*:\s*)"""
    r"""(?:"(?:[^"\\]|\\.)*(?:"|\\?\Z)|'(?:[^'\\]|\\.)*(?:'|\\?\Z)|-?\d[\d.]*)""",
    re.IGNORECASE,
)
_FORM_PAIR = re.compile(rf"(^|[?&])({_SENSITIVE}|key|sig)=[^&\s\"'<>]+", re.IGNORECASE)
_BEARER = re.compile(r"\b(Bearer)\s+[\w\-.~+/]{16,}=*", re.IGNORECASE)
_JWT = re.compile(r"\beyJ[\w\-]+\.[\w\-]+\.[\w\-]*")
_URL_PASSWORD = re.compile(r"(://[^/\s:@]*:)[^/\s@]+@")


def redact_text(text: str) -> str:
    """Remove secrets from a body, URL, log message or traceback."""
    text = _QUOTED_PAIR.sub(rf"\1\2\1\3\1{REDACTED}\1", text)
    text = _FORM_PAIR.sub(rf"\1\2={REDACTED}", text)
    text = _BEARER.sub(rf"\1 {REDACTED}", text)
    text = _JWT.sub(REDACTED, text)
    return _URL_PASSWORD.sub(rf"\1{REDACTED}@", text)


def is_sensitive(name: str) -> bool:
    return bool(_SENSITIVE_NAME.match(name))


def redact_values(values: Mapping[str, Any]) -> Dict[str, Any]:
    """Remove the values whose names give them away as secrets."""
    return {
        name: REDACTED if is_sensitive(name) else redact_text(value) if value else value
        for name, value in values.items()
    }


def decode_headers(headers: Iterable[Tuple[bytes, bytes]]) -> Dict[str, str]:
    """Turn ASGI headers into a dictionary, joining the ones that repeat."""
    result: Dict[str, str] = {}
    for raw_name, raw_value in headers:
        name, value = raw_name.decode("latin-1").lower(), raw_value.decode("latin-1")
        result[name] = f"{result[name]}, {value}" if name in result else value
    return result


def truncate(text: str, max_length: int) -> str:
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
