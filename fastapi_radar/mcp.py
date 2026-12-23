"""A read-only MCP server, so that coding agents can ask Radar what happened.

Speaks the stateless protocol of 2026-07-28 and the handshake of the versions before it,
over Streamable HTTP with plain JSON answers.
"""

import json
from contextlib import AbstractContextManager
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from . import views
from .agent import UNTRUSTED, describe_request
from .filters import FILTER_HELP, InvalidFilter

STATELESS_VERSION = "2026-07-28"
HANDSHAKE_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
VERSIONS = (STATELESS_VERSION, *HANDSHAKE_VERSIONS)

INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
PARSE_ERROR = -32700
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022

META = "io.modelcontextprotocol"
MAX_LIMIT = 200

INSTRUCTIONS = (
    "Radar records the requests this FastAPI app served: exceptions, SQL queries, outgoing HTTP "
    "and model calls, and logs. Start with list_issues, then read one of the listed requests "
    f"with get_request. {UNTRUSTED}"
)


class ProtocolError(Exception):
    def __init__(self, status: int, code: int, message: str, data: Optional[Dict] = None):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message, **({"data": data} if data else {})}


class InvalidArguments(Exception):
    """The message tells the agent which argument to change."""


def _tool(name: str, description: str, **properties: Dict[str, Any]) -> Dict[str, Any]:
    required = [key for key, schema in properties.items() if schema.pop("required", False)]
    schema: Dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    }


