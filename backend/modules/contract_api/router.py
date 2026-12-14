"""Contract-aligned /api/* router for Attendance, Leave, Notices, Reports, and Analytics."""

from __future__ import annotations

import csv
import html
import io
from datetime import date, datetime
from typing import Any

from database.base import new_uuid, utc_now
from database.models import (
    ApprovalStep,
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    LeaveRequest,
    LeaveStatus,
    Role,
    ScopeType,
    SheetStatus,
    Squad,
    User,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from frontend.pages.common import templates
from pydantic import ValidationError
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import get_current_user, require_roles
from modules.attendance.schemas import (
    ApproveAttendanceRequest,
    CorrectRecordRequest,
    ParadeCreateRequest,
    ReviewAttendanceRequest,
)
from modules.attendance.service import (
    _enforce_sheet_scope,
    _find_sheet_and_parade,
    approve_attendance,
    correct_attendance_record,
    create_parade,
    get_parades,
    lock_attendance,
    parse_attendance_status,
    review_attendance,
)
from modules.leave.schemas import (
    LeaveApproveRequest,
    LeaveCreateRequest,
    LeaveRejectRequest,
    LeaveReviewRequest,
)
from modules.leave.service import (
    _enforce_leave_scope,
    approve_leave_request,
    create_leave_request,
    get_leave_request,
    list_leave_requests,
    reject_leave_request,
    review_leave_request,
)
from modules.notices.schemas import NoticeCreateRequest
from modules.notices.service import create_notice, get_notice, list_notices, mark_notice_read
from modules.reports.service import (
    export_attendance_csv,
    get_attendance_summary,
    get_leave_summary,
)
from policy.permissions import (
    AuthorizationError,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_company_scope,
    resolve_squad_scope,
)
from realtime.websocket import publish

router = APIRouter(prefix="/api", tags=["Contract API"])


def _role_str(user: User) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def _is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request", "").lower() == "true"


def _allowed_sheet_actions(user: User, sheet: AttendanceSheet) -> list[str]:
    role = _role_str(user)
    st = sheet.status.value if hasattr(sheet.status, "value") else str(sheet.status)
    actions: list[str] = []
    if st == "DRAFT" and role in {"CADET_LEADER", "ANO", "CO"}:
        actions.extend(["EDIT", "SUBMIT"])
    elif st == "SUBMITTED" and role in {"JUO", "ANO", "CO"}:
        actions.extend(["REVIEW", "RETURN"])
        if role in {"ANO", "CO"}:
            actions.append("APPROVE")
    elif st == "JUO_REVIEWED" and role in {"ANO", "CO"}:
        actions.extend(["APPROVE", "RETURN"])
    elif st in {"ANO_APPROVED", "LOCKED"} and role in {"ANO", "CO"}:
        actions.append("EDIT_LOCKED")
    return actions


def _sheet_timeline(sheet: AttendanceSheet) -> list[dict[str, Any]]:
    st = sheet.status.value if hasattr(sheet.status, "value") else str(sheet.status)
    order = ["DRAFT", "SUBMITTED", "JUO_REVIEWED", "ANO_APPROVED", "LOCKED"]
    idx = order.index(st) if st in order else 0
    labels = [
        ("DRAFT", "Draft Marking", "Squad Leader"),
        ("SUBMITTED", "Submitted", "Squad Leader"),
        ("JUO_REVIEWED", "JUO Reviewed", "Junior Under Officer"),
        ("ANO_APPROVED", "ANO Approved", "Associate NCC Officer"),
        ("LOCKED", "Locked", "Battalion Ledger"),
    ]
    timeline = []
    for pos, (code, label, actor) in enumerate(labels):
        state = "done" if pos < idx else ("current" if pos == idx else "pending")
        at = None
        if code == "SUBMITTED" and sheet.submitted_at:
            at = sheet.submitted_at.isoformat()
        elif code == "JUO_REVIEWED" and sheet.reviewed_at:
            at = sheet.reviewed_at.isoformat()
        elif code == "ANO_APPROVED" and sheet.approved_at:
            at = sheet.approved_at.isoformat()
        elif code == "LOCKED" and sheet.locked_at:
            at = sheet.locked_at.isoformat()
        elif code == "DRAFT" and sheet.created_at:
            at = sheet.created_at.isoformat()
        timeline.append({"label": label, "actor": actor, "state": state, "at": at})
    return timeline


def build_sheet_view_model(db: Session, user: User, sheet_id: str) -> dict[str, Any]:
    """Build complete AttendanceSheet view model (records + timeline + allowed_actions)."""
    parade, sheet = _find_sheet_and_parade(db, sheet_id)
    _enforce_sheet_scope(db, user, parade, sheet)
    existing = {
        rec.cadet_id: rec
        for rec in db.query(AttendanceRecord).filter(AttendanceRecord.sheet_id == sheet.id).all()
    }
    squad_cadets = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.squad_id == sheet.squad_id, User.is_active.is_(True))
        .order_by(CadetProfile.cadet_no.asc())
        .all()
    )
    records = []
    for cp in squad_cadets:
        rec = existing.get(cp.id)
        rec_status = (
            rec.status.value
            if rec and hasattr(rec.status, "value")
            else (str(rec.status) if rec else "PRESENT")
        )
        records.append(
            {
                "id": rec.id if rec else None,
                "cadet_profile_id": cp.id,
                "cadet_user_id": cp.user_id,
                "cadet_no": cp.cadet_no,
                "full_name": cp.user.full_name if cp.user else "Cadet",
                "rank": cp.rank.value if hasattr(cp.rank, "value") else str(cp.rank),
                "status": rec_status,
                "remark": rec.remarks if rec and rec.remarks else "",
            }
        )
    # Include any extra records if not in squad_cadets
    seen_cp_ids = {cp.id for cp in squad_cadets}
    for rec in existing.values():
        if rec.cadet_id not in seen_cp_ids:
            cp = rec.cadet
            records.append(
                {
                    "id": rec.id,
                    "cadet_profile_id": rec.cadet_id,
                    "cadet_user_id": cp.user_id if cp else rec.cadet_id,
                    "cadet_no": cp.cadet_no if cp else "N/A",
                    "full_name": cp.user.full_name if cp and cp.user else "Cadet",
                    "rank": cp.rank.value if cp and hasattr(cp.rank, "value") else "CADET",
                    "status": rec.status.value if hasattr(rec.status, "value") else str(rec.status),
                    "remark": rec.remarks or "",
                }
            )

    st = sheet.status.value if hasattr(sheet.status, "value") else str(sheet.status)
    return {
        "id": sheet.id,
        "parade": {
            "id": parade.id,
            "name": parade.title,
            "date": parade.scheduled_at.isoformat()
            if parade.scheduled_at
            else str(parade.parade_date),
        },
        "squad": {
            "id": sheet.squad_id,
            "name": sheet.squad.name if sheet.squad else "Squad",
        },
        "status": st,
        "version": sheet.version,
        "records": records,
        "timeline": _sheet_timeline(sheet),
        "allowed_actions": _allowed_sheet_actions(user, sheet),
    }


