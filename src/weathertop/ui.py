"""The UI server (docs/ui.md): serves the built web app (ui/dist).

- **Deep links:** a path with no file of its own (/rates, /providers/openai/models/gpt-4o) gets index.html, and
  the app routes in the browser. A path with an extension (an old hashed asset after a deploy) or an API path
  stays a 404.
- **Security headers** on every response, with a CSP that allows only our own scripts, styles, fonts and
  calls (inline styles are allowed: Radix and the API reference add them).
- **Caching:** hashed assets (/assets/*) are immutable; index.html is revalidated, so a deploy shows at once.
- **The API on the same origin.** An Ingress can send the API's paths to the API. Where there's none (Compose,
  Kind's port-forward), `api_url` makes this server forward them, so the browser still calls its own origin
  and there's no CORS.
- **Link previews.** Open Graph needs absolute URLs, and the host is the deployment's own, so index.html says
  `__WEATHERTOP_ORIGIN__` and `__WEATHERTOP_URL__` and this server fills in the origin the page was asked for
  (X-Forwarded-Proto, else the connection's scheme, and the Host header) and the page's own URL.
- **For AI agents:** /llms.txt (an index, relative links) and /skill.md, the agent skill
  (skills/weathertop/SKILL.md). The build writes the skill's URLs as `__WEATHERTOP_ORIGIN__` (ui/vite.config.ts),
  filled in here the same way, so an agent is pointed at the deployment it got the skill from.
- **The source code link** (`source_url`, WEATHERTOP_UI_SOURCE_URL; the public repository by default) is filled
  in as `__WEATHERTOP_SOURCE_URL__`: in index.html's `weathertop:source-url` meta tag, which the app reads for its
  header and footer links and the skill's install command, and in the skill and llms.txt. Empty shows none: the
  app hides the links, and the lines that name it are left out of the skill and llms.txt.
- **Branding.** The app loads /branding/theme.css after its own stylesheet (ui/src/index.css). With
  `branding_dir` that path is served from the deployment's directory instead of the built default, so a
  deployment restyles the app without rebuilding it. Same origin, so the CSP is unchanged.

`python -m weathertop ui` runs it (WEATHERTOP_UI_DIR, WEATHERTOP_UI_API_URL, WEATHERTOP_UI_BRANDING_DIR,
WEATHERTOP_UI_SOURCE_URL).
It holds no state, so it can run more than one replica and roll freely, unlike the API with its single
collector process.
"""

from __future__ import annotations

import contextlib
import html
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The source code the UI links to, unless a deployment names its own or none (ui/src/lib/source.ts has the same).
PUBLIC_SOURCE_URL = "https://github.com/blakemartz/weathertop"
_SOURCE_URL = re.compile(r"https?://[^\s\"'<>]+")
# Served with the placeholders filled in: the app's page, and the files for agents.
_FILLED = {"skill.md": "text/markdown; charset=utf-8", "llms.txt": "text/plain; charset=utf-8"}

# The API's paths: forwarded when api_url is set, and never answered with index.html.
API_PATHS = ("v1", "openapi.json", "healthz", "readyz", "docs", "redoc")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
       "frame-ancestors 'none'")

SECURITY_HEADERS = {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
    "x-frame-options": "DENY",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), interest-cohort=()",
    "cross-origin-opener-policy": "same-origin",
}

# Hop-by-hop headers, and ones the server sets itself: not copied between the browser and the API.
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade", "host", "content-length", "content-encoding"}


def _is_api(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in API_PATHS)


_HOST = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?|\[[0-9A-Fa-f:.]+\](:[0-9]{1,5})?")


