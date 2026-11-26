"""Parent portal router"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from frontend.pages.common import render_page, require_role

router = APIRouter()

@router.get("/parent", response_class=HTMLResponse)
def parent_dashboard(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/dashboard.html", "parent/dashboard.json")

@router.get("/parent/children", response_class=HTMLResponse)
def parent_children(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/children.html", "parent/dashboard.json")

@router.get("/parent/child/{child_id}", response_class=HTMLResponse)
def parent_child_twin(request: Request, child_id: str) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/child_twin.html", f"parent/child_{child_id}.json")

@router.get("/parent/child/{child_id}/sharing", response_class=HTMLResponse)
def parent_child_sharing(request: Request, child_id: str) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/sharing.html", f"parent/sharing_{child_id}.json")

@router.get("/parent/child/{child_id}/consents", response_class=HTMLResponse)
def parent_child_consents(request: Request, child_id: str) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/consents.html", f"parent/consents_{child_id}.json")

@router.get("/parent/consents", response_class=HTMLResponse)
def parent_all_consents(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/consents.html", "parent/consents_all.json")

@router.get("/parent/notifications", response_class=HTMLResponse)
def parent_notifications(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/notifications.html", "parent/notifications.json")
