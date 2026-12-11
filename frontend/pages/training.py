"""Router for NCC training schedule and syllabus progress."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, render_page, require_role

router = APIRouter()


@router.get("/training", response_class=HTMLResponse)
def training_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "training/index.html", "training/index.json")


@router.get("/training/schedule", response_class=HTMLResponse)
def training_schedule(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "training/index.html", "training/index.json", extra={"active_tab": "schedule"})


@router.get("/training/syllabus", response_class=HTMLResponse)
def training_syllabus(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "training/index.html", "training/index.json", extra={"active_tab": "syllabus"})
