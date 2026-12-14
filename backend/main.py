"""Cadence NCC Operations Management Platform - Unified Backend + Frontend Application."""

# ruff: noqa: E402
import os
import sys
from contextlib import asynccontextmanager

# Ensure repository root is ahead of backend directory on sys.path
_backend_dir = os.path.abspath(os.path.dirname(__file__))
_repo_root = os.path.abspath(os.path.join(_backend_dir, ".."))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from frontend.pages.common import STATIC_DIR, templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.config import settings
from core.csrf import CSRFMiddleware, ensure_csrf_cookie
from core.security import InvalidTokenError, TokenExpiredError
from database.session import init_engine
from frontend_routes import _get_optional_user, _render_page
from frontend_routes import router as frontend_router
from modules.academics_exams.router import router as academics_exams_router
from modules.attendance.router import router as attendance_router
from modules.auth.router import router as auth_router
from modules.camps_training.router import router as camps_training_router
from modules.contract_api.router import router as contract_api_router
from modules.events_service.router import router as events_service_router
from modules.leave.router import router as leave_router
from modules.notices.router import router as notices_router
from modules.org.router import router as org_router
from modules.parent.router import router as parent_router
from modules.recognition.router import router as recognition_router
from modules.reports.router import router as reports_router
from modules.stores.router import router as stores_router
from modules.tasks.router import router as tasks_router
from modules.welfare.router import router as welfare_router
from realtime.websocket import router as ws_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifecycle events (schema ownership stays with Alembic)."""
    if not os.getenv("DATABASE_URL"):
        db_url = settings.database_url
        if db_url.startswith("sqlite:///./"):
            rel = db_url[len("sqlite:///./") :]
            db_url = f"sqlite:///{os.path.join(_backend_dir, rel)}"
        init_engine(db_url)
    yield


app = FastAPI(
    title=f"{settings.app_name} NCC Platform",
    description="Unit-level NCC Operations Management Platform",
    version="1.0.0",
    lifespan=lifespan,
)

# Middleware stack (outermost executes first)
app.add_middleware(CSRFMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static assets for integrated Jinja2 frontend
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(TokenExpiredError)
async def token_expired_handler(request: Request, exc: TokenExpiredError):
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "error": {
                "code": "UNAUTHENTICATED",
                "message": "Token has expired. Please refresh your session.",
                "details": {},
            },
            "detail": "Token has expired. Please refresh your session.",
        },
        headers={"WWW-Authenticate": "Bearer"},
    )


@app.exception_handler(InvalidTokenError)
async def invalid_token_handler(request: Request, exc: InvalidTokenError):
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "error": {
                "code": "UNAUTHENTICATED",
                "message": f"Invalid authentication token: {exc}",
                "details": {},
            },
            "detail": f"Invalid authentication token: {exc}",
        },
        headers={"WWW-Authenticate": "Bearer"},
    )


@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    accept = request.headers.get("accept", "").lower()
    is_api = (
        request.url.path.startswith("/api/")
        or request.headers.get("authorization", "").lower().startswith("bearer ")
        or "application/json" in accept
    )
    if not is_api and "text/html" in accept and request.headers.get("hx-request") != "true":
        try:
            from database.session import SessionLocal, get_engine

            get_engine()
            with SessionLocal() as db:
                user = _get_optional_user(request, db)
                if exc.status_code == 403:
                    return _render_page(
                        request,
                        "errors/403.html",
                        db,
                        user,
                        extra={"message": str(exc.detail)},
                        status_code=403,
                    )
                if exc.status_code == 404:
                    return _render_page(
                        request,
                        "errors/404.html",
                        db,
                        user,
                        extra={"message": str(exc.detail)},
                        status_code=404,
                    )
                return _render_page(
                    request,
                    "errors/500.html",
                    db,
                    user,
                    extra={"message": str(exc.detail)},
                    status_code=exc.status_code,
                )
        except Exception:
            csrf = ensure_csrf_cookie(request)
            tmpl = (
                "errors/403.html"
                if exc.status_code == 403
                else ("errors/404.html" if exc.status_code == 404 else "errors/500.html")
            )
            resp = templates.TemplateResponse(
                request=request,
                name=tmpl,
                context={
                    "request": request,
                    "user": {
                        "id": None,
                        "full_name": "Guest Visitor",
                        "role": "GUEST",
                        "rank": None,
                        "scope_type": "PUBLIC",
                        "scope_name": "Public Portal",
                    },
                    "nav_items": [],
                    "bell": {"unread_notices": 0, "pending_actions": 0},
                    "csrf_token": csrf,
                    "current_path": request.url.path,
                    "dev_mode": False,
                    "message": str(exc.detail),
                },
                status_code=exc.status_code,
            )
            ensure_csrf_cookie(request, resp)
            return resp

    code_map = {
        401: "UNAUTHENTICATED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        422: "VALIDATION",
        429: "RATE_LIMITED",
    }
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": code_map.get(exc.status_code, "HTTP_ERROR"),
                "message": str(exc.detail),
                "details": {},
            },
            "detail": exc.detail,
        },
        headers=getattr(exc, "headers", None),
    )


@app.get("/health", tags=["System"])
def health_check():
    """Health check endpoint for container and operational monitors."""
    return {
        "status": "healthy",
        "app": settings.app_name,
        "environment": settings.app_env,
    }


# Include Routers
app.include_router(auth_router)
app.include_router(org_router)
app.include_router(contract_api_router)
app.include_router(camps_training_router)
app.include_router(academics_exams_router)
app.include_router(recognition_router)
app.include_router(events_service_router)
app.include_router(stores_router)
app.include_router(welfare_router)
app.include_router(parent_router)
app.include_router(frontend_router)
app.include_router(attendance_router)
app.include_router(leave_router)
app.include_router(notices_router)
app.include_router(tasks_router)
app.include_router(reports_router)
app.include_router(ws_router)
