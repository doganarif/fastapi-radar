"""Redaction and text helpers."""

import hashlib
import html
import re
from functools import lru_cache
from typing import Any, Dict, Iterable, Iterator, Mapping, Match, Optional, Tuple

REDACTED = "***REDACTED***"

# Every pattern here also runs on text from strangers, so each must take linear time.
_SECRET_WORDS = re.compile(
    r"passw(?:or)?d|passphrase|pwd|secret|token(?!s|iz)|api[-_]?key|credential|private[-_]?key"
    r"|credit[-_]?card|card[-_]?number|cookie|authorization|signature|x[-_]auth",
    re.IGNORECASE,
)
# "crypt" is what SQLAlchemy calls the password in crypt(password, salt) of PostgreSQL.
_SECRET_NAMES = {"auth", "crypt", "cvv", "cvc", "otp", "pin", "ssn"}
_SECRET_NAMES_IN_URLS = {"key", "sig"}  # too common as names in JSON

# JSON inside a JSON string has backslashes in front of its quotes.
_QUOTE = re.compile(r"""(?<!\\)(\\*)(["'])""")
_BRACKET_OR_QUOTE = re.compile(r"""[\[\]{}]|(?<!\\)(\\*)(["'])""")
_AFTER_STRING = re.compile(r"""[\s,:;&)}\]"'\\]|\Z""")
_NUMBER = re.compile(r"-?\d[\d.]*(?![\w\-])")
# "name": anything, or ("name", "value"), or [b"name", b"value"]
_FIELD = re.compile(
    r"""(?<!\\)(\\*["'])([\w.\-]{1,100})\1\s{0,20}"""
    r"""(?::\s{0,20}(?:b(?=["']))?|(,)\s{0,20}(?:b(?=["'])|(?=\\*["'])))"""
)
_OPENS_PAIR = re.compile(r".?\(|[(\[]b", re.DOTALL)
# What follows the quote at the end of a text such as "Your password:" in JSON or a printed list
_NEXT_ITEM = (
    r"""["']?\s{0,40}"""
    r"""(?:[,:]\s{0,40}(?:\\*["'\[{(]|b["']|-?\d|(?:true|false|null|True|False|None)\b)"""
    r"""|[}\])]\s{0,40}(?:[,}\])"'\\]|\Z)|\Z)"""
)
# name="value" and name: 1
_ASSIGNMENT = re.compile(
    r"""(?<![\w.\-<])([\w.\-]{1,100})\s{0,20}[:=]\s{0,20}(?:b(?=["']))?"""
    rf"""(?=(\\*["'])(?!{_NEXT_ITEM})|-?\d)"""
)
# Where validation errors of FastAPI and Pydantic say which field is wrong, and what they got.
_WRONG_FIELD = re.compile(
    r"""(?<!\\)(\\*["'])loc\1:\s?[\[(](?:[^\[\]()]|\[[^\[\]]{0,100}\]|\([^()]{0,100}\)){0,200}"""
    r"""|(?:^|\n|\\n)[^\n\\]{1,200}(?:\n|\\n)  """
)
_WRONG_VALUE = re.compile(r"""(?<!\\)(\\*["'])input\1:\s?|\binput_value=""")
_QUOTE_CHARACTER = re.compile(r"""["']""")
_JSON_QUOTE = re.compile(r'(?<!\\)"')
_WORD = re.compile(r"[\w\-]+")
_TAG = re.compile(r"<([\w.\-:]{1,100})(?:\s[^<>]{0,500})?>")
_CLOSING_TAG = re.compile(r"</([\w.\-:]{1,100})>")
_FORM_NAME = re.compile(
    r"""(?:^|([\s(\[,;]|\\n)|[?&#"']|%3F|%26|%5B)([\w.\-]{1,100})(?:\]|%5D)?(?:=(?!=)|%3D)""",
    re.IGNORECASE,
)
_FORM_VALUE = re.compile(r"""(?:[^&\s"'<>]|["'](?=\w))*""")
_NOT_A_VALUE = re.compile(r"\?|:\w+|%s|%\(\w+\)s|\$\d+|\{[^{}]*\}|None|True|False")
_ATTRIBUTE = re.compile(r"[A-Za-z_]+(?:\.[A-Za-z_]+)+")
_BEARER = re.compile(r"\b(Bearer)\s+[\w\-.~+/]{16,}=*", re.IGNORECASE)
_AUTHORIZATION = re.compile(
    r"\b(Authorization:\s{0,5}[\w\-]{1,20})[ \t]+[\w\-.~+/]{4,}=*", re.IGNORECASE
)
_PRIVATE_KEY = re.compile(
    r"""(-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----)"""
    r"""(?:[^"'<>]*?-----END [A-Z ]{0,30}PRIVATE KEY-----|[^"'<>]*)"""
)
_JWT = re.compile(r"(?<![\w\-])eyJ[\w\-]+\.[\w\-]+\.[\w\-]*")
# user:password@ or token@, where only a password may hold characters that end a URL
_URL_LOGIN = re.compile(r"""(://)(?:[^/\s:@"]*:[^/\s@"]+|[^/\s@?#"'<>\\]+)@""")
_WEBHOOK = re.compile(
    r"(/bot\d{1,20}:|/services/\w{1,100}/\w{1,100}/|/webhooks/\d{1,30}/)[\w\-]{20,}"
)
# SQLAlchemy puts the values of a statement into its errors, and into its log with echo=True.
# Most of them come without a name. Recorded queries show the ones that are no secrets.
_SQL_ERROR = re.compile(r"\[parameters: (?:.*\](?=\\*n?\s?\(Background on)|.*)")
_SQL_LOG = re.compile(
    r"(\[(?:generated in|cached since|raw sql|no key|caching disabled|dialect )[^\]\n]{0,100}\] )"
    r"[(\[{].*"
)

