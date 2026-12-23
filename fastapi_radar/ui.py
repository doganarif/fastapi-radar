"""Serves the built dashboard."""

import json
from html import escape
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

DIST = Path(__file__).parent / "dashboard" / "dist"

# The dashboard shows content that came from strangers. Nothing in it may run or call out.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; "
    "object-src 'none'; frame-ancestors 'self'; base-uri 'self'; form-action 'none'"
)


def create_dashboard_router(
    path: str,
    settings: Dict[str, Any],
    dependencies: List[Any],
    include_in_schema: bool,
    root: Path = DIST,
) -> APIRouter:
    router = APIRouter(dependencies=dependencies, include_in_schema=include_in_schema)
    root = root.resolve()

    @router.get(f"{path}/{{full_path:path}}")
    def serve_dashboard(request: Request, full_path: str = "") -> Response:
        file = (root / full_path).resolve()
        if not file.is_relative_to(root):
            raise HTTPException(status_code=404, detail="Not Found")
        if full_path and file.is_file():
            return FileResponse(file)
        if full_path.startswith("assets/"):
            raise HTTPException(status_code=404, detail="Not Found")

        index = root / "index.html"
        if not index.is_file():
            return HTMLResponse(
                "The Radar dashboard is not built. Run <code>npm install && npm run build</code> "
                "in <code>fastapi_radar/dashboard</code>.",
                status_code=503,
            )
        base_path = f"{request.scope.get('root_path', '').rstrip('/')}{path}/"
        content = json.dumps({**settings, "basePath": base_path})
        # Asset URLs are relative, so nested pages need the base to resolve them.
        head = (
            f'<head><base href="{escape(base_path)}">'
            f'<meta name="radar-settings" content="{escape(content)}">'
        )
        return HTMLResponse(
            index.read_text(encoding="utf-8").replace("<head>", head, 1),
            headers={"Content-Security-Policy": CONTENT_SECURITY_POLICY},
        )

    return router
