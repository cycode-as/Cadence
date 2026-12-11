"""Router for NCC cadet welfare and discipline records."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, render_page, require_role

router = APIRouter()


@router.get("/welfare", response_class=HTMLResponse)
def welfare_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "welfare/index.html", "welfare/index.json")


@router.get("/discipline", response_class=HTMLResponse)
def discipline_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "welfare/index.html", "welfare/index.json", extra={"focus_section": "discipline"})
