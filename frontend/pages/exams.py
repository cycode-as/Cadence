"""Router for NCC A/B/C certificate exams management."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, render_page, require_role

router = APIRouter()


@router.get("/exams", response_class=HTMLResponse)
def exams_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "exams/index.html", "exams/index.json")


@router.get("/exams/register", response_class=HTMLResponse)
def exams_register(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "exams/index.html", "exams/index.json", extra={"active_tab": "register"})


@router.get("/exams/results", response_class=HTMLResponse)
def exams_results(request: Request) -> HTMLResponse:
    guard = require_role(request, ["ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "exams/index.html", "exams/index.json", extra={"active_tab": "results"})
