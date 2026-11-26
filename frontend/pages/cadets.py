from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from frontend.pages.common import render_page, require_role

router = APIRouter()

@router.get("/cadets", response_class=HTMLResponse)
def cadets_roster(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "cadets/roster.html", "cadets/roster.json")

@router.get("/cadets/{cadet_id}", response_class=HTMLResponse)
def cadet_twin(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT"])
    if guard:
        return guard
    return render_page(request, "cadets/twin.html", f"cadets/{cadet_id}.json")

@router.get("/me", response_class=HTMLResponse)
def cadet_my_twin(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET"])
    if guard:
        return guard
    return render_page(request, "cadets/twin.html", "cadets/me.json")

@router.get("/cadets/{cadet_id}/academics", response_class=HTMLResponse)
def cadet_academics(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "ANO", "CO", "PARENT"])
    if guard:
        return guard
    return render_page(request, "cadets/academics.html", f"cadets/{cadet_id}_academics.json")

@router.get("/cadets/{cadet_id}/achievements", response_class=HTMLResponse)
def cadet_achievements(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "achievements/list.html", f"cadets/{cadet_id}_achievements.json")

@router.get("/cadets/{cadet_id}/rank", response_class=HTMLResponse)
def cadet_rank_history(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "cadets/rank.html", f"cadets/{cadet_id}_rank.json")

@router.get("/achievements", response_class=HTMLResponse)
def achievements_list(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "achievements/list.html", "achievements/list.json")
