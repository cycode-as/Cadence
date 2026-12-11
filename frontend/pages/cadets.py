"""Router for cadet roster, digital twin, academics, achievements, and rank management."""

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

# Mutable in-memory rank state for dev simulation (reset on server restart)
_rank_overrides: dict[str, dict[str, Any]] = {}


def _find_cadet_in_roster(cadet_id: str) -> dict[str, Any] | None:
    roster = load_fixture("cadets/roster.json")
    for c in roster.get("cadets", []):
        if c.get("id") == cadet_id:
            return dict(c)
    return None


def _build_twin_context(cadet_id: str) -> dict[str, Any] | None:
    if fixture_exists(f"cadets/{cadet_id}.json"):
        return load_fixture(f"cadets/{cadet_id}.json")
    roster_entry = _find_cadet_in_roster(cadet_id)
    if not roster_entry:
        return None
    base_twin = load_fixture("cadets/me.json")
    cadet = dict(base_twin["cadet"])
    cadet.update({
        "id": roster_entry["id"],
        "cadet_no": roster_entry["cadet_no"],
        "full_name": roster_entry["full_name"],
        "rank": _rank_overrides.get(cadet_id, {}).get("rank", roster_entry["rank"]),
        "company": roster_entry.get("company") or "Alpha Coy",
        "squad": roster_entry.get("squad") or "HQ",
        "is_minor": cadet_id == "usr-kavya-singh-2025-0211",
        "age": 17 if cadet_id == "usr-kavya-singh-2025-0211" else 19,
    })
    base_twin["cadet"] = cadet
    return base_twin


def _build_rank_context(cadet_id: str) -> dict[str, Any] | None:
    if fixture_exists(f"cadets/{cadet_id}_rank.json"):
        data = load_fixture(f"cadets/{cadet_id}_rank.json")
    else:
        roster_entry = _find_cadet_in_roster(cadet_id)
        if not roster_entry:
            return None
        data = load_fixture("cadets/usr-kavya-singh-2025-0211_rank.json")
        data["cadet"] = {
            "id": roster_entry["id"],
            "cadet_no": roster_entry["cadet_no"],
            "full_name": roster_entry["full_name"],
            "rank": roster_entry["rank"],
        }

    if cadet_id in _rank_overrides:
        override = _rank_overrides[cadet_id]
        data["cadet"]["rank"] = override["rank"]
        data["rank_history"] = list(override["history"]) + list(data.get("rank_history", []))
    return data


def record_rank_change(
    cadet_id: str,
    action: str,
    new_rank: str,
    reason_category: str,
    reason_text: str,
    officer_name: str,
) -> dict[str, Any] | None:
    """Apply a dev-mode rank promotion or demotion."""
    current = _build_rank_context(cadet_id)
    if not current:
        return None
    old_rank = current["cadet"]["rank"]
    entry = {
        "action": action,
        "from_rank": old_rank,
        "to_rank": new_rank,
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reason_category": reason_category,
        "reason_text": reason_text,
        "by_officer": officer_name,
    }
    prev = _rank_overrides.get(cadet_id, {"rank": old_rank, "history": []})
    prev["rank"] = new_rank
    prev["history"] = [entry] + prev["history"]
    _rank_overrides[cadet_id] = prev
    return entry


@router.get("/cadets", response_class=HTMLResponse)
def cadets_roster(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    data = load_fixture("cadets/roster.json")
    for c in data.get("cadets", []):
        if c["id"] in _rank_overrides:
            c["rank"] = _rank_overrides[c["id"]]["rank"]
    return render_page(request, "cadets/roster.html", "cadets/roster.json", extra=data)


@router.get("/me", response_class=HTMLResponse)
def cadet_my_twin(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET"])
    if guard:
        return guard
    return render_page(request, "cadets/twin.html", "cadets/me.json")


@router.get("/cadets/{cadet_id}", response_class=HTMLResponse)
def cadet_twin(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO", "PARENT"])
    if guard:
        return guard
    ctx = _build_twin_context(cadet_id)
    if not ctx:
        return render_404(request, f"Cadet '{cadet_id}' was not found in the unit roster.")
    return render_page(request, "cadets/twin.html", extra=ctx)


@router.get("/cadets/{cadet_id}/academics", response_class=HTMLResponse)
def cadet_academics(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "ANO", "CO", "PARENT"])
    if guard:
        return guard
    if fixture_exists(f"cadets/{cadet_id}_academics.json"):
        data = load_fixture(f"cadets/{cadet_id}_academics.json")
    else:
        roster_entry = _find_cadet_in_roster(cadet_id)
        if not roster_entry:
            return render_404(request, f"Academic record for '{cadet_id}' not found.")
        data = load_fixture("cadets/usr-arjun-singh-2026-0142_academics.json")
        data["cadet"] = {
            "id": roster_entry["id"],
            "cadet_no": roster_entry["cadet_no"],
            "full_name": roster_entry["full_name"],
        }
    return render_page(request, "cadets/academics.html", extra=data)


@router.get("/cadets/{cadet_id}/achievements", response_class=HTMLResponse)
def cadet_achievements(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    if fixture_exists(f"cadets/{cadet_id}_achievements.json"):
        data = load_fixture(f"cadets/{cadet_id}_achievements.json")
    else:
        roster_entry = _find_cadet_in_roster(cadet_id)
        if not roster_entry:
            return render_404(request, f"Achievements for cadet '{cadet_id}' not found.")
        data = load_fixture("achievements/list.json")
        data["cadet"] = roster_entry
    return render_page(request, "achievements/list.html", extra=data)


@router.get("/cadets/{cadet_id}/rank", response_class=HTMLResponse)
def cadet_rank_history(request: Request, cadet_id: str) -> HTMLResponse:
    guard = require_role(request, ["ANO"])
    if guard:
        return guard
    data = _build_rank_context(cadet_id)
    if not data:
        return render_404(request, f"Rank record for cadet '{cadet_id}' not found.")
    return render_page(request, "cadets/rank.html", extra=data)


@router.get("/achievements", response_class=HTMLResponse)
def achievements_list(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "achievements/list.html", "achievements/list.json")