def _filled(page: bytes, scope: Scope, source_url: str, is_html: bool) -> bytes:
    """A page with its placeholders filled: the origin asked for, the page's own URL, and the source code URL.
    Without a source URL, an HTML page gets an empty value and a text file loses the lines that name it."""
    headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    proto = headers.get("x-forwarded-proto", "").split(",")[0].strip() or scope.get("scheme", "http")
    host = headers.get("host", "")
    origin = f"{proto}://{host}" if proto in ("http", "https") and _HOST.fullmatch(host) else ""
    url = origin + html.escape(scope.get("path", "/"), quote=True)
    page = page.replace(b"__WEATHERTOP_URL__", url.encode()).replace(b"__WEATHERTOP_ORIGIN__", origin.encode())
    if not source_url and not is_html:
        kept = b"".join(line for line in page.splitlines(keepends=True) if b"__WEATHERTOP_SOURCE_URL__" not in line)
        return re.sub(rb"\n{3,}", b"\n\n", kept)  # no blank line left doubled where one was taken out
    source = html.escape(source_url, quote=True) if is_html else source_url
    return page.replace(b"__WEATHERTOP_SOURCE_URL__", source.encode())


class SPAStaticFiles(StaticFiles):
    def __init__(self, *args, source_url: str = PUBLIC_SOURCE_URL, **kwargs):
        super().__init__(*args, **kwargs)
        self.source_url = source_url

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except HTTPException as err:
            if err.status_code != 404 or Path(path).suffix or _is_api(path):
                raise
            response = await super().get_response("index.html", scope)
        if path.startswith("assets/"):
            response.headers["cache-control"] = "public, max-age=31536000, immutable"
        elif isinstance(response, FileResponse) and (response.media_type == "text/html" or path in _FILLED):
            is_html = response.media_type == "text/html"
            page = _filled(Path(response.path).read_bytes(), scope, self.source_url, is_html)
            response = Response(page, media_type="text/html" if is_html else _FILLED[path],
                                headers={"cache-control": "no-cache"})
        return response


class SecurityHeaders:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                have = {k.decode().lower() for k, _ in headers}
                for k, v in SECURITY_HEADERS.items():
                    if k not in have:
                        headers.append((k.encode(), v.encode()))
            await send(message)

        await self.app(scope, receive, with_headers)


class BrandingFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["cache-control"] = "no-cache"
        return response


def create_ui_app(static_dir: str | Path, api_url: str | None = None,
                  transport: httpx.AsyncBaseTransport | None = None,
                  branding_dir: str | Path | None = None, source_url: str = PUBLIC_SOURCE_URL) -> Starlette:
    """`source_url`: the source code the UI links to; empty for none."""
    static_dir = Path(static_dir)
    if source_url and not _SOURCE_URL.fullmatch(source_url):
        raise ValueError(f"WEATHERTOP_UI_SOURCE_URL must be an http(s) URL or empty, not {source_url!r}")
    client: httpx.AsyncClient | None = None

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        nonlocal client
        if api_url:
            client = httpx.AsyncClient(base_url=api_url, timeout=60.0, transport=transport)
        yield
        if client is not None:
            await client.aclose()

    async def healthz(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def forward(request: Request) -> Response:
        assert client is not None
        headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP}
        headers["x-forwarded-host"] = request.headers.get("host", "")
        try:
            upstream = await client.request(request.method, request.url.path, params=request.query_params,
                                            content=await request.body(), headers=headers)
        except httpx.HTTPError:
            return JSONResponse({"type": "about:blank", "title": "The API can't be reached", "status": 502,
                                 "code": "internal_error", "detail": "The UI server could not reach the API."},
                                status_code=502, media_type="application/problem+json")
        out = {k: v for k, v in upstream.headers.items() if k.lower() not in _HOP}
        return Response(upstream.content, status_code=upstream.status_code, headers=out)

    routes: list = [Route("/_ui/healthz", healthz)]
    if api_url:
        methods = ["GET", "POST", "HEAD", "OPTIONS"]
        for p in API_PATHS:
            routes += [Route(f"/{p}", forward, methods=methods), Route(f"/{p}/{{rest:path}}", forward, methods=methods)]
    if branding_dir and Path(branding_dir).is_dir():
        routes.append(Mount("/branding", BrandingFiles(directory=branding_dir)))
    if static_dir.is_dir():
        routes.append(Mount("/", SPAStaticFiles(directory=static_dir, html=True, source_url=source_url)))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(SecurityHeaders)
    return app