def _upsert_draft_records_from_form(
    db: Session, sheet: AttendanceSheet, form_data: dict[str, Any]
) -> list[dict[str, Any]]:
    """Extract status_<user_id> and remark_<user_id> fields from browser form submission."""
    entries: list[dict[str, Any]] = []
    for key, val in form_data.items():
        if key.startswith("status_"):
            uid = key[len("status_") :]
            remark = str(form_data.get(f"remark_{uid}", "") or "").strip() or None
            st_enum = parse_attendance_status(val)
            entries.append({"cadet_id": uid, "status": st_enum, "remarks": remark})
    return entries


# ---------------------------------------------------------------------------
# Attendance & Parades (/api/parades, /api/attendance/*)
# ---------------------------------------------------------------------------


@router.get("/parades")
def api_list_parades(
    status_filter: str | None = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_parades(db, current_user, status_filter=status_filter)


@router.post("/parades", status_code=status.HTTP_201_CREATED)
async def api_create_parade(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    content_type = request.headers.get("content-type", "").lower()
    is_htmx = _is_htmx(request)
    try:
        if "application/json" in content_type:
            body = await request.json()
            payload = ParadeCreateRequest.model_validate(body)
        else:
            form = await request.form()
            raw_date = str(form.get("date") or "").strip()
            if len(raw_date) == 10:
                raw_date = f"{raw_date}T06:30:00"
            payload = ParadeCreateRequest(
                title=str(form.get("title") or "").strip(),
                date=datetime.fromisoformat(raw_date) if raw_date else "",  # type: ignore[arg-type]
                squad_id=str(form.get("squad_id") or "").strip() or None,
            )
    except (ValidationError, ValueError) as exc:
        if is_htmx:
            return HTMLResponse(
                '<div role="alert" class="alert alert-error text-sm">'
                "<span>Please provide a valid parade title (min 3 chars) and date/time.</span>"
                "</div>"
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    try:
        created = create_parade(db, current_user, payload)
    except HTTPException as exc:
        if is_htmx:
            msg = html.escape(str(exc.detail or "Could not create parade."))
            return HTMLResponse(
                f'<div role="alert" class="alert alert-error text-sm"><span>{msg}</span></div>'
            )
        raise

    await publish(
        event="attendance.updated",
        scope_type="SQUAD" if created.squad_id else "UNIT",
        scope_id=created.squad_id or current_user.unit_id or "",
        entity="parade",
        entity_id=created.id,
        actor_id=current_user.id,
    )
    if is_htmx:
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/attendance/review"
        return resp
    return created


@router.get("/attendance/sheets/{sheet_id}")
def api_get_sheet(
    sheet_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return build_sheet_view_model(db, current_user, sheet_id)


def _resolve_active_sheet_cadet(db: Session, sheet: AttendanceSheet, uid: str) -> CadetProfile:
    """Resolve and validate an active CadetProfile belonging to ``sheet``'s squad."""
    cp = (
        db.query(CadetProfile)
        .filter((CadetProfile.id == uid) | (CadetProfile.user_id == uid))
        .first()
    )
    if not cp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cadet ID {uid} does not exist",
        )
    if not cp.user or not cp.user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot mark attendance for an inactive cadet",
        )
    if str(cp.squad_id) != str(sheet.squad_id) or str(cp.unit_id) != str(sheet.unit_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cadet does not belong to this sheet's squad",
        )
    return cp


@router.put("/attendance/sheets/{sheet_id}/records")
async def api_save_sheet_records(
    sheet_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CADET_LEADER, Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    parade, sheet = _find_sheet_and_parade(db, sheet_id)
    _enforce_sheet_scope(db, current_user, parade, sheet)
    if sheet.status != SheetStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Records can only be edited while sheet is in DRAFT status",
        )

    ct = request.headers.get("content-type", "").lower()
    if "application/json" in ct:
        body = await request.json()
        raw_records = body.get("records", body if isinstance(body, list) else [])
    else:
        form = dict(await request.form())
        raw_records = _upsert_draft_records_from_form(db, sheet, form)

    for rec_item in raw_records:
        uid = str(rec_item.get("cadet_id"))
        cp = _resolve_active_sheet_cadet(db, sheet, uid)
        st_enum = parse_attendance_status(rec_item.get("status", "PRESENT"))
        remarks = rec_item.get("remarks")
        existing = (
            db.query(AttendanceRecord)
            .filter(AttendanceRecord.sheet_id == sheet.id, AttendanceRecord.cadet_id == cp.id)
            .first()
        )
        if existing:
            existing.status = st_enum
            existing.remarks = remarks
            existing.marked_by_id = current_user.id
            existing.updated_at = utc_now()
            db.add(existing)
        else:
            db.add(
                AttendanceRecord(
                    id=new_uuid(),
                    unit_id=sheet.unit_id,
                    contingent_id=sheet.contingent_id,
                    sheet_id=sheet.id,
                    cadet_id=cp.id,
                    status=st_enum,
                    remarks=remarks,
                    marked_by_id=current_user.id,
                )
            )
    db.commit()
    vm = build_sheet_view_model(db, current_user, sheet.id)
    if _is_htmx(request):
        return templates.TemplateResponse(
            request=request,
            name="fragments/attendance/sheet_body.html",
            context={
                "request": request,
                "entity_id": sheet.id,
                "records": vm["records"],
                "allowed_actions": vm["allowed_actions"],
                "saved_message": "Draft attendance saved.",
            },
        )
    return vm


@router.post("/attendance/sheets/{sheet_id}/submit")
async def api_submit_sheet(
    sheet_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    parade, sheet = _find_sheet_and_parade(db, sheet_id)
    _enforce_sheet_scope(db, current_user, parade, sheet)
    if sheet.status != SheetStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Sheet has already been submitted",
        )

    ct = request.headers.get("content-type", "").lower()
    entries: list[dict[str, Any]] = []
    if "application/json" in ct:
        try:
            body = await request.json()
            entries = body.get("records", []) if isinstance(body, dict) else []
        except Exception:
            entries = []
    else:
        form = dict(await request.form())
        entries = _upsert_draft_records_from_form(db, sheet, form)

    if entries:
        # Replace/save any draft records before submitting
        for item in entries:
            if not isinstance(item, dict) or not item.get("cadet_id"):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Each attendance record must include cadet_id",
                )
            uid = str(item["cadet_id"])
            cp = _resolve_active_sheet_cadet(db, sheet, uid)
            existing = (
                db.query(AttendanceRecord)
                .filter(AttendanceRecord.sheet_id == sheet.id, AttendanceRecord.cadet_id == cp.id)
                .first()
            )
            st_enum = parse_attendance_status(item.get("status"))
            if existing:
                existing.status = st_enum
                existing.remarks = item.get("remarks")
                existing.marked_by_id = current_user.id
                db.add(existing)
            else:
                db.add(
                    AttendanceRecord(
                        id=new_uuid(),
                        unit_id=sheet.unit_id,
                        contingent_id=sheet.contingent_id,
                        sheet_id=sheet.id,
                        cadet_id=cp.id,
                        status=st_enum,
                        remarks=item.get("remarks"),
                        marked_by_id=current_user.id,
                    )
                )
        db.commit()

    # Transition sheet status to SUBMITTED
    sheet.status = SheetStatus.SUBMITTED
    sheet.submitted_by_id = current_user.id
    sheet.submitted_at = utc_now()
    sheet.version += 1
    db.add(sheet)
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=sheet.unit_id,
            contingent_id=sheet.contingent_id,
            actor_id=current_user.id,
            action="ATTENDANCE_SUBMITTED",
            entity_type="AttendanceSheet",
            entity_id=sheet.id,
            before_data={"status": SheetStatus.DRAFT.value},
            after_data={"status": SheetStatus.SUBMITTED.value},
            reason=f"Submitted by {current_user.full_name}",
        )
    )
    db.commit()

    await publish(
        event="attendance.updated",
        scope_type="COMPANY",
        scope_id=sheet.company_id,
        entity="attendance_sheet",
        entity_id=sheet.id,
        actor_id=current_user.id,
    )

    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/attendance/sheet/{sheet.id}"
        return resp
    return build_sheet_view_model(db, current_user, sheet.id)


