"""Analytics drill-down endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from frontend.pages.common import render_page, require_role

router = APIRouter()


@router.get("/api/analytics/attendance", response_class=JSONResponse)
def analytics_attendance(request: Request, level: str = "battalion", scope_id: str | None = None):
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return JSONResponse({
        "labels": ["Alpha Coy", "Bravo Coy", "Charlie Coy"],
        "datasets": [{"label": "Attendance %", "data": [92, 88, 95]}],
        "drill": {"level": level, "next_level": "squad", "ids": ["coy-alpha", "coy-bravo", "coy-charlie"]},
    })


@router.get("/api/analytics/leave", response_class=JSONResponse)
def analytics_leave(request: Request, level: str = "battalion", scope_id: str | None = None):
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return JSONResponse({
        "labels": ["Approved", "Pending", "Rejected"],
        "datasets": [{"label": "Leave Requests", "data": [18, 4, 3]}],
        "drill": {"level": level, "next_level": None, "ids": []},
    })


@router.get("/api/analytics/drill-table", response_class=HTMLResponse)
def analytics_drill_table(request: Request, level: str = "battalion", scope_id: str | None = None) -> HTMLResponse:
    guard = require_role(request, ["CADET_LEADER", "JUO", "ANO", "CO"])
    if guard:
        return guard
    return render_page(
        request,
        "fragments/analytics/drill_table.html",
        extra={"level": level, "scope_id": scope_id},
    )
