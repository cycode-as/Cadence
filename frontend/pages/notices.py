"""Thin FastAPI router for notices."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import render_page, require_role

router = APIRouter()


@router.get("/notices", response_class=HTMLResponse)
def notices_inbox(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT"])
    if guard:
        return guard
    return render_page(request, "notices/inbox.html", "notices/inbox.json")


@router.get("/notices/new", response_class=HTMLResponse)
def notices_create(request: Request) -> HTMLResponse:
    guard = require_role(request, ["JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "notices/create.html", "notices/create.json")


@router.get("/fragments/notices/list", response_class=HTMLResponse)
def fragment_notices_list(request: Request) -> HTMLResponse:
    return render_page(request, "fragments/notices/list.html", "notices/inbox.json")
