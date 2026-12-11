"""Thin FastAPI router for reports."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import render_page, require_role

router = APIRouter()


@router.get("/reports", response_class=HTMLResponse)
def reports_index(request: Request) -> HTMLResponse:
    guard = require_role(request, ["JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "reports/index.html", "reports/index.json")
