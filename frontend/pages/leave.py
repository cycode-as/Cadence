"""Thin FastAPI router for leave pages."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import load_fixture, render_page, require_role

router = APIRouter()


@router.get("/leave/apply", response_class=HTMLResponse)
def leave_apply(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET"])
    if guard:
        return guard
    return render_page(request, "leave/apply.html", "leave/apply.json")


@router.get("/leave", response_class=HTMLResponse)
def leave_queue(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "leave/queue.html", "leave/queue.json")


@router.get("/leave/{leave_id}", response_class=HTMLResponse)
def leave_detail(request: Request, leave_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    data = load_fixture("leave/detail.json")
    leave = dict(data["leave"])
    leave["id"] = leave_id
    return render_page(request, "leave/detail.html", "leave/detail.json", extra={"leave": leave})


@router.get("/fragments/leave/queue", response_class=HTMLResponse)
def fragment_leave_queue(request: Request) -> HTMLResponse:
    return render_page(request, "fragments/leave/queue.html", "leave/queue.json")
