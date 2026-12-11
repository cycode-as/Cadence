"""Router for NCC uniform and equipment stores."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, render_page, require_role

router = APIRouter()


@router.get("/stores", response_class=HTMLResponse)
def stores_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "stores/index.html", "stores/index.json")
