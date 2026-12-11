"""Router for NCC community service and social service activities."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, load_fixture, render_404, render_page, require_role

router = APIRouter()


@router.get("/service", response_class=HTMLResponse)
def service_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "service/index.html", "service/index.json")


@router.get("/service/{activity_id}", response_class=HTMLResponse)
def service_detail(request: Request, activity_id: str) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    data = load_fixture("service/index.json")
    found = next((a for a in data.get("activities", []) if a.get("id") == activity_id), None)
    if not found:
        return render_404(request, f"Service activity '{activity_id}' not found.")
    return render_page(request, "service/index.html", "service/index.json", extra={"selected_activity": found})
