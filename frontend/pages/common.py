"""Shared template, formatting, and fixture helpers for frontend routers."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

FRONTEND_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = FRONTEND_DIR / "templates"
STATIC_DIR = FRONTEND_DIR / "static"
FIXTURES_DIR = FRONTEND_DIR / "fixtures" / "mock_context"

VALID_ROLES = {"CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT", "GUEST"}
ROLE_DASHBOARD_MAP = {
    "CADET": "/dashboard/cadet",
    "CADET_LEADER": "/dashboard/leader",
    "JUO": "/dashboard/juo",
    "ANO": "/dashboard/ano",
    "CO": "/dashboard/co",
    "PARENT": "/parent",
    "GUEST": "/",
}
IST_ZONE = ZoneInfo("Asia/Kolkata")

# Route access control: maps route patterns to allowed roles
ROUTE_ACCESS = {
    # Public routes
    "/": ["GUEST", "CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    "/login": ["GUEST", "CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    "/mfa/verify": ["ANO", "CO"],
    "/mfa/setup": ["ANO", "CO"],
    "/exam-resources": ["GUEST", "CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT"],
    "/errors/*": ["GUEST", "CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    
    # Dashboards
    "/dashboard": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    "/dashboard/cadet": ["CADET"],
    "/dashboard/leader": ["CADET_LEADER"],
    "/dashboard/juo": ["JUO"],
    "/dashboard/ano": ["ANO"],
    "/dashboard/co": ["CO"],
    
    # Attendance
    "/attendance/sheet/*": ["CADET_LEADER", "JUO", "ANO"],
    "/attendance/review": ["CADET_LEADER", "JUO", "ANO"],
    "/attendance/history": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    
    # Leave
    "/leave/apply": ["CADET"],
    "/leave/*": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    "/leave": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    
    # Notices
    "/notices": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT"],
    "/notices/new": ["JUO", "ANO", "CO"],
    
    # Reports
    "/reports": ["JUO", "ANO", "CO"],
    
    # Admin
    "/admin/*": ["ANO", "CO"],
    "/change-password": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
    
    
    # Parent portal
    "/parent": ["PARENT"],
    "/parent/*": ["PARENT"],
    # Dev routes
    "/dev/*": ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"],
}


def check_role_access(path: str, role: str) -> bool:
    """Check if the given role is allowed to access the path."""
    # Try exact match first
    if path in ROUTE_ACCESS:
        return role in ROUTE_ACCESS[path]
    
    # Try wildcard matches
    for pattern, allowed_roles in ROUTE_ACCESS.items():
        if "*" in pattern:
            prefix = pattern.replace("/*", "")
            if path.startswith(prefix):
                return role in allowed_roles
    
    # Default deny for unspecified routes
    return False


def require_role(request: Request, allowed_roles: list[str]) -> HTMLResponse | None:
    """Return 403 page if current role is not in allowed_roles, else None."""
    _, role, _ = build_base_context(request)
    if role not in allowed_roles:
        return render_page(request, "errors/403.html", "errors/403.json", status_code=403)
    return None


def format_ist(value: str | None, fmt: str = "%d %b %Y, %I:%M %p IST") -> str:
    """Convert an ISO-8601 UTC timestamp string to IST display format."""
    if not value:
        return "—"
    try:
        normalized = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ist_dt = dt.astimezone(IST_ZONE)
        return ist_dt.strftime(fmt)
    except (ValueError, AttributeError):
        return str(value) if value else "—"



templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["format_ist"] = format_ist

# Shared mutable dev state for live WS simulation delta
dev_bell_delta = {"unread_notices": 0, "pending_actions": 0}


def load_fixture(relative_path: str) -> dict[str, Any]:
    """Load a mock JSON context fixture from fixtures/mock_context/."""
    target = FIXTURES_DIR / relative_path
    with target.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve_dev_role(request: Request) -> tuple[str, bool]:
    """Determine active dev role from ?role= query param or dev_role cookie."""
    q_role = request.query_params.get("role", "").upper()
    if q_role in VALID_ROLES:
        return q_role, True
    c_role = request.cookies.get("dev_role", "CADET_LEADER").upper()
    if c_role in VALID_ROLES:
        return c_role, False
    return "CADET_LEADER", False


def build_base_context(request: Request) -> tuple[dict[str, Any], str, bool]:
    """Build base template context using injected provider or mock fixtures."""
    provider = getattr(request.app.state, "context_provider", None)
    if callable(provider):
        ctx = provider(request)
        role = (ctx.get("user") or {}).get("role", "GUEST")
        return ctx, role, False

    shared = load_fixture("_shared.json")
    role, should_persist = resolve_dev_role(request)
    role_data = shared["roles"][role]
    bell = {
        "unread_notices": role_data["bell"]["unread_notices"] + dev_bell_delta["unread_notices"],
        "pending_actions": role_data["bell"]["pending_actions"] + dev_bell_delta["pending_actions"],
    }
    ctx = {
        "request": request,
        "user": role_data["user"],
        "nav_items": role_data["nav_items"],
        "bell": bell,
        "csrf_token": shared["csrf_token"],
        "current_path": request.url.path,
        "dev_mode": True,
        "current_dev_role": role,
    }
    return ctx, role, should_persist


def render_page(
    request: Request,
    template_name: str,
    fixture_name: str | None = None,
    extra: dict[str, Any] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Render a Jinja2 template with shared context and optional fixture/extras."""
    ctx, role, should_persist = build_base_context(request)
    if fixture_name:
        ctx.update(load_fixture(fixture_name))
    if extra:
        ctx.update(extra)
    response = templates.TemplateResponse(request=request, name=template_name, context=ctx, status_code=status_code)
    if should_persist:
        response.set_cookie("dev_role", role, httponly=False, samesite="lax")
    return response