# The start and the end of a secret, and what to put in its place
Secret = Tuple[int, int, str]


def is_sensitive(name: str, in_url: bool = False) -> bool:
    """Whether a header, field or parameter holds a secret, judged by its name."""
    # SQLAlchemy numbers its parameters, as in pin_1, pin_m1 and pin__1.
    plain_name = name.lower().rstrip("0123456789_m")
    known = plain_name in _SECRET_NAMES or bool(_SECRET_WORDS.search(name))
    return known or (in_url and name.lower() in _SECRET_NAMES_IN_URLS)


def redact_text(text: str, is_cut: bool = False) -> str:
    """Remove secrets from a body, URL, log message or traceback."""
    text = _SQL_LOG.sub(r"\1[parameters hidden]", _SQL_ERROR.sub("[parameters hidden]", text))
    if is_cut:
        text = _without_cut_element(text)
    for find_secrets in (_fields, _wrong_values, _assignments, _tag_contents, _form_values):
        parts, done = [], 0
        for start, end, replacement in find_secrets(text):
            parts += [text[done:start], replacement]
            done = end
        text = "".join([*parts, text[done:]])

    text = _PRIVATE_KEY.sub(rf"\1{REDACTED}", text)
    text = _AUTHORIZATION.sub(rf"\1 {REDACTED}", _BEARER.sub(rf"\1 {REDACTED}", text))
    text = _WEBHOOK.sub(rf"\1{REDACTED}", _JWT.sub(REDACTED, text))
    return _URL_LOGIN.sub(rf"\1{REDACTED}@", text)


def redact_markup(text: str, is_cut: bool = False) -> str:
    """Remove secrets from HTML or XML, where quotes and brackets may be written as &#x27;."""
    # A response that broke off lacks its end tags too.
    text = redact_text(text, is_cut=True)
    # Only after that: an unescaped quote or bracket looks like the end of a value.
    plain = html.unescape(text)
    redacted = redact_text(plain, is_cut)
    return text if redacted == plain else redacted


def _without_cut_element(text: str) -> str:
    """Remove what follows ``<password>`` if the text was cut before ``</password>``."""
    # In JSON, the element must be in the string that was cut.
    quotes = _JSON_QUOTE.finditer(text) if text.lstrip()[:1] in ("{", "[") else ()
    last_quote = max((quote.start() for quote in quotes), default=-1)
    last_closing = _last_closing_tags(text)
    for tag in _TAG.finditer(text):
        start = tag.end()
        if start > max(last_quote, last_closing.get(tag[1], -1)) and _holds_secret(tag):
            return f"{text[:start]}{REDACTED}"
    return text


def _fields(text: str) -> Iterator[Secret]:
    """The values of secret fields in JSON and printed dictionaries, also nested ones."""
    position = 0
    while name := _FIELD.search(text, position):
        position = name.end()
        if not is_sensitive(name[2]):
            continue
        before = max(0, name.start() - 2)
        if name[3] and not _OPENS_PAIR.fullmatch(text, before, name.start()):
            continue
        end = _value_end(text, position, len(text)) or len(text)
        if end > position:
            yield position, end, f"{name[1]}{REDACTED}{name[1]}"
            position = end


