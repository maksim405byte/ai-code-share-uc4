from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.config import settings
from api.routers import (
    actors,
    ai_share,
    effectiveness,
    exports,
    exports_effectiveness,
    health,
    metadata,
)

app = FastAPI(title="AI Code Share API (UC-4 + FR-4)", version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _error(status_code: int, code: str, message: str, details=None, headers=None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "details": details},
        headers=headers,
    )


def _allow_header_for(request: Request) -> str | None:
    """Compute Allow header for a 405 based on routes matching the path."""
    path = request.url.path
    methods: set[str] = set()
    for route in app.routes:
        route_path = getattr(route, "path", None)
        if route_path is None:
            continue
        # match exact or with path params
        if route_path == path or _path_matches(route_path, path):
            for m in getattr(route, "methods", None) or ():
                if m != "HEAD":
                    methods.add(m)
    if not methods:
        return None
    methods.add("OPTIONS")
    return ", ".join(sorted(methods))


def _path_matches(route_path: str, actual: str) -> bool:
    """Грубое сопоставление шаблона /a/{id}/b с /a/123/b."""
    rp = route_path.strip("/").split("/")
    ap = actual.strip("/").split("/")
    if len(rp) != len(ap):
        return False
    for r, a in zip(rp, ap):
        if r.startswith("{") and r.endswith("}"):
            continue
        if r != a:
            return False
    return True


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    headers = dict(getattr(exc, "headers", None) or {})
    if exc.status_code == 405:
        # Starlette не всегда кладёт Allow в exc.headers — считаем сами.
        if not any(k.lower() == "allow" for k in headers):
            allow = _allow_header_for(request)
            if allow:
                headers["Allow"] = allow
    return _error(
        status_code=exc.status_code,
        code=f"HTTP_{exc.status_code}",
        message=str(exc.detail),
        details=None,
        headers=headers or None,
    )


def _jsonable(value):
    """Рекурсивно привести значение к JSON-сериализуемому виду."""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.decode("utf-8", errors="replace")
    if isinstance(value, Exception):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for err in exc.errors():
        errors.append({
            "loc": list(err.get("loc", [])),
            "msg": err.get("msg", ""),
            "type": err.get("type", ""),
            "ctx": _jsonable(err.get("ctx")),
            "input": _jsonable(err.get("input")),
        })
    return _error(
        status_code=422,
        code="VALIDATION_ERROR",
        message="Request validation failed",
        details={"errors": errors},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return _error(
        status_code=500,
        code="INTERNAL_ERROR",
        message="Internal server error",
        details=None,
    )


app.include_router(health.router)
app.include_router(metadata.router, prefix=settings.api_prefix)
app.include_router(ai_share.router, prefix=settings.api_prefix)
app.include_router(exports.router, prefix=settings.api_prefix)
app.include_router(actors.router, prefix=settings.api_prefix)
app.include_router(effectiveness.router, prefix=settings.api_prefix)
app.include_router(exports_effectiveness.router, prefix=settings.api_prefix)