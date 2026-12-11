"""Shared template, formatting, role-guard, and fixture helpers for frontend routers."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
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
AUTH_ROLES = ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"]
ALL_LOGGED_IN_ROLES = ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT"]
ALL_ROLES = ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT", "GUEST"]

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

# Single source of truth for route access control
ROUTE_ACCESS: dict[str, list[str]] = {
    # Public routes
    "/": ALL_ROLES,
    "/guest": ALL_ROLES,
    "/login": ALL_ROLES,
    "/exam-resources": ALL_ROLES,
    "/errors/*": ALL_ROLES,

    # Auth flows
    "/mfa/verify": ["ANO", "CO"],
    "/mfa/setup": ["ANO", "CO"],
    "/change-password": ALL_LOGGED_IN_ROLES,

    # Dashboards
    "/dashboard": ALL_LOGGED_IN_ROLES,
    "/dashboard/cadet": ["CADET"],
    "/dashboard/leader": ["CADET_LEADER"],
    "/dashboard/juo": ["JUO"],
    "/dashboard/ano": ["ANO"],
    "/dashboard/co": ["CO"],

    # Attendance
    "/attendance/sheet/*": ["CADET_LEADER", "JUO", "ANO"],
    "/attendance/review": ["CADET_LEADER", "JUO", "ANO", "CO"],
    "/attendance/history": AUTH_ROLES,

    # Leave
    "/leave/apply": ["CADET"],
    "/leave": AUTH_ROLES,
    "/leave/*": AUTH_ROLES,

    # Notices
    "/notices": ALL_LOGGED_IN_ROLES,
    "/notices/new": ["JUO", "ANO", "CO"],

    # Reports & Analytics
    "/reports": ["JUO", "ANO", "CO"],
    "/api/analytics/*": ["CADET_LEADER", "JUO", "ANO", "CO"],

    # Cadet records & digital twin
    "/me": ["CADET"],
    "/cadets": ["CADET_LEADER", "JUO", "ANO", "CO"],
    "/cadets/*/academics": ["CADET", "ANO", "CO", "PARENT"],
    "/cadets/*/achievements": AUTH_ROLES,
    "/cadets/*/rank": ["ANO"],
    "/cadets/*": ALL_LOGGED_IN_ROLES,
    "/achievements": AUTH_ROLES,

    # Training & Camps
    "/training": AUTH_ROLES,
    "/training/*": AUTH_ROLES,
    "/camps": AUTH_ROLES,
    "/camps/nominations": ["JUO", "ANO", "CO"],
    "/camps/*/nominations": ["JUO", "ANO", "CO"],
    "/camps/*/register": ["CADET", "CADET_LEADER", "JUO", "ANO"],
    "/camps/*": AUTH_ROLES,

    # Exams, Certificates, Events, Service, Stores, Welfare, Promotions
    "/exams": AUTH_ROLES,
    "/exams/results": ["ANO", "CO"],
    "/exams/*": AUTH_ROLES,
    "/certificates": AUTH_ROLES,
    "/certificates/*": AUTH_ROLES,
    "/events": AUTH_ROLES,
    "/events/*": AUTH_ROLES,
    "/service": AUTH_ROLES,
    "/service/*": AUTH_ROLES,
    "/stores": AUTH_ROLES,
    "/welfare": AUTH_ROLES,
    "/discipline": AUTH_ROLES,
    "/promotions": AUTH_ROLES,
    "/promotions/*": AUTH_ROLES,

    # Admin
    "/admin/*": ["ANO", "CO"],

    # Parent portal
    "/parent": ["PARENT"],
    "/parent/*": ["PARENT"],

    # Fragments & Dev
    "/fragments/*": ALL_ROLES,
    "/dev/*": ALL_ROLES,
}

_REL_DATE_RE = re.compile(r"__REL_DATE_([+-]?\d+)d__")
_REL_TS_RE = re.compile(r"__REL_TS_([+-]?\d+)([dh])__")


def _resolve_dynamic_tokens(obj: Any, now_ist: datetime | None = None) -> Any:
    """Recursively replace relative date/year placeholders in loaded JSON fixtures."""
    if now_ist is None:
        now_ist = datetime.now(IST_ZONE)
    now_utc = now_ist.astimezone(timezone.utc)

    if isinstance(obj, dict):
        return {k: _resolve_dynamic_tokens(v, now_ist) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_resolve_dynamic_tokens(item, now_ist) for item in obj]
    if isinstance(obj, str):
        val = obj
        val = val.replace("__YEAR__", str(now_ist.year))
        val = val.replace("__PREV_YEAR__", str(now_ist.year - 1))
        val = val.replace("__NEXT_YEAR__", str(now_ist.year + 1))
        val = _REL_DATE_RE.sub(
            lambda m: (now_ist + timedelta(days=int(m.group(1)))).strftime("%Y-%m-%d"),
            val,
        )
        val = _REL_TS_RE.sub(
            lambda m: (
                now_utc
                + (
                    timedelta(days=int(m.group(1)))
                    if m.group(2) == "d"
                    else timedelta(hours=int(m.group(1)))
                )
            ).strftime("%Y-%m-%dT%H:%M:%SZ"),
            val,
        )
        return val
    return obj


def _match_pattern(path: str, pattern: str) -> bool:
    if pattern == path:
        return True
    if "*" not in pattern:
        return False
    regex = "^" + re.escape(pattern).replace(r"\*", "[^/]+") + "$"
    # Allow /* suffix to also match multi-segment paths when pattern ends with /*
    if pattern.endswith("/*") and pattern.count("*") == 1:
        prefix = pattern[:-2]
        return path == prefix or path.startswith(prefix + "/")
    return bool(re.match(regex, path))


def check_role_access(path: str, role: str) -> bool:
    """Check if the given role is allowed to access the path."""
    if path in ROUTE_ACCESS:
        return role in ROUTE_ACCESS[path]
    # Check specific patterns before catch-all patterns
    for pattern in sorted(ROUTE_ACCESS.keys(), key=lambda p: (p.count("*"), -len(p))):
        if _match_pattern(path, pattern):
            return role in ROUTE_ACCESS[pattern]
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
        normalized = str(value).replace("Z", "+00:00")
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
    """Load a mock JSON context fixture from fixtures/mock_context/ using utf-8-sig."""
    target = FIXTURES_DIR / relative_path
    with target.open("r", encoding="utf-8-sig") as fh:
        data = json.load(fh)
    return _resolve_dynamic_tokens(data)


def fixture_exists(relative_path: str) -> bool:
    """Return True if a fixture file exists inside fixtures/mock_context/."""
    return (FIXTURES_DIR / relative_path).is_file()


def load_fixture_with_fallback(primary: str, fallback: str | None = None) -> dict[str, Any] | None:
    """Load primary fixture, falling back to fallback path if missing, or None."""
    if fixture_exists(primary):
        return load_fixture(primary)
    if fallback and fixture_exists(fallback):
        return load_fixture(fallback)
    return None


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
        "contingent": shared.get("contingent", {}),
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
    """Render a Jinja2 template preserving unified identity/nav from shared context."""
    ctx, role, should_persist = build_base_context(request)
    protected_keys = {"request", "user", "nav_items", "bell", "csrf_token", "current_path", "dev_mode", "current_dev_role", "contingent"}
    if fixture_name:
        fixture_data = load_fixture(fixture_name)
        for key, value in fixture_data.items():
            if key not in protected_keys:
                ctx[key] = value
    if extra:
        ctx.update(extra)
    response = templates.TemplateResponse(request=request, name=template_name, context=ctx, status_code=status_code)
    if should_persist:
        response.set_cookie("dev_role", role, httponly=False, samesite="lax")
    return response


def render_404(request: Request, message: str = "The requested record was not found.") -> HTMLResponse:
    """Render the standard 404 error template."""
    return render_page(
        request,
        "errors/404.html",
        "errors/404.json",
        extra={"message": message},
        status_code=404,
    )