def _limit(default: int) -> Dict[str, Any]:
    return {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": default}


TOOLS = [
    _tool(
        "list_issues",
        "Exceptions, calls repeated within one request (N+1) and slow queries, grouped by cause, "
        "each with the app code it comes from and recent request IDs.",
    ),
    _tool(
        "list_requests",
        "The newest requests with status, duration and what went wrong.",
        filter={"type": "string", "description": FILTER_HELP},
        limit=_limit(20),
    ),
    _tool(
        "get_request",
        "Everything about one request: exception with code and traceback, the calls it made, "
        "logs, headers and bodies. Secrets are removed.",
        request_id={"type": "string", "required": True},
    ),
    _tool("list_endpoints", "Each route with its traffic, errors and response times."),
    _tool(
        "list_calls",
        "SQL queries, outgoing HTTP calls or model calls grouped by kind of call, the ones that "
        "took the most time first.",
        kind={"type": "string", "enum": ["sql", "http", "llm"], "required": True},
        limit=_limit(20),
    ),
    _tool(
        "search_logs",
        "The newest log records.",
        search={"type": "string", "description": "Text the message contains."},
        level={
            "type": "string",
            "enum": list(views.LEVELS),
            "description": "The lowest level to include.",
        },
        limit=_limit(50),
    ),
]


def create_mcp_router(
    get_session: Callable[[], AbstractContextManager],
    path: str,
    dependencies: List[Any],
    slow_ms: float,
    title: str,
    version: str,
) -> APIRouter:
    router = APIRouter(dependencies=dependencies)
    server_info = {"name": "fastapi-radar", "title": f"Radar for {title}", "version": version}

    @router.post(path, include_in_schema=False)
    async def answer(request: Request) -> Response:
        message: Any = None
        try:
            # Agents do not send an Origin, browsers do. This keeps web pages out.
            if "origin" in request.headers:
                raise ProtocolError(403, INVALID_REQUEST, "Browsers cannot use this endpoint")
            message = await _read(request)
            if "id" not in message:
                return Response(status_code=202)
            result = await _dispatch(message, request)
        except ProtocolError as error:
            identifier = message.get("id") if isinstance(message, dict) else None
            return JSONResponse(
                {"jsonrpc": "2.0", "id": identifier, "error": error.error}, error.status
            )
        return JSONResponse({"jsonrpc": "2.0", "id": message["id"], "result": result})

    @router.api_route(path, methods=["GET", "DELETE"], include_in_schema=False)
    async def no_stream() -> Response:
        return Response(status_code=405, headers={"Allow": "POST"})

    async def _dispatch(message: Dict[str, Any], request: Request) -> Dict[str, Any]:
        method, params = message["method"], message.get("params") or {}
        if method == "initialize":
            wanted = params.get("protocolVersion")
            return {
                "protocolVersion": (
                    wanted if wanted in HANDSHAKE_VERSIONS else HANDSHAKE_VERSIONS[0]
                ),
                "capabilities": {"tools": {}},
                "serverInfo": server_info,
                "instructions": INSTRUCTIONS,
            }

        stateless = _check_version(request, method, params)
        cached = {"ttlMs": 3_600_000, "cacheScope": "private"} if stateless else {}
        if method == "server/discover":
            result = {
                "supportedVersions": list(VERSIONS),
                "capabilities": {"tools": {}},
                "instructions": INSTRUCTIONS,
                "_meta": {f"{META}/serverInfo": server_info},
                **cached,
            }
        elif method == "tools/list":
            result = {"tools": TOOLS, **cached}
        elif method == "tools/call":
            result = await _call_tool(params)
        elif method == "ping":
            result = {}
        else:
            raise ProtocolError(404, METHOD_NOT_FOUND, f"Method not found: {method}")
        return {"resultType": "complete", **result} if stateless else result

    async def _call_tool(params: Dict[str, Any]) -> Dict[str, Any]:
        tool = next((tool for tool in TOOLS if tool["name"] == params.get("name")), None)
        if tool is None:
            raise ProtocolError(400, INVALID_PARAMS, f"Unknown tool: {params.get('name')}")
        try:
            arguments = _check_arguments(tool["inputSchema"], params.get("arguments") or {})
            text = await run_in_threadpool(_run_tool, tool["name"], arguments)
        except (InvalidArguments, InvalidFilter) as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
        return {"content": [{"type": "text", "text": text}], "isError": False}

    def _run_tool(name: str, arguments: Dict[str, Any]) -> str:
        with get_session() as session:
            if name == "get_request":
                request = views.get_request(session, arguments["request_id"])
                if request is None:
                    raise InvalidArguments("There is no request with this ID. It may be deleted.")
                return describe_request(request)
            return json.dumps(_list(session, name, arguments), ensure_ascii=False)

    def _list(session: Session, name: str, arguments: Dict[str, Any]) -> Any:
        if name == "list_issues":
            issues = views.list_issues(session, slow_ms)
            return [{**issue, "requests": _ids(issue["requests"])} for issue in issues]
        if name == "list_requests":
            page = views.list_requests(session, arguments.get("filter", ""), arguments["limit"])
            return [{k: v for k, v in item.items() if k != "strip"} for item in page["items"]]
        if name == "list_endpoints":
            return views.list_endpoints(session)
        if name == "list_calls":
            return views.list_calls(session, arguments["kind"], slow_ms)[: arguments["limit"]]
        return views.list_logs(
            session, arguments.get("level", ""), arguments.get("search", ""), arguments["limit"]
        )["items"]

    return router


def _ids(requests: List[Dict[str, Any]]) -> List[str]:
    return [request["request_id"] for request in requests]


async def _read(request: Request) -> Dict[str, Any]:
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise ProtocolError(415, INVALID_REQUEST, "Send application/json")
    try:
        message = await request.json()
    except ValueError:
        raise ProtocolError(400, PARSE_ERROR, "The body is not valid JSON")
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        raise ProtocolError(400, INVALID_REQUEST, "Send one JSON-RPC request")
    params = message.get("params") or {}
    if not isinstance(params, dict) or not isinstance(params.get("_meta") or {}, dict):
        raise ProtocolError(400, INVALID_PARAMS, "params and _meta must be objects")
    return message


def _check_version(request: Request, method: str, params: Dict[str, Any]) -> bool:
    """Whether the request is stateless, i.e. carries its own protocol metadata."""
    meta = params.get("_meta") or {}
    version = request.headers.get("mcp-protocol-version")
    declared = meta.get(f"{META}/protocolVersion")
    if version in HANDSHAKE_VERSIONS or (version is None and declared is None):
        return False

    if (version or declared) not in VERSIONS:
        raise ProtocolError(
            400,
            UNSUPPORTED_VERSION,
            f"Unsupported protocol version: {version or declared}",
            {"supported": list(VERSIONS), "requested": version or declared},
        )
    if version != declared:
        raise ProtocolError(400, HEADER_MISMATCH, "MCP-Protocol-Version does not match _meta")
    if not isinstance(meta.get(f"{META}/clientCapabilities"), dict):
        raise ProtocolError(400, INVALID_PARAMS, f"_meta lacks {META}/clientCapabilities")
    if request.headers.get("mcp-method") != method:
        raise ProtocolError(400, HEADER_MISMATCH, "Mcp-Method does not match the method")
    if method == "tools/call" and request.headers.get("mcp-name") != params.get("name"):
        raise ProtocolError(400, HEADER_MISMATCH, "Mcp-Name does not match the tool name")
    return True


def _check_arguments(schema: Dict[str, Any], arguments: Any) -> Dict[str, Any]:
    """Validate against the few JSON Schema keywords that TOOLS uses, and fill in defaults."""
    if not isinstance(arguments, dict):
        raise InvalidArguments("arguments must be an object.")
    properties = schema["properties"]
    unknown = arguments.keys() - properties.keys()
    if unknown:
        raise InvalidArguments(f"There is no argument '{unknown.pop()}'.")

    checked = {name: p["default"] for name, p in properties.items() if "default" in p}
    for name, value in arguments.items():
        expected = properties[name]
        python_type = int if expected["type"] == "integer" else str
        if type(value) is not python_type:
            raise InvalidArguments(f"{name} must be of type {expected['type']}.")
        if "enum" in expected and value not in expected["enum"]:
            raise InvalidArguments(f"{name} must be one of {', '.join(expected['enum'])}.")
        if python_type is int and not expected["minimum"] <= value <= expected["maximum"]:
            raise InvalidArguments(
                f"{name} must be from {expected['minimum']} to {expected['maximum']}."
            )
        checked[name] = value
    for name in schema.get("required", []):
        if name not in checked:
            raise InvalidArguments(f"{name} is required.")
    return checked
