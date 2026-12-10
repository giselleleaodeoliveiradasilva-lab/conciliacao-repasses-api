"""Web interface: ``GET /`` (redirect), ``GET /ui`` and its static files (ADR-0023).

A page in plain HTML, CSS and JavaScript, shipped inside the package (``api/static``, so it is
in the wheel and in the Docker image) and served by the API itself. It holds no business rule
and calls only the existing endpoints, as any other client; it is not part of the OpenAPI
document (``include_in_schema=False``): neither the page nor the redirect are API operations.

- ``GET /`` answers ``307 Temporary Redirect`` to ``/ui`` (with the proxy prefix, if any):
  temporary so that browsers do not keep it for good and ``/`` stays free for another use.
- ``GET /ui`` answers the page; ``GET /ui/app.js`` and ``GET /ui/styles.css`` the two static
  files. Only these names exist (a fixed table, no file system lookup by the requested name),
  so any other name, path traversal included, is the usual 404 Problem Details.
- Query parameters are refused with 422, as in every route without parameters (RN-41).
- The page and its files also answer ``HEAD`` (same status and headers, no body); ``/`` and
  every other method stay ``GET`` only.

`UiSecurityHeadersMiddleware` adds the security headers to every response under ``/ui``
(errors included) and only there: ``/docs`` loads the Swagger UI from a CDN and would break
under a ``'self'`` policy.
"""

from importlib.resources import files
from typing import Final

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from conciliacao.api.dependencies import reject_query_parameters

UI_PATH: Final = "/ui"

CONTENT_SECURITY_POLICY: Final = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)
"""Everything from the page's own origin only: no inline script or style, no ``eval``, no
plugin, no ``<base>``, no native form submission (the forms are sent by the script) and no
framing (clickjacking)."""

UI_SECURITY_HEADERS: Final = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

_STATIC = files("conciliacao.api").joinpath("static")
_PAGE: Final = _STATIC.joinpath("index.html").read_bytes()
_ASSETS: Final = {
    name: (_STATIC.joinpath(name).read_bytes(), media_type)
    for name, media_type in (
        ("app.js", "text/javascript; charset=utf-8"),
        ("styles.css", "text/css; charset=utf-8"),
    )
}
"""The only static files, read once at import: a missing file fails the start of the API."""

router = APIRouter(include_in_schema=False, dependencies=[Depends(reject_query_parameters)])


@router.get("/")
def root(request: Request) -> RedirectResponse:
    """Send the browser to the interface (307: temporary, the method is kept)."""
    prefix = str(request.scope.get("root_path", ""))
    return RedirectResponse(f"{prefix}{UI_PATH}", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@router.api_route(UI_PATH, methods=["GET", "HEAD"])
def page() -> Response:
    """The single page of the interface."""
    return Response(_PAGE, media_type="text/html; charset=utf-8")


@router.api_route(UI_PATH + "/{name}", methods=["GET", "HEAD"])
def asset(name: str) -> Response:
    """One of the static files of the page, by its exact name.

    Raises:
        HTTPException: Any other name (HTTP 404).
    """
    found = _ASSETS.get(name)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    content, media_type = found
    return Response(content, media_type=media_type)


def _route_path(scope: Scope) -> str:
    """The path of the request without the proxy prefix (``root_path``), if it has one."""
    path = str(scope["path"])
    root_path = str(scope.get("root_path", ""))
    if root_path and path.startswith(root_path + "/"):
        return path[len(root_path) :]
    return path


def is_ui_path(path: str) -> bool:
    """True for ``/ui`` and anything below it; false for ``/uix`` or ``/docs``."""
    return path == UI_PATH or path.startswith(UI_PATH + "/")


class UiSecurityHeadersMiddleware:
    """Add `UI_SECURITY_HEADERS` to the responses of the interface, and only to them."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_ui_path(_route_path(scope)):
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in UI_SECURITY_HEADERS.items():
                    headers[name] = value
            await send(message)

        await self._app(scope, receive, send_with_headers)