@router.post("/attendance/sheets/{sheet_id}/review")
def api_review_sheet(
    sheet_id: str,
    request: Request,
    payload: ReviewAttendanceRequest = ReviewAttendanceRequest(),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    review_attendance(db, current_user, sheet_id, payload)
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/attendance/sheet/{sheet_id}"
        return resp
    return build_sheet_view_model(db, current_user, sheet_id)


@router.post("/attendance/sheets/{sheet_id}/approve")
async def api_approve_sheet(
    sheet_id: str,
    request: Request,
    payload: ApproveAttendanceRequest = ApproveAttendanceRequest(),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    parade, sheet = _find_sheet_and_parade(db, sheet_id)
    _enforce_sheet_scope(db, current_user, parade, sheet)
    if sheet.status == SheetStatus.SUBMITTED:
        # Allow ANO direct sign-off if JUO review hasn't run separately
        sheet.status = SheetStatus.JUO_REVIEWED
        db.add(sheet)
        db.commit()
    approve_attendance(db, current_user, sheet.id, payload)
    lock_attendance(db, current_user, sheet.id)

    await publish(
        event="attendance.updated",
        scope_type="SQUAD",
        scope_id=sheet.squad_id,
        entity="attendance_sheet",
        entity_id=sheet.id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/attendance/sheet/{sheet.id}"
        return resp
    return build_sheet_view_model(db, current_user, sheet.id)


@router.post("/attendance/sheets/{sheet_id}/return")
async def api_return_sheet(
    sheet_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.JUO, Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    parade, sheet = _find_sheet_and_parade(db, sheet_id)
    _enforce_sheet_scope(db, current_user, parade, sheet)
    if sheet.status not in (SheetStatus.SUBMITTED, SheetStatus.JUO_REVIEWED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only submitted or reviewed sheets can be returned to draft",
        )
    prev = sheet.status.value
    sheet.status = SheetStatus.DRAFT
    sheet.version += 1
    db.add(sheet)
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=sheet.unit_id,
            contingent_id=sheet.contingent_id,
            actor_id=current_user.id,
            action="ATTENDANCE_RETURNED",
            entity_type="AttendanceSheet",
            entity_id=sheet.id,
            before_data={"status": prev},
            after_data={"status": SheetStatus.DRAFT.value},
            reason=f"Returned for correction by {current_user.full_name}",
        )
    )
    db.commit()

    await publish(
        event="attendance.updated",
        scope_type="SQUAD",
        scope_id=sheet.squad_id,
        entity="attendance_sheet",
        entity_id=sheet.id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/attendance/sheet/{sheet.id}"
        return resp
    return build_sheet_view_model(db, current_user, sheet.id)


@router.post("/attendance/sheets/{sheet_id}/edit-locked")
def api_edit_locked_sheet(
    sheet_id: str,
    record_id: str = Query(...),
    payload: CorrectRecordRequest = ...,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    return correct_attendance_record(db, current_user, sheet_id, record_id, payload)


@router.get("/attendance/me")
def api_my_attendance(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cp = getattr(current_user, "cadet_profile", None)
    if not cp:
        return {"percentage": 100.0, "items": []}
    recs = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.cadet_id == cp.id)
        .order_by(AttendanceRecord.created_at.desc())
        .all()
    )
    total = len(recs)
    present_cnt = sum(
        1 for r in recs if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
    )
    pct = round((present_cnt / total) * 100.0, 1) if total > 0 else 100.0
    items = []
    for r in recs:
        sheet = r.sheet
        parade = sheet.parade if sheet else None
        items.append(
            {
                "id": r.id,
                "parade": parade.title if parade else "Parade",
                "date": parade.parade_date.isoformat() if parade and parade.parade_date else "",
                "status": r.status.value if hasattr(r.status, "value") else str(r.status),
                "remark": r.remarks or "",
            }
        )
    return {"percentage": pct, "items": items}


# ---------------------------------------------------------------------------
# Leave (/api/leave*)
# ---------------------------------------------------------------------------


@router.post("/leave", status_code=status.HTTP_201_CREATED)
async def api_create_leave(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct:
            body = await request.json()
            payload = LeaveCreateRequest.model_validate(body)
        else:
            form = dict(await request.form())
            payload = LeaveCreateRequest(
                from_date=str(form.get("from_date") or form.get("start_date") or ""),
                to_date=str(form.get("to_date") or form.get("end_date") or ""),
                reason=str(form.get("reason") or ""),
            )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    created = create_leave_request(db, current_user, payload)
    await publish(
        event="leave.updated",
        scope_type="SQUAD" if created.squad_id else "UNIT",
        scope_id=created.squad_id or current_user.unit_id or "",
        entity="leave_request",
        entity_id=created.id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/leave/{created.id}"
        return resp
    return created


@router.get("/leave")
def api_list_leave(
    status_filter: str | None = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_leave_requests(db, current_user, status_filter=status_filter)


@router.get("/leave/{leave_id}")
def api_get_leave(
    leave_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_leave_request(db, current_user, leave_id)


@router.post("/leave/{leave_id}/forward")
@router.post("/leave/{leave_id}/review")
async def api_forward_leave(
    leave_id: str,
    request: Request,
    payload: LeaveReviewRequest = LeaveReviewRequest(),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    res = review_leave_request(db, current_user, leave_id, payload)
    await publish(
        event="leave.updated",
        scope_type="UNIT",
        scope_id=current_user.unit_id or "",
        entity="leave_request",
        entity_id=leave_id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/leave/{leave_id}"
        return resp
    return res


@router.post("/leave/{leave_id}/approve")
@router.post("/leave/{leave_id}/decide")
async def api_approve_leave(
    leave_id: str,
    request: Request,
    payload: LeaveApproveRequest = LeaveApproveRequest(),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    res = approve_leave_request(db, current_user, leave_id, payload)
    await publish(
        event="leave.updated",
        scope_type="UNIT",
        scope_id=current_user.unit_id or "",
        entity="leave_request",
        entity_id=leave_id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/leave/{leave_id}"
        return resp
    return res


@router.post("/leave/{leave_id}/reject")
async def api_reject_leave(
    leave_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    ct = request.headers.get("content-type", "").lower()
    reason_text = "Leave request rejected by authority"
    if "application/json" in ct:
        try:
            body = await request.json()
            if isinstance(body, dict):
                raw_reason = body.get("rejection_reason") or body.get("reason")
                if raw_reason is not None:
                    reason_text = str(raw_reason)
        except Exception:
            pass
    else:
        try:
            form = dict(await request.form())
            raw_reason = form.get("rejection_reason") or form.get("reason")
            if raw_reason is not None and str(raw_reason).strip():
                reason_text = str(raw_reason)
        except Exception:
            pass
    try:
        reject_payload = LeaveRejectRequest(rejection_reason=reason_text)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc
    res = reject_leave_request(db, current_user, leave_id, reject_payload)
    await publish(
        event="leave.updated",
        scope_type="UNIT",
        scope_id=current_user.unit_id or "",
        entity="leave_request",
        entity_id=leave_id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/leave/{leave_id}"
        return resp
    return res


@router.post("/leave/{leave_id}/escalate")
async def api_escalate_leave(
    leave_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.ANO)),
    db: Session = Depends(get_db),
):
    leave = db.query(LeaveRequest).filter(LeaveRequest.id == leave_id).first()
    if not leave:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Leave not found")
    _enforce_leave_scope(db, current_user, leave)
    if leave.status not in (
        LeaveStatus.PENDING_LEADER,
        LeaveStatus.PENDING_JUO,
        LeaveStatus.PENDING_ANO,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot escalate leave request in status {leave.status.value}",
        )
    esc_reason = "Escalated to Commanding Officer"
    ct = request.headers.get("content-type", "").lower()
    if "application/json" in ct:
        try:
            body = await request.json()
            if isinstance(body, dict) and str(body.get("reason") or "").strip():
                esc_reason = str(body.get("reason")).strip()
        except Exception:
            pass
    elif ct:
        try:
            form = dict(await request.form())
            if str(form.get("reason") or "").strip():
                esc_reason = str(form.get("reason")).strip()
        except Exception:
            pass
    prev = leave.status.value if hasattr(leave.status, "value") else str(leave.status)
    leave.status = LeaveStatus.PENDING_CO
    leave.version += 1
    db.add(leave)
    db.add(
        ApprovalStep(
            id=new_uuid(),
            unit_id=leave.unit_id,
            contingent_id=leave.contingent_id,
            leave_request_id=leave.id,
            actor_id=current_user.id,
            action="ESCALATED_TO_CO",
            from_status=LeaveStatus(prev),
            to_status=LeaveStatus.PENDING_CO,
            remarks=esc_reason,
        )
    )
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=leave.unit_id,
            contingent_id=leave.contingent_id,
            actor_id=current_user.id,
            action="LEAVE_ESCALATED",
            entity_type="LeaveRequest",
            entity_id=leave.id,
            before_data={"status": prev},
            after_data={"status": LeaveStatus.PENDING_CO.value},
            reason=esc_reason,
        )
    )
    db.commit()
    await publish(
        event="leave.updated",
        scope_type="UNIT",
        scope_id=leave.unit_id or "",
        entity="leave_request",
        entity_id=leave.id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = f"/leave/{leave_id}"
        return resp
    return get_leave_request(db, current_user, leave_id)


@router.post("/leave/{leave_id}/cancel")
async def api_cancel_leave(
    leave_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    leave = db.query(LeaveRequest).filter(LeaveRequest.id == leave_id).first()
    if not leave:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Leave not found")
    cp = getattr(current_user, "cadet_profile", None)
    is_owner = (cp is not None and str(leave.cadet_id) == str(cp.id)) or (
        str(leave.cadet_id) == str(current_user.id)
    )
    if not is_owner:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only applicant can cancel"
        )
    if leave.status not in (
        LeaveStatus.PENDING_LEADER,
        LeaveStatus.PENDING_JUO,
        LeaveStatus.PENDING_ANO,
        LeaveStatus.PENDING_CO,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Cannot cancel decided leave"
        )
    prev = leave.status
    leave.status = LeaveStatus.CANCELLED
    leave.version += 1
    db.add(leave)
    db.add(
        ApprovalStep(
            id=new_uuid(),
            unit_id=leave.unit_id,
            contingent_id=leave.contingent_id,
            leave_request_id=leave.id,
            actor_id=current_user.id,
            action="CANCELLED",
            from_status=prev,
            to_status=LeaveStatus.CANCELLED,
            remarks="Cancelled by applicant",
        )
    )
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=leave.unit_id,
            contingent_id=leave.contingent_id,
            actor_id=current_user.id,
            action="LEAVE_CANCELLED",
            entity_type="LeaveRequest",
            entity_id=leave.id,
            before_data={"status": prev.value},
            after_data={"status": LeaveStatus.CANCELLED.value},
            reason="Cancelled by applicant",
        )
    )
    db.commit()
    await publish(
        event="leave.updated",
        scope_type="UNIT",
        scope_id=leave.unit_id or "",
        entity="leave_request",
        entity_id=leave.id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/leave"
        return resp
    return get_leave_request(db, current_user, leave_id)


# ---------------------------------------------------------------------------
# Notices (/api/notices*)
# ---------------------------------------------------------------------------


@router.get("/notices")
def api_list_notices(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_notices(db, current_user)


@router.post("/notices", status_code=status.HTTP_201_CREATED)
async def api_create_notice(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/json" in ct:
            body = await request.json()
            payload = NoticeCreateRequest.model_validate(body)
        else:
            form = dict(await request.form())
            raw_scope = str(form.get("scope") or "BATTALION").strip().upper()
            scope_type = ScopeType.BATTALION
            scope_id = current_user.unit_id
            if ":" in raw_scope:
                st_part, id_part = raw_scope.split(":", 1)
                scope_type = ScopeType(st_part)
                scope_id = id_part
            elif raw_scope in {"BATTALION", "CONTINGENT", "COMPANY", "SQUAD"}:
                scope_type = ScopeType(raw_scope)
                scope_id = None
            payload = NoticeCreateRequest(
                title=str(form.get("title") or ""),
                content=str(form.get("content") or form.get("body") or ""),
                target_scope_type=scope_type,
                target_scope_id=scope_id,
                is_public=str(form.get("is_public", "")).lower() in {"1", "true", "on", "yes"},
            )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    created = create_notice(db, current_user, payload)
    await publish(
        event="notice.created",
        scope_type=created.target_scope_type or "BATTALION",
        scope_id=created.target_scope_id or current_user.unit_id or "",
        entity="notice",
        entity_id=created.id,
        actor_id=current_user.id,
    )
    if _is_htmx(request):
        resp = Response(status_code=200)
        resp.headers["HX-Redirect"] = "/notices"
        return resp
    return created


@router.post("/notices/{notice_id}/read")
def api_mark_notice_read(
    notice_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    res = mark_notice_read(db, current_user, notice_id)
    if _is_htmx(request):
        notice = get_notice(db, current_user, notice_id)
        csrf_token = request.cookies.get("csrf_token") or ""
        resp = templates.TemplateResponse(
            request,
            "fragments/notices/card.html",
            {
                "notice": {
                    "id": notice.id,
                    "title": notice.title,
                    "content": notice.body,
                    "created_at": notice.created_at.isoformat() if notice.created_at else "",
                    "read": True,
                },
                "csrf_token": csrf_token,
            },
        )
        resp.headers["HX-Trigger"] = "bellUpdated"
        return resp
    return res


# ---------------------------------------------------------------------------
# Reports (/api/reports/*)
# ---------------------------------------------------------------------------


@router.get("/reports/attendance")
def api_reports_attendance(
    format: str = Query("json"),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    level: str | None = Query(None),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    if format.lower() == "csv":
        csv_text = export_attendance_csv(
            db, current_user, from_date=from_date, to_date=to_date, level=level
        )
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=cadence_attendance_report.csv"},
        )
    return get_attendance_summary(
        db, current_user, from_date=from_date, to_date=to_date, level=level
    )


@router.get("/reports/leave-stats")
def api_reports_leave_stats(
    format: str = Query("json"),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    level: str | None = Query(None),
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    summary = get_leave_summary(
        db, current_user, from_date=from_date, to_date=to_date, level=level
    )
    if format.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["Unit ID", "Total Requests", "Pending", "Reviewed", "Approved", "Rejected"]
        )
        writer.writerow(
            [
                current_user.unit_id or "",
                summary.total_requests,
                summary.pending_count,
                summary.reviewed_count,
                summary.approved_count,
                summary.rejected_count,
            ]
        )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=cadence_leave_stats.csv"},
        )
    return summary


@router.get("/reports/absentees")
def api_reports_absentees(
    current_user: User = Depends(require_roles(Role.CADET_LEADER, Role.JUO, Role.ANO, Role.CO)),
    db: Session = Depends(get_db),
):
    query = (
        db.query(AttendanceRecord)
        .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
        .filter(AttendanceRecord.status == AttendanceStatus.ABSENT)
    )
    if current_user.unit_id:
        query = query.filter(AttendanceSheet.unit_id == current_user.unit_id)
    role = _role_str(current_user)
    if role == "CADET_LEADER":
        sq_id = require_leader_squad(
            current_user, "Forbidden: Leader account has no assigned squad."
        )
        query = query.filter(AttendanceSheet.squad_id == sq_id)
    elif role == "JUO":
        comp_id = require_juo_company(
            current_user, "Forbidden: JUO account has no assigned company."
        )
        query = query.filter(AttendanceSheet.company_id == comp_id)
    elif role == "ANO":
        require_ano_contingent(
            current_user, "Forbidden: ANO account has no assigned contingent."
        )
        query = query.filter(AttendanceSheet.contingent_id == current_user.contingent_id)

    absentees = []
    for r in query.order_by(AttendanceRecord.created_at.desc()).limit(50).all():
        cadet_prof = r.cadet
        absentees.append(
            {
                "record_id": r.id,
                "cadet_no": cadet_prof.cadet_no if cadet_prof else "N/A",
                "full_name": cadet_prof.user.full_name
                if cadet_prof and cadet_prof.user
                else "Cadet",
                "status": r.status.value,
                "remarks": r.remarks or "",
            }
        )
    return {"items": absentees}


# ---------------------------------------------------------------------------
# Analytics (/api/analytics/*) - real DB aggregation
# ---------------------------------------------------------------------------


def _compute_pct_for_records(records: list[AttendanceRecord]) -> float:
    if not records:
        return 0.0
    present = sum(
        1 for r in records if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
    )
    return round((present / len(records)) * 100.0, 1)


@router.get("/analytics/attendance")
def api_analytics_attendance(
    level: str = "battalion",
    scope_id: str | None = None,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    lvl = level.lower()
    role = _role_str(current_user)
    juo_company_id: str | None = None
    if role == "ANO":
        require_ano_contingent(
            current_user, "Forbidden: ANO account has no assigned contingent."
        )
    elif role == "JUO":
        juo_company_id = require_juo_company(
            current_user, "Forbidden: JUO account has no assigned company."
        )
    next_level_map = {
        "battalion": "contingent",
        "contingent": "company",
        "company": "squad",
        "squad": "cadet",
        "cadet": None,
    }
    labels: list[str] = []
    data: list[float] = []
    ids: list[str] = []

    if lvl == "battalion":
        if role == "JUO":
            comp = db.query(Company).filter(Company.id == juo_company_id).first()
            cont_ids = [comp.contingent_id] if comp else []
            cont_q = db.query(Contingent).filter(Contingent.id.in_(cont_ids))
        else:
            cont_q = db.query(Contingent).filter(Contingent.unit_id == current_user.unit_id)
        if role == "ANO":
            cont_q = cont_q.filter(Contingent.id == current_user.contingent_id)
        conts = cont_q.order_by(Contingent.name.asc()).all()
        for c in conts:
            rec_q = db.query(AttendanceRecord).filter(AttendanceRecord.contingent_id == c.id)
            if role == "JUO":
                rec_q = rec_q.join(
                    AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id
                ).filter(AttendanceSheet.company_id == juo_company_id)
            recs = rec_q.all()
            labels.append(c.name)
            data.append(_compute_pct_for_records(recs))
            ids.append(c.id)
    elif lvl == "contingent":
        q = db.query(Company).filter(Company.unit_id == current_user.unit_id)
        if role == "ANO":
            if scope_id and str(scope_id) != str(current_user.contingent_id):
                raise AuthorizationError("Forbidden: Access outside assigned contingent denied.")
            q = q.filter(Company.contingent_id == current_user.contingent_id)
        elif role == "JUO":
            q = q.filter(Company.id == juo_company_id)
        elif scope_id:
            q = q.filter(Company.contingent_id == scope_id)
        for comp in q.order_by(Company.name.asc()).all():
            recs = (
                db.query(AttendanceRecord)
                .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
                .filter(AttendanceSheet.company_id == comp.id)
                .all()
            )
            labels.append(comp.name)
            data.append(_compute_pct_for_records(recs))
            ids.append(comp.id)
    elif lvl == "company":
        q = db.query(Squad).filter(Squad.unit_id == current_user.unit_id)
        if role == "ANO":
            if scope_id:
                comp = resolve_company_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=comp.unit_id,
                    target_contingent_id=comp.contingent_id,
                    target_company_id=comp.id,
                )
                q = q.filter(Squad.company_id == comp.id)
            else:
                q = q.filter(Squad.contingent_id == current_user.contingent_id)
        elif role == "JUO":
            if scope_id:
                comp = resolve_company_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=comp.unit_id,
                    target_contingent_id=comp.contingent_id,
                    target_company_id=comp.id,
                )
            q = q.filter(Squad.company_id == juo_company_id)
        elif scope_id:
            q = q.filter(Squad.company_id == scope_id)
        for sq in q.order_by(Squad.name.asc()).all():
            recs = (
                db.query(AttendanceRecord)
                .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
                .filter(AttendanceSheet.squad_id == sq.id)
                .all()
            )
            labels.append(sq.name)
            data.append(_compute_pct_for_records(recs))
            ids.append(sq.id)
    else:
        q = db.query(CadetProfile).filter(CadetProfile.unit_id == current_user.unit_id)
        if role == "ANO":
            if scope_id:
                sq = resolve_squad_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=sq.unit_id,
                    target_contingent_id=sq.contingent_id,
                    target_company_id=sq.company_id,
                    target_squad_id=sq.id,
                )
                q = q.filter(CadetProfile.squad_id == sq.id)
            else:
                q = q.filter(CadetProfile.contingent_id == current_user.contingent_id)
        elif role == "JUO":
            if scope_id:
                sq = resolve_squad_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=sq.unit_id,
                    target_contingent_id=sq.contingent_id,
                    target_company_id=sq.company_id,
                    target_squad_id=sq.id,
                )
                q = q.filter(CadetProfile.squad_id == sq.id)
            else:
                q = q.filter(CadetProfile.company_id == juo_company_id)
        elif scope_id:
            q = q.filter(CadetProfile.squad_id == scope_id)
        for cp in q.order_by(CadetProfile.cadet_no.asc()).all():
            recs = db.query(AttendanceRecord).filter(AttendanceRecord.cadet_id == cp.id).all()
            labels.append(cp.user.full_name if cp.user else cp.cadet_no)
            data.append(_compute_pct_for_records(recs))
            ids.append(cp.id)

    return JSONResponse(
        {
            "type": "bar",
            "labels": labels,
            "datasets": [{"label": "Attendance %", "data": data}],
            "drill": {
                "level": lvl,
                "next_level": next_level_map.get(lvl),
                "ids": ids,
            },
        }
    )


@router.get("/analytics/leave")
def api_analytics_leave(
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    summary = get_leave_summary(db, current_user)
    return JSONResponse(
        {
            "type": "doughnut",
            "labels": ["Approved", "Pending", "Reviewed", "Rejected"],
            "datasets": [
                {
                    "label": "Leave Requests",
                    "data": [
                        summary.approved_count,
                        summary.pending_count,
                        summary.reviewed_count,
                        summary.rejected_count,
                    ],
                }
            ],
        }
    )


@router.get("/analytics/drill-table", response_class=HTMLResponse)
def api_analytics_drill_table(
    request: Request,
    level: str = "battalion",
    scope_id: str | None = None,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    lvl = level.lower()
    role = _role_str(current_user)
    juo_company_id: str | None = None
    if role == "ANO":
        require_ano_contingent(
            current_user, "Forbidden: ANO account has no assigned contingent."
        )
    elif role == "JUO":
        juo_company_id = require_juo_company(
            current_user, "Forbidden: JUO account has no assigned company."
        )
    rows: list[dict[str, Any]] = []
    if lvl in {"battalion", "contingent"}:
        q = db.query(Company).filter(Company.unit_id == current_user.unit_id)
        if role == "ANO":
            if scope_id and str(scope_id) != str(current_user.contingent_id):
                raise AuthorizationError("Forbidden: Access outside assigned contingent denied.")
            q = q.filter(Company.contingent_id == current_user.contingent_id)
        elif role == "JUO":
            q = q.filter(Company.id == juo_company_id)
        elif scope_id:
            q = q.filter(Company.contingent_id == scope_id)
        for comp in q.all():
            strength = db.query(CadetProfile).filter(CadetProfile.company_id == comp.id).count()
            recs = (
                db.query(AttendanceRecord)
                .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
                .filter(AttendanceSheet.company_id == comp.id)
                .all()
            )
            present_cnt = sum(
                1 for r in recs if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
            )
            absent_cnt = sum(
                1 for r in recs if r.status in (AttendanceStatus.ABSENT, AttendanceStatus.LEAVE)
            )
            rows.append(
                {
                    "name": comp.name,
                    "strength": strength,
                    "present": present_cnt,
                    "absent": absent_cnt,
                    "pct": _compute_pct_for_records(recs),
                }
            )
    elif lvl == "company":
        q = db.query(Squad).filter(Squad.unit_id == current_user.unit_id)
        if role == "ANO":
            if scope_id:
                comp = resolve_company_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=comp.unit_id,
                    target_contingent_id=comp.contingent_id,
                    target_company_id=comp.id,
                )
                q = q.filter(Squad.company_id == comp.id)
            else:
                q = q.filter(Squad.contingent_id == current_user.contingent_id)
        elif role == "JUO":
            if scope_id:
                comp = resolve_company_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=comp.unit_id,
                    target_contingent_id=comp.contingent_id,
                    target_company_id=comp.id,
                )
            q = q.filter(Squad.company_id == juo_company_id)
        elif scope_id:
            q = q.filter(Squad.company_id == scope_id)
        for sq in q.all():
            strength = db.query(CadetProfile).filter(CadetProfile.squad_id == sq.id).count()
            recs = (
                db.query(AttendanceRecord)
                .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
                .filter(AttendanceSheet.squad_id == sq.id)
                .all()
            )
            present_cnt = sum(
                1 for r in recs if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
            )
            absent_cnt = sum(
                1 for r in recs if r.status in (AttendanceStatus.ABSENT, AttendanceStatus.LEAVE)
            )
            rows.append(
                {
                    "name": sq.name,
                    "strength": strength,
                    "present": present_cnt,
                    "absent": absent_cnt,
                    "pct": _compute_pct_for_records(recs),
                }
            )
    else:
        q = db.query(CadetProfile).filter(CadetProfile.unit_id == current_user.unit_id)
        if role == "ANO":
            if scope_id:
                sq = resolve_squad_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=sq.unit_id,
                    target_contingent_id=sq.contingent_id,
                    target_company_id=sq.company_id,
                    target_squad_id=sq.id,
                )
                q = q.filter(CadetProfile.squad_id == sq.id)
            else:
                q = q.filter(CadetProfile.contingent_id == current_user.contingent_id)
        elif role == "JUO":
            if scope_id:
                sq = resolve_squad_scope(db, scope_id)
                enforce_scope(
                    current_user,
                    target_unit_id=sq.unit_id,
                    target_contingent_id=sq.contingent_id,
                    target_company_id=sq.company_id,
                    target_squad_id=sq.id,
                )
                q = q.filter(CadetProfile.squad_id == sq.id)
            else:
                q = q.filter(CadetProfile.company_id == juo_company_id)
        elif scope_id:
            q = q.filter(CadetProfile.squad_id == scope_id)
        for cp in q.all():
            recs = db.query(AttendanceRecord).filter(AttendanceRecord.cadet_id == cp.id).all()
            present_cnt = sum(
                1 for r in recs if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
            )
            absent_cnt = sum(
                1 for r in recs if r.status in (AttendanceStatus.ABSENT, AttendanceStatus.LEAVE)
            )
            rows.append(
                {
                    "name": cp.user.full_name if cp.user else cp.cadet_no,
                    "strength": 1,
                    "present": present_cnt,
                    "absent": absent_cnt,
                    "pct": _compute_pct_for_records(recs),
                }
            )

    return templates.TemplateResponse(
        request=request,
        name="fragments/analytics/drill_table.html",
        context={"request": request, "level": level, "scope_id": scope_id, "rows": rows},
    )
