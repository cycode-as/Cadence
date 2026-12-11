"""Router for NCC certificates."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, load_fixture, render_404, render_page, require_role

router = APIRouter()


@router.get("/certificates", response_class=HTMLResponse)
def certificates_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "certificates/index.html", "certificates/index.json")


@router.get("/certificates/{cert_id}", response_class=HTMLResponse)
def certificate_detail(request: Request, cert_id: str) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    data = load_fixture("certificates/index.json")
    found = next((c for c in data.get("certificates", []) if c.get("id") == cert_id), None)
    if not found:
        return render_404(request, f"Certificate '{cert_id}' not found.")
    return render_page(request, "certificates/index.html", "certificates/index.json", extra={"selected_cert": found})