def _assignments(text: str) -> Iterator[Secret]:
    """The quoted values and numbers of secret names in GraphQL, code and printed objects."""
    position = line_end = 0
    while name := _ASSIGNMENT.search(text, position):
        position = name.end()
        if not is_sensitive(name[1]):
            continue
        if line_end < position:
            line_end = text.find("\n", position)
            line_end = len(text) if line_end < 0 else line_end
        end = _value_end(text, position, line_end)
        if end is None:
            # The text was cut inside the value, or in code, this quote closes another string.
            end = line_end if line_end == len(text) else position
        if end > position:
            quote = name[2] or ""
            yield position, end, f"{quote}{REDACTED}{quote}"
            position = end


def _value_end(text: str, start: int, limit: int) -> Optional[int]:
    """Where the value at ``start`` ends. None if it goes on after ``limit``."""
    opening = _QUOTE.match(text, start)
    if opening:
        return _string_end(text, opening, limit)
    if text[start : start + 1] not in ("[", "{"):
        number = _NUMBER.match(text, start)
        return number.end() if number else start

    depth = 0
    position: Optional[int] = start
    while position and (token := _BRACKET_OR_QUOTE.search(text, position)):
        if token[2]:
            position = _string_end(text, token, limit)
            continue
        depth += 1 if token[0] in ("[", "{") else -1
        position = token.end()
        if not depth:
            return position
    return None


def _string_end(text: str, opening: Match[str], limit: int) -> Optional[int]:
    """Where the string that begins with the quote ``opening`` ends."""
    depth = len(opening[1])
    for quote in _QUOTE.finditer(text, opening.end(), limit):
        backslashes = len(quote[1])
        # Any more backslashes than these mean that the quote belongs to the value.
        if quote[2] != opening[2] or backslashes % (2 * depth + 2) > depth:
            continue
        # The value ends with a backslash, or this is a quote inside of it in printed JSON.
        if backslashes > depth and not _AFTER_STRING.match(text, quote.end()):
            continue
        return quote.end() if backslashes >= depth else quote.start()
    return None


def _wrong_values(text: str) -> Iterator[Secret]:
    """What validation errors quote as the wrong value of a secret field."""
    if "input" not in text:
        return
    done = 0
    for field in _WRONG_FIELD.finditer(text):
        if field.start() < done or not any(map(is_sensitive, _WORD.findall(field[0]))):
            continue
        given = _WRONG_VALUE.search(text, field.end())
        if not given:
            return
        done = given.end()
        end = _value_end(text, done, len(text)) or len(text)
        if end > done:
            quote = given[1] or ""
            yield done, end, f"{quote}{REDACTED}{quote}"
            done = end


def _tag_contents(text: str) -> Iterator[Secret]:
    """What is between ``<password>`` and ``</password>``."""
    last_closing = _last_closing_tags(text)
    done = 0
    for tag in _TAG.finditer(text):
        start = tag.end()
        if start >= done and last_closing.get(tag[1], -1) > start and _holds_secret(tag):
            done = text.index(f"</{tag[1]}>", start)
            yield start, done, REDACTED


def _last_closing_tags(text: str) -> Dict[str, int]:
    return {tag[1]: tag.start() for tag in _CLOSING_TAG.finditer(text)}


def _holds_secret(tag: Match[str]) -> bool:
    return is_sensitive(tag[1].rpartition(":")[2]) and not tag[0].endswith("/>")


def _form_values(text: str) -> Iterator[Secret]:
    """The values of secret names in forms, URLs and ``name=value`` logs."""
    position = 0
    while name := _FORM_NAME.search(text, position):
        position = name.end()
        in_prose = bool(name[1])
        if not is_sensitive(name[2], in_url=not in_prose):
            continue
        found = _FORM_VALUE.match(text, position)
        value = found[0] if found else ""
        if _QUOTE_CHARACTER.match(text, position + len(value)):
            value = value.rstrip("\\")  # they belong to the quote
        if in_prose:
            value = value.rstrip(",;)]")
            if value == name[2] or _is_code(value):
                continue
        if value:
            yield position, position + len(value), REDACTED
            position += len(value)


def _is_code(value: str) -> bool:
    """Whether a value only says where the secret comes from, like ``settings.token``."""
    is_attribute = bool(_ATTRIBUTE.fullmatch(value)) and is_sensitive(value)
    return is_attribute or bool(_NOT_A_VALUE.fullmatch(value))


def redact_values(values: Mapping[str, str], in_url: bool = False) -> Dict[str, str]:
    """Remove the values whose names give them away as secrets."""
    return {
        name: REDACTED if is_sensitive(name, in_url) else redact_text(value)
        for name, value in values.items()
    }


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
