"""Router for NCC unit events and calendar."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import AUTH_ROLES, load_fixture, render_404, render_page, require_role

router = APIRouter()


@router.get("/events", response_class=HTMLResponse)
def events_index(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "events/index.html", "events/index.json")


@router.get("/events/calendar", response_class=HTMLResponse)
def events_calendar(request: Request) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    return render_page(request, "events/index.html", "events/index.json", extra={"view": "calendar"})


@router.get("/events/{event_id}", response_class=HTMLResponse)
def event_detail(request: Request, event_id: str) -> HTMLResponse:
    guard = require_role(request, AUTH_ROLES)
    if guard:
        return guard
    data = load_fixture("events/index.json")
    found = next((ev for ev in data.get("events", []) if ev.get("id") == event_id), None)
    if not found:
        return render_404(request, f"Event '{event_id}' not found.")
    return render_page(request, "events/index.html", "events/index.json", extra={"selected_event": found})
