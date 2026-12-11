"""Thin FastAPI router for attendance pages."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from frontend.pages.common import build_base_context, load_fixture, render_page, require_role

router = APIRouter()


@router.get("/attendance/sheet/{sheet_id}", response_class=HTMLResponse)
def attendance_sheet(request: Request, sheet_id: str, view: str | None = None) -> HTMLResponse:
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO"])
    if guard:
        return guard
    ctx, _, _ = build_base_context(request)
    role = (ctx.get("user") or {}).get("role", "CADET_LEADER")
    use_approval = view == "approval" or (view is None and role in {"JUO", "ANO"})
    if use_approval:
        data = load_fixture("attendance/approval.json")
        sheet = dict(data["sheet"])
        sheet["id"] = sheet_id
        return render_page(request, "attendance/approval.html", "attendance/approval.json", extra={"sheet": sheet})
    data = load_fixture("attendance/marking_sheet.json")
    sheet = dict(data["sheet"])
    sheet["id"] = sheet_id
    return render_page(request, "attendance/marking_sheet.html", "attendance/marking_sheet.json", extra={"sheet": sheet})


@router.get("/attendance/review", response_class=HTMLResponse)
def attendance_review(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "attendance/review_list.html", "attendance/review_list.json")


@router.get("/attendance/history", response_class=HTMLResponse)
def attendance_history(request: Request) -> HTMLResponse:
    guard = require_role(request, ["CADET", "CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(request, "attendance/history.html", "attendance/history.json")


@router.get("/fragments/attendance/sheet/{sheet_id}/body", response_class=HTMLResponse)
def fragment_sheet_body(request: Request, sheet_id: str) -> HTMLResponse:
    data = load_fixture("attendance/marking_sheet.json")
    return render_page(
        request,
        "fragments/attendance/sheet_body.html",
        extra={"entity_id": sheet_id, "records": data["sheet"]["records"]},
    )
