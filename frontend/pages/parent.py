"""Parent portal router with child twin, visibility matrix, consents, and notifications."""

from __future__ import annotations

from datetime import datetime, timezone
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

# Mutable dev-mode overrides for visibility & consent workflow
_visibility_overrides: dict[str, dict[str, str]] = {}
_visibility_history_extra: dict[str, list[dict[str, Any]]] = {}
_consent_decisions: dict[str, dict[str, Any]] = {}


def _get_parent_child(child_id: str) -> dict[str, Any] | None:
    dash = load_fixture("parent/dashboard.json")
    for ch in dash.get("children", []):
        if ch.get("id") == child_id:
            return dict(ch)
    return None


def _build_sharing_context(child_id: str) -> dict[str, Any] | None:
    child_meta = _get_parent_child(child_id)
    if not child_meta:
        return None
    if fixture_exists(f"parent/sharing_{child_id}.json"):
        data = load_fixture(f"parent/sharing_{child_id}.json")
    else:
        data = load_fixture("parent/sharing_usr-kavya-singh-2025-0211.json")
        is_adult = not child_meta.get("is_minor", False)
        data["child"] = {
            "id": child_meta["id"],
            "cadet_no": child_meta["cadet_no"],
            "full_name": child_meta["full_name"],
            "is_adult": is_adult,
            "has_granted_sharing": not is_adult,
        }
        if is_adult:
            for sec in data["sections"]:
                sec["locked"] = True
                if sec["key"] not in {"attendance"}:
                    sec["current"] = "HIDDEN"

    overrides = _visibility_overrides.get(child_id, {})
    for sec in data["sections"]:
        if sec["key"] in overrides:
            sec["current"] = overrides[sec["key"]]

    if child_id in _visibility_history_extra:
        data["change_history"] = _visibility_history_extra[child_id] + list(data.get("change_history", []))
    return data


def update_child_visibility(child_id: str, updates: dict[str, str], actor: str) -> bool:
    """Apply dev-mode visibility matrix changes."""
    ctx = _build_sharing_context(child_id)
    if not ctx or ctx["child"].get("is_adult") and not ctx["child"].get("has_granted_sharing"):
        return False
    cur = _visibility_overrides.setdefault(child_id, {})
    hist = _visibility_history_extra.setdefault(child_id, [])
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for sec in ctx["sections"]:
        key = sec["key"]
        if key in updates and updates[key] in {"HIDDEN", "SUMMARY", "FULL"}:
            old_val = sec["current"]
            new_val = updates[key]
            if old_val != new_val:
                cur[key] = new_val
                hist.insert(0, {
                    "date": now_iso,
                    "section": sec["title"],
                    "from_level": old_val,
                    "to_level": new_val,
                    "by_whom": actor,
                })
    return True


def record_consent_decision(consent_id: str, decision: str, notes: str) -> None:
    _consent_decisions[consent_id] = {
        "response": decision,
        "responded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "response_notes": notes or ("Approved by parent" if decision == "APPROVED" else "Declined by parent"),
    }


def _get_consents_context(child_id: str | None = None) -> dict[str, Any]:
    data = load_fixture("parent/consents_all.json")
    pending = []
    responded = list(data.get("responded_consents", []))
    for item in data.get("pending_consents", []):
        if item["id"] in _consent_decisions:
            dec = _consent_decisions[item["id"]]
            responded.insert(0, {
                "id": item["id"],
                "child_id": item["child_id"],
                "child_name": item["child_name"],
                "title": item["title"],
                "response": dec["response"],
                "responded_at": dec["responded_at"],
                "response_notes": dec["response_notes"],
            })
        else:
            pending.append(item)
    if child_id:
        pending = [c for c in pending if c.get("child_id") == child_id]
        responded = [c for c in responded if c.get("child_id") == child_id]
    return {"pending_consents": pending, "responded_consents": responded}


@router.get("/parent", response_class=HTMLResponse)
def parent_dashboard(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    data = load_fixture("parent/dashboard.json")
    consents = _get_consents_context()
    data["pending_consents"] = consents["pending_consents"]
    return render_page(request, "parent/dashboard.html", extra=data)


@router.get("/parent/children", response_class=HTMLResponse)
def parent_children(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    data = load_fixture("parent/dashboard.json")
    return render_page(request, "parent/dashboard.html", extra=data)


@router.get("/parent/child/{child_id}", response_class=HTMLResponse)
def parent_child_twin(request: Request, child_id: str) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    child_meta = _get_parent_child(child_id)
    if not child_meta:
        return render_404(request, f"Linked ward '{child_id}' was not found.")
    twin = load_fixture("cadets/me.json")
    twin["cadet"].update({
        "id": child_meta["id"],
        "cadet_no": child_meta["cadet_no"],
        "full_name": child_meta["full_name"],
        "rank": child_meta["rank"],
        "age": child_meta["age"],
        "is_minor": child_meta["is_minor"],
        "company": child_meta["company"],
        "squad": child_meta["squad"],
    })
    sharing = _build_sharing_context(child_id)
    if sharing:
        vis_map = {s["key"]: s["current"] for s in sharing["sections"]}
        for sec in twin["sections"]:
            title_lower = sec["title"].lower()
            matched_key = next((k for k in vis_map if k in title_lower), None)
            if matched_key:
                sec["visibility"] = vis_map[matched_key]
                if sec["visibility"] == "HIDDEN":
                    sec["lock_reason"] = "Hidden by visibility setting"
                elif sec["visibility"] == "SUMMARY" and not sec.get("summary"):
                    sec["summary"] = "Summary available"
    return render_page(request, "cadets/twin.html", extra=twin)


@router.get("/parent/child/{child_id}/sharing", response_class=HTMLResponse)
def parent_child_sharing(request: Request, child_id: str) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    ctx = _build_sharing_context(child_id)
    if not ctx:
        return render_404(request, f"Linked ward '{child_id}' was not found.")
    return render_page(request, "parent/sharing.html", extra=ctx)


@router.get("/parent/child/{child_id}/consents", response_class=HTMLResponse)
def parent_child_consents(request: Request, child_id: str) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    if not _get_parent_child(child_id):
        return render_404(request, f"Linked ward '{child_id}' was not found.")
    return render_page(request, "parent/consents.html", extra=_get_consents_context(child_id))


@router.get("/parent/consents", response_class=HTMLResponse)
def parent_all_consents(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/consents.html", extra=_get_consents_context())


@router.get("/parent/notifications", response_class=HTMLResponse)
def parent_notifications(request: Request) -> HTMLResponse:
    guard = require_role(request, ["PARENT"])
    if guard:
        return guard
    return render_page(request, "parent/notifications.html", "parent/notifications.json")
