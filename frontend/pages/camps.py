"""Router for NCC camps, location maps, registration, and nominations."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import (
    fixture_exists,
    load_fixture,
    render_404,
    render_page,
    require_role,
)

router = APIRouter()


def _load_camp_context(camp_id: str) -> dict[str, Any] | None:
    if fixture_exists(f"camps/{camp_id}.json"):
        return load_fixture(f"camps/{camp_id}.json")
    index_data = load_fixture("camps/index.json")
    for camp in index_data.get("camps", []):
        if camp.get("id") == camp_id:
            fallback = load_fixture("camps/atc-2026-dehradun.json")
            fallback["camp"] = camp
            return fallback
    return None


@router.get("/camps", response_class=HTMLResponse)
def camps_index(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "camps/index.html", "camps/index.json")


@router.get("/camps/nominations", response_class=HTMLResponse)
def camps_nominations_overview(request: Request) -> HTMLResponse:
    guard = require_role(request, ["JUO", "ANO", "CO"])
    if guard:
        return guard
    data = load_fixture("camps/atc-2026-dehradun.json")
    return render_page(request, "camps/nominations.html", extra=data)


@router.get("/camps/{camp_id}", response_class=HTMLResponse)
def camp_detail(request: Request, camp_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    ctx = _load_camp_context(camp_id)
    if not ctx:
        return render_404(request, f"Camp '{camp_id}' was not found.")
    return render_page(request, "camps/atc-2026-dehradun.html", extra=ctx)


@router.get("/camps/{camp_id}/register", response_class=HTMLResponse)
def camp_register(request: Request, camp_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO"])
    if guard:
        return guard
    ctx = _load_camp_context(camp_id)
    if not ctx:
        return render_404(request, f"Camp '{camp_id}' was not found.")
    return render_page(request, "camps/register.html", extra=ctx)


@router.get("/camps/{camp_id}/nominations", response_class=HTMLResponse)
def camp_nominations(request: Request, camp_id: str) -> HTMLResponse:
    guard = require_role(request, ["JUO", "ANO", "CO"])
    if guard:
        return guard
    ctx = _load_camp_context(camp_id)
    if not ctx:
        return render_404(request, f"Camp '{camp_id}' was not found.")
    return render_page(request, "camps/nominations.html", extra=ctx)
