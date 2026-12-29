import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Annotated, Any
from uuid import uuid4

from app.routers import (
    alerts,
    analysis,
    audit,
    auth,
    cases,
    clusters,
    correlations,
    datasets,
    graph,
    investigations,
    models,
    patterns,
    stats,
)
from app.security.auth import Principal, get_current_user, require_roles
from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.exceptions import HTTPException

docs_enabled = os.getenv("NIRIKSHAK_ENABLE_DOCS") == "1"
origins = os.getenv(
    "NIRIKSHAK_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
)
allow_origins = [origin.strip() for origin in origins.split(",") if origin.strip()]
if "*" in allow_origins:
    raise ValueError("Configure explicit CORS origins")

app = FastAPI(
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    title="NIRIKSHAK AI - Bitcoin Transaction Intelligence API",
    description="Offline AI-powered Bitcoin transaction investigation & traffic analysis platform backend (SIH26146).",
    version="0.1.0",
)

# Configure CORS for local development
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Content-SHA256", "X-Case-Snapshot-SHA256"],
)


protected = [Depends(get_current_user)]
app.include_router(auth.router, prefix="/api/auth", tags=["Authentication"])
app.include_router(audit.router, prefix="/api/audit", tags=["Audit"], dependencies=protected)
app.include_router(cases.router, prefix="/api/cases", tags=["Cases"], dependencies=protected)
app.include_router(datasets.router, prefix="/api/datasets", tags=["Datasets"], dependencies=protected)
app.include_router(stats.router, prefix="/api", tags=["Stats"], dependencies=protected)
app.include_router(analysis.router, prefix="/api/analysis", tags=["Analysis"], dependencies=protected)
app.include_router(alerts.router, prefix="/api/alerts", tags=["Alerts"], dependencies=protected)
app.include_router(graph.router, prefix="/api/graph", tags=["Graph"], dependencies=protected)
app.include_router(
    investigations.router, prefix="/api/investigations", tags=["Investigations"], dependencies=protected
)
app.include_router(clusters.router, prefix="/api/clusters", tags=["Clusters"], dependencies=protected)
app.include_router(
    correlations.router, prefix="/api/correlations", tags=["Correlations"], dependencies=protected
)
app.include_router(models.router, prefix="/api/model", tags=["Model Analytics"], dependencies=protected)
app.include_router(patterns.router, prefix="/api/patterns", tags=["Patterns"], dependencies=protected)


@app.middleware("http")
async def security_headers_and_timeout(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    timeout = min(
        max(float(os.getenv("NIRIKSHAK_REQUEST_TIMEOUT_SECONDS", "300")), 1.0),
        900.0,
    )
    try:
        response = await asyncio.wait_for(call_next(request), timeout=timeout)
    except TimeoutError:
        response = JSONResponse(
            status_code=504, content={"detail": "Request timed out"}
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'self'; object-src 'none'"
    )
    return response


@app.get("/")
def read_root(
    _: Annotated[Principal, Depends(get_current_user)],
) -> dict[str, str]:
    return {
        "service": "NIRIKSHAK AI Backend",
        "problem_statement": "SIH26146 - AI-Powered Monitoring & Analysis of Bitcoin Transaction Traffic",
        "status": "active",
        "version": "0.1.0",
    }


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "nirikshak-backend", "version": "0.1.0"}


@app.get("/health")
def legacy_health(
    _: Annotated[Principal, Depends(get_current_user)],
) -> dict[str, str]:
    return health_check()


if docs_enabled:
    @app.get("/openapi.json", dependencies=[Depends(require_roles("admin"))])
    def openapi_schema() -> dict[str, Any]:
        return app.openapi()

    @app.get("/docs", dependencies=[Depends(require_roles("admin"))])
    @app.get("/redoc", dependencies=[Depends(require_roles("admin"))])
    def local_docs() -> HTMLResponse:
        return HTMLResponse(
            "<!doctype html><html><head><title>NIRIKSHAK API</title></head>"
            "<body><h1>NIRIKSHAK API schema</h1>"
            "<p><a href='/openapi.json'>Open the authenticated OpenAPI schema</a></p>"
            "</body></html>"
        )


def server_error(request: Request, exc: Exception) -> JSONResponse:
    """Log failure details with a correlation ID and return a generic response."""
    request_id = uuid4().hex
    logging.getLogger(__name__).error(
        "Server error for %s request, ID %s", request.method, request_id, exc_info=exc
    )
    return JSONResponse(
        status_code=500,
        headers={"X-Request-ID": request_id},
        content={"detail": "Internal server error", "request_id": request_id},
    )


@app.exception_handler(HTTPException)
async def handle_http_error(request: Request, exc: HTTPException):
    if exc.status_code >= 500:
        return server_error(request, exc)
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def handle_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Do not echo attacker-supplied values from Pydantic validation errors."""
    return JSONResponse(
        status_code=422, content={"detail": "Invalid request parameters"}
    )


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    return server_error(request, exc)
