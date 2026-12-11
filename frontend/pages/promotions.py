"""Router for rank promotion proposals and confirmations."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, load_fixture, render_404, render_page, require_role

router = APIRouter()


@router.get("/promotions", response_class=HTMLResponse)
def promotions_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "promotions/index.html", "promotions/index.json")


@router.get("/promotions/{promo_id}", response_class=HTMLResponse)
def promotion_detail(request: Request, promo_id: str) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    data = load_fixture("promotions/index.json")
    found = next((p for p in data.get("proposals", []) if p.get("id") == promo_id), None)
    if not found:
        return render_404(request, f"Promotion proposal '{promo_id}' not found.")
    return render_page(request, "promotions/index.html", "promotions/index.json", extra={"selected_proposal": found})
