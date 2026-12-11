"""Integrated database-backed FastAPI page & HTMX fragment router for CADENCE."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from database.models import (
    ApprovalStep,
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    CadetProfile,
    Company,
    Contingent,
    LeaveRequest,
    LeaveStatus,
    Notice,
    NoticeReceipt,
    Parade,
    Rank,
    Role,
    SheetStatus,
    Squad,
    Unit,
    User,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from frontend.pages.common import ROLE_DASHBOARD_MAP, templates
from sqlalchemy.orm import Session

from core.csrf import ensure_csrf_cookie
from core.database import get_db
from core.dependencies import get_current_user
from core.security import TOKEN_TYPE_ACCESS, decode_token
from modules.auth.service import setup_mfa
from modules.contract_api.router import (
    _compute_pct_for_records,
    _sheet_timeline,
    build_sheet_view_model,
)
from modules.leave.service import get_leave_request, list_leave_requests
from modules.notices.service import get_notice, list_notices
from modules.org.service import get_bell_counts, list_audit_logs, list_cadets, list_exam_resources
from modules.reports.service import get_attendance_summary, get_leave_summary
from modules.tasks.schemas import TaskPriority, TaskStatus
from modules.tasks.service import get_task, list_tasks
from policy.permissions import enforce_scope
from realtime.websocket import manager

router = APIRouter(tags=["Frontend Pages"])


def _role_str(user: User) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def _wants_html(request: Request) -> bool:
    """Distinguish browser HTML requests from JSON Bearer/API calls."""
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return False
    accept = request.headers.get("accept", "").lower()
    if "application/json" in accept and "text/html" not in accept:
        return False
    if "text/html" in accept:
        return True
    if request.cookies.get("access_token") and not accept:
        return True
    return False


def _get_optional_user(request: Request, db: Session) -> User | None:
    token = request.cookies.get("access_token")
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth.split(" ", 1)[1].strip()
    if not token:
        return None
    try:
        payload = decode_token(token, expected_type=TOKEN_TYPE_ACCESS)
        sub = payload.get("sub")
        if not sub:
            return None
        user = db.query(User).filter(User.id == str(sub), User.is_active.is_(True)).first()
        return user
    except Exception:
        return None


def _get_mfa_or_active_user(request: Request, db: Session) -> User | None:
    pending = request.cookies.get("mfa_pending")
    if pending:
        try:
            payload = decode_token(pending, expected_type="mfa_pending")
            sub = payload.get("sub")
            if sub:
                u = db.query(User).filter(User.id == str(sub), User.is_active.is_(True)).first()
                if u:
                    return u
        except Exception:
            pass
    return _get_optional_user(request, db)
    return None


def _build_nav_items(role: str, bell: dict[str, int]) -> list[dict[str, Any]]:
    unread = bell.get("unread_notices") or None
    pending = bell.get("pending_actions") or None
    if role == "CADET":
        return [
            {"label": "My Dashboard", "href": "/dashboard/cadet", "active_prefix": "/dashboard"},
            {
                "label": "Attendance History",
                "href": "/attendance/history",
                "active_prefix": "/attendance",
            },
            {"label": "Apply Leave", "href": "/leave/apply", "active_prefix": "/leave/apply"},
            {"label": "My Leave Requests", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {
                "label": "Exam Resources",
                "href": "/exam-resources",
                "active_prefix": "/exam-resources",
            },
        ]
    if role == "CADET_LEADER":
        return [
            {
                "label": "Leader Dashboard",
                "href": "/dashboard/leader",
                "active_prefix": "/dashboard",
            },
            {
                "label": "Mark Attendance",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
                "badge": pending,
            },
            {"label": "Leave Queue", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {
                "label": "Exam Resources",
                "href": "/exam-resources",
                "active_prefix": "/exam-resources",
            },
        ]
    if role == "JUO":
        return [
            {"label": "JUO Dashboard", "href": "/dashboard/juo", "active_prefix": "/dashboard"},
            {
                "label": "Attendance Review",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
                "badge": pending,
            },
            {"label": "Leave Queue", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {"label": "Publish Notice", "href": "/notices/new", "active_prefix": "/notices/new"},
            {"label": "Reports", "href": "/reports", "active_prefix": "/reports"},
            {
                "label": "Exam Resources",
                "href": "/exam-resources",
                "active_prefix": "/exam-resources",
            },
        ]
    if role == "ANO":
        return [
            {"label": "ANO Dashboard", "href": "/dashboard/ano", "active_prefix": "/dashboard"},
            {
                "label": "Attendance Approvals",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
                "badge": pending,
            },
            {"label": "Leave Approvals", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {"label": "Publish Notice", "href": "/notices/new", "active_prefix": "/notices/new"},
            {"label": "Roster", "href": "/admin/roster", "active_prefix": "/admin/roster"},
            {"label": "Squad Board", "href": "/admin/squads", "active_prefix": "/admin/squads"},
            {"label": "CSV Import", "href": "/admin/import", "active_prefix": "/admin/import"},
            {"label": "Reports", "href": "/reports", "active_prefix": "/reports"},
            {"label": "Audit Log", "href": "/admin/audit", "active_prefix": "/admin/audit"},
            {
                "label": "Exam Resources",
                "href": "/exam-resources",
                "active_prefix": "/exam-resources",
            },
        ]
    if role == "CO":
        return [
            {
                "label": "Battalion Dashboard",
                "href": "/dashboard/co",
                "active_prefix": "/dashboard",
            },
            {
                "label": "Escalated Leave",
                "href": "/leave",
                "active_prefix": "/leave",
                "badge": pending,
            },
            {
                "label": "Attendance Overview",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
            },
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {"label": "Publish Notice", "href": "/notices/new", "active_prefix": "/notices/new"},
            {
                "label": "Battalion Roster",
                "href": "/admin/roster",
                "active_prefix": "/admin/roster",
            },
            {"label": "Squad Board", "href": "/admin/squads", "active_prefix": "/admin/squads"},
            {"label": "Reports", "href": "/reports", "active_prefix": "/reports"},
            {"label": "Audit Log", "href": "/admin/audit", "active_prefix": "/admin/audit"},
            {
                "label": "Exam Resources",
                "href": "/exam-resources",
                "active_prefix": "/exam-resources",
            },
        ]
    return []


def _user_scope_summary(db: Session, user: User) -> tuple[str, str, str]:
    role = _role_str(user)
    cp = getattr(user, "cadet_profile", None)
    rank_val = (
        cp.rank.value
        if cp and hasattr(cp.rank, "value")
        else ("OFFICER" if role in {"ANO", "CO"} else "CADET")
    )
    if role == "CADET" and cp:
        sq = cp.squad.name if cp.squad else "Squad"
        comp = cp.company.name if cp.company else "Company"
        return rank_val, "SELF", f"{comp} / {sq}"
    if role == "CADET_LEADER" and cp:
        sq = cp.squad.name if cp.squad else "Squad"
        comp = cp.company.name if cp.company else "Company"
        return rank_val, "SQUAD", f"{comp} — {sq}"
    if role == "JUO" and cp:
        comp = cp.company.name if cp.company else "Company"
        return rank_val, "COMPANY", comp
    if role == "ANO":
        cont = db.query(Contingent).filter(Contingent.id == user.contingent_id).first()
        return rank_val, "CONTINGENT", cont.name if cont else "Contingent"
    if role == "CO":
        unit = db.query(Unit).filter(Unit.id == user.unit_id).first()
        return rank_val, "BATTALION", unit.name if unit else "Battalion"
    return rank_val, "UNIT", "CADENCE Unit"


def _build_base_context(request: Request, db: Session, user: User | None) -> dict[str, Any]:
    csrf = ensure_csrf_cookie(request)
    if user is None:
        return {
            "request": request,
            "user": {
                "id": None,
                "full_name": "Guest Visitor",
                "role": "GUEST",
                "rank": None,
                "scope_type": "PUBLIC",
                "scope_name": "Public Portal",
            },
            "nav_items": [],
            "bell": {"unread_notices": 0, "pending_actions": 0},
            "csrf_token": csrf,
            "current_path": request.url.path,
            "dev_mode": False,
        }

    role = _role_str(user)
    rank_val, scope_type, scope_name = _user_scope_summary(db, user)
    bell = get_bell_counts(db, user)
    return {
        "request": request,
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "role": role,
            "rank": rank_val,
            "scope_type": scope_type,
            "scope_name": scope_name,
        },
        "nav_items": _build_nav_items(role, bell),
        "bell": bell,
        "csrf_token": csrf,
        "current_path": request.url.path,
        "dev_mode": False,
    }


def _render_page(
    request: Request,
    template_name: str,
    db: Session,
    user: User | None,
    extra: dict[str, Any] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    ctx = _build_base_context(request, db, user)
    if extra:
        ctx.update(extra)
    resp = templates.TemplateResponse(
        request=request,
        name=template_name,
        context=ctx,
        status_code=status_code,
    )
    ensure_csrf_cookie(request, resp)
    return resp


def _require_auth_or_redirect(
    request: Request, db: Session, allowed_roles: set[str] | None = None
) -> tuple[User | None, RedirectResponse | HTMLResponse | None]:
    user = _get_optional_user(request, db)
    if user is None:
        return None, RedirectResponse(url=f"/login?next={request.url.path}", status_code=302)
    role = _role_str(user)
    if allowed_roles and role not in allowed_roles:
        return user, _render_page(
            request,
            "errors/403.html",
            db,
            user,
            extra={"message": f"Role '{role}' is not authorized to access this page."},
            status_code=403,
        )
    return user, None


def _compute_dashboard_cards(db: Session, user: User) -> list[dict[str, Any]]:
    role = _role_str(user)
    cp = getattr(user, "cadet_profile", None)
    bell = get_bell_counts(db, user)

    if role == "CADET":
        recs = (
            db.query(AttendanceRecord).filter(AttendanceRecord.cadet_id == cp.id).all()
            if cp
            else []
        )
        pct = _compute_pct_for_records(recs) if recs else 100.0
        pending_lv = (
            db.query(LeaveRequest)
            .filter(
                LeaveRequest.cadet_id == cp.id,
                LeaveRequest.status.in_(
                    [
                        LeaveStatus.PENDING_LEADER,
                        LeaveStatus.PENDING_JUO,
                        LeaveStatus.PENDING_ANO,
                        LeaveStatus.PENDING_CO,
                    ]
                ),
            )
            .count()
            if cp
            else 0
        )
        return [
            {
                "label": "Attendance Rate",
                "value": f"{pct}%",
                "subtitle": f"{len(recs)} parade records",
                "href": "/attendance/history",
                "accent": "olive",
            },
            {
                "label": "Pending Leave",
                "value": pending_lv,
                "subtitle": "Awaiting decision",
                "href": "/leave",
                "accent": "amber",
            },
            {
                "label": "Unread Notices",
                "value": bell["unread_notices"],
                "subtitle": "Unit bulletins",
                "href": "/notices",
                "accent": "navy",
            },
            {
                "label": "Exam Level",
                "value": "A / B / C",
                "subtitle": "Study library",
                "href": "/exam-resources",
                "accent": "khaki",
            },
        ]

    if role == "CADET_LEADER":
        sq_id = cp.squad_id if cp else None
        strength = (
            db.query(CadetProfile).filter(CadetProfile.squad_id == sq_id).count() if sq_id else 0
        )
        draft_sheets = (
            db.query(AttendanceSheet)
            .filter(AttendanceSheet.squad_id == sq_id, AttendanceSheet.status == SheetStatus.DRAFT)
            .count()
            if sq_id
            else 0
        )
        pending_lv = (
            db.query(LeaveRequest)
            .filter(
                LeaveRequest.squad_id == sq_id,
                LeaveRequest.status == LeaveStatus.PENDING_LEADER,
            )
            .count()
            if sq_id
            else 0
        )
        return [
            {
                "label": "Squad Strength",
                "value": strength,
                "subtitle": "Enrolled cadets",
                "accent": "olive",
            },
            {
                "label": "Draft Sheets",
                "value": draft_sheets,
                "subtitle": "Ready to mark",
                "href": "/attendance/review",
                "accent": "amber",
            },
            {
                "label": "Leave To Forward",
                "value": pending_lv,
                "subtitle": "Squad requests",
                "href": "/leave",
                "accent": "navy",
            },
            {
                "label": "Unread Notices",
                "value": bell["unread_notices"],
                "subtitle": "Company & unit",
                "href": "/notices",
                "accent": "khaki",
            },
        ]

    if role == "JUO":
        comp_id = cp.company_id if cp else None
        sheets_rev = (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.company_id == comp_id if comp_id else True,
                AttendanceSheet.status == SheetStatus.SUBMITTED,
            )
            .count()
        )
        leave_rev = (
            db.query(LeaveRequest)
            .filter(
                LeaveRequest.company_id == comp_id if comp_id else True,
                LeaveRequest.status == LeaveStatus.PENDING_JUO,
            )
            .count()
        )
        squads_cnt = db.query(Squad).filter(Squad.company_id == comp_id).count() if comp_id else 0
        return [
            {
                "label": "Company Squads",
                "value": squads_cnt,
                "subtitle": "Active squads",
                "accent": "olive",
            },
            {
                "label": "Sheets To Review",
                "value": sheets_rev,
                "subtitle": "Submitted by leaders",
                "href": "/attendance/review",
                "accent": "amber",
            },
            {
                "label": "Leave Queue",
                "value": leave_rev,
                "subtitle": "Pending JUO forward",
                "href": "/leave",
                "accent": "navy",
            },
            {
                "label": "Unread Notices",
                "value": bell["unread_notices"],
                "subtitle": "Unit bulletins",
                "href": "/notices",
                "accent": "khaki",
            },
        ]

    if role == "ANO":
        cont_id = user.contingent_id
        total_cadets = (
            db.query(CadetProfile)
            .filter(
                CadetProfile.contingent_id == cont_id
                if cont_id
                else CadetProfile.unit_id == user.unit_id
            )
            .count()
        )
        sheets_app = (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.contingent_id == cont_id
                if cont_id
                else AttendanceSheet.unit_id == user.unit_id,
                AttendanceSheet.status == SheetStatus.JUO_REVIEWED,
            )
            .count()
        )
        leave_app = (
            db.query(LeaveRequest)
            .filter(
                LeaveRequest.contingent_id == cont_id
                if cont_id
                else LeaveRequest.unit_id == user.unit_id,
                LeaveRequest.status == LeaveStatus.PENDING_ANO,
            )
            .count()
        )
        return [
            {
                "label": "Contingent Roster",
                "value": total_cadets,
                "subtitle": "Enrolled cadets",
                "href": "/admin/roster",
                "accent": "olive",
            },
            {
                "label": "Sheets To Approve",
                "value": sheets_app,
                "subtitle": "JUO reviewed",
                "href": "/attendance/review",
                "accent": "amber",
            },
            {
                "label": "Leave Decisions",
                "value": leave_app,
                "subtitle": "Pending ANO",
                "href": "/leave",
                "accent": "navy",
            },
            {
                "label": "Unread Notices",
                "value": bell["unread_notices"],
                "subtitle": "Battalion notices",
                "href": "/notices",
                "accent": "khaki",
            },
        ]

    # CO
    total_cadets = db.query(CadetProfile).filter(CadetProfile.unit_id == user.unit_id).count()
    cont_cnt = db.query(Contingent).filter(Contingent.unit_id == user.unit_id).count()
    escalated = (
        db.query(LeaveRequest)
        .filter(LeaveRequest.unit_id == user.unit_id, LeaveRequest.status == LeaveStatus.PENDING_CO)
        .count()
    )
    all_recs = db.query(AttendanceRecord).filter(AttendanceRecord.unit_id == user.unit_id).all()
    pct = _compute_pct_for_records(all_recs)
    return [
        {
            "label": "Battalion Strength",
            "value": total_cadets,
            "subtitle": f"{cont_cnt} contingents",
            "href": "/admin/roster",
            "accent": "olive",
        },
        {
            "label": "Avg Attendance",
            "value": f"{pct}%",
            "subtitle": "All unit parades",
            "href": "/reports",
            "accent": "navy",
        },
        {
            "label": "Leave Escalations",
            "value": escalated,
            "subtitle": "Pending CO decision",
            "href": "/leave",
            "accent": "amber",
        },
        {
            "label": "Unread Notices",
            "value": bell["unread_notices"],
            "subtitle": "Unit communications",
            "href": "/notices",
            "accent": "khaki",
        },
    ]


# ---------------------------------------------------------------------------
# Public & Auth Pages
# ---------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
@router.get("/guest", response_class=HTMLResponse)
def public_home(request: Request, db: Session = Depends(get_db)) -> HTMLResponse:
    user = _get_optional_user(request, db)
    public_notices = (
        db.query(Notice)
        .filter(Notice.is_public.is_(True))
        .order_by(Notice.created_at.desc())
        .limit(10)
        .all()
    )
    resources = list_exam_resources(db)
    return _render_page(
        request,
        "guest/home.html",
        db,
        user,
        extra={
            "public_notices": [
                {"id": n.id, "title": n.title, "content": n.body} for n in public_notices
            ],
            "exam_resources": resources,
        },
    )


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    if user:
        role = _role_str(user)
        return RedirectResponse(url=ROLE_DASHBOARD_MAP.get(role, "/dashboard"), status_code=302)
    return _render_page(request, "auth/login.html", db, None)


@router.get("/mfa/setup", response_class=HTMLResponse)
def mfa_setup_page(request: Request, db: Session = Depends(get_db)):
    user = _get_mfa_or_active_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    mfa_data = setup_mfa(db, user)
    return _render_page(
        request,
        "auth/mfa_setup.html",
        db,
        user if _get_optional_user(request, db) else None,
        extra={
            "qr_data_uri": mfa_data.qr_code_data_uri,
            "secret_key": mfa_data.secret,
        },
    )


@router.get("/mfa/verify", response_class=HTMLResponse)
def mfa_verify_page(request: Request, db: Session = Depends(get_db)):
    user = _get_mfa_or_active_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    email = user.email or ""
    parts = email.split("@", 1)
    masked = f"{parts[0][:2]}***@{parts[1]}" if len(parts) == 2 else email
    return _render_page(
        request,
        "auth/mfa_verify.html",
        db,
        None,
        extra={"masked_email": masked, "active_method": "totp"},
    )


@router.get("/change-password", response_class=HTMLResponse)
def change_password_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db)
    if err:
        return err
    return _render_page(request, "auth/change_password.html", db, user)


# ---------------------------------------------------------------------------
# Role Dashboards
# ---------------------------------------------------------------------------


@router.get("/dashboard")
def dashboard_redirect(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    role = _role_str(user)
    return RedirectResponse(url=ROLE_DASHBOARD_MAP.get(role, "/dashboard/cadet"), status_code=302)


@router.get("/dashboard/cadet", response_class=HTMLResponse)
def cadet_dashboard(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    cp = getattr(user, "cadet_profile", None)
    recs = db.query(AttendanceRecord).filter(AttendanceRecord.cadet_id == cp.id).all() if cp else []
    pct = _compute_pct_for_records(recs) if recs else 100.0
    next_p = (
        db.query(Parade)
        .filter(Parade.unit_id == user.unit_id)
        .order_by(Parade.scheduled_at.desc())
        .first()
    )
    leaves = (
        db.query(LeaveRequest)
        .filter(LeaveRequest.cadet_id == cp.id)
        .order_by(LeaveRequest.created_at.desc())
        .all()
        if cp
        else []
    )
    pending_cnt = sum(
        1
        for lv in leaves
        if lv.status
        in (
            LeaveStatus.PENDING_LEADER,
            LeaveStatus.PENDING_JUO,
            LeaveStatus.PENDING_ANO,
            LeaveStatus.PENDING_CO,
        )
    )
    approved_cnt = sum(1 for lv in leaves if lv.status == LeaveStatus.APPROVED)
    rejected_cnt = sum(1 for lv in leaves if lv.status == LeaveStatus.REJECTED)
    latest_lv = leaves[0] if leaves else None

    return _render_page(
        request,
        "dashboards/cadet.html",
        db,
        user,
        extra={
            "stat_cards": _compute_dashboard_cards(db, user),
            "attendance_pct": pct,
            "next_parade": (
                {
                    "title": next_p.title,
                    "scheduled_at": next_p.scheduled_at.isoformat() if next_p.scheduled_at else "",
                    "venue": next_p.location or "Parade Ground",
                    "dress_code": "FSM",
                }
                if next_p
                else None
            ),
            "unread_notices": [
                {"id": n.id, "title": n.title, "content": n.body}
                for n in list_notices(db, user)[:4]
            ],
            "leave_summary": {
                "pending": pending_cnt,
                "approved": approved_cnt,
                "rejected": rejected_cnt,
                "latest": (
                    {
                        "id": latest_lv.id,
                        "dates": f"{latest_lv.from_date} → {latest_lv.to_date}",
                        "status": latest_lv.status.value,
                    }
                    if latest_lv
                    else None
                ),
            },
            "charts": {
                "attendance_trend": {
                    "type": "line",
                    "labels": ["Parade 1", "Parade 2", "Current"],
                    "datasets": [{"label": "Attendance %", "data": [pct, pct, pct]}],
                }
            },
        },
    )


@router.get("/dashboard/leader", response_class=HTMLResponse)
def leader_dashboard(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    cp = getattr(user, "cadet_profile", None)
    squad = cp.squad if cp else db.query(Squad).filter(Squad.unit_id == user.unit_id).first()
    squad_id = squad.id if squad else None
    strength = (
        db.query(CadetProfile).filter(CadetProfile.squad_id == squad_id).count() if squad_id else 0
    )

    sheets = (
        db.query(AttendanceSheet)
        .filter(AttendanceSheet.squad_id == squad_id)
        .order_by(AttendanceSheet.created_at.desc())
        .limit(8)
        .all()
        if squad_id
        else []
    )
    pending_sheets = [
        {
            "id": s.id,
            "parade_title": s.parade.title if s.parade else "Parade",
            "parade_at": s.parade.scheduled_at.isoformat()
            if s.parade and s.parade.scheduled_at
            else "",
            "status": s.status.value,
            "allowed_actions": ["MARK", "OPEN"],
        }
        for s in sheets
    ]

    leaves = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.squad_id == squad_id,
            LeaveRequest.status == LeaveStatus.PENDING_LEADER,
        )
        .all()
        if squad_id
        else []
    )
    pending_leave = [
        {
            "id": lv.id,
            "cadet_name": lv.cadet.user.full_name if lv.cadet and lv.cadet.user else "Cadet",
            "reason": lv.reason,
            "from_date": lv.from_date.isoformat(),
            "to_date": lv.to_date.isoformat(),
            "allowed_actions": ["FORWARD", "VIEW"],
        }
        for lv in leaves
    ]

    abs_recs = (
        db.query(AttendanceRecord)
        .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
        .filter(
            AttendanceSheet.squad_id == squad_id,
            AttendanceRecord.status.in_([AttendanceStatus.ABSENT, AttendanceStatus.LEAVE]),
        )
        .limit(10)
        .all()
        if squad_id
        else []
    )
    absentees_today = [
        {
            "full_name": r.cadet.user.full_name if r.cadet and r.cadet.user else "Cadet",
            "cadet_no": r.cadet.cadet_no if r.cadet else "",
            "status": r.status.value,
        }
        for r in abs_recs
    ]

    return _render_page(
        request,
        "dashboards/cadet_leader.html",
        db,
        user,
        extra={
            "stat_cards": _compute_dashboard_cards(db, user),
            "squad": {
                "name": squad.name if squad else "Squad",
                "company_name": squad.company.name if squad and squad.company else "Company",
                "strength": strength,
            },
            "absentees_today": absentees_today,
            "pending_sheets": pending_sheets,
            "pending_leave": pending_leave,
            "charts": {
                "squad_attendance": {
                    "type": "bar",
                    "labels": ["Present", "Absent / Leave"],
                    "datasets": [
                        {
                            "label": "Cadets",
                            "data": [
                                max(0, strength - len(absentees_today)),
                                len(absentees_today),
                            ],
                        }
                    ],
                }
            },
        },
    )


@router.get("/dashboard/juo", response_class=HTMLResponse)
def juo_dashboard(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"JUO", "ANO", "CO"})
    if err:
        return err
    cp = getattr(user, "cadet_profile", None)
    company = (
        cp.company if cp else db.query(Company).filter(Company.unit_id == user.unit_id).first()
    )
    comp_id = company.id if company else None
    squads = db.query(Squad).filter(Squad.company_id == comp_id).all() if comp_id else []
    strength = (
        db.query(CadetProfile).filter(CadetProfile.company_id == comp_id).count() if comp_id else 0
    )

    sheets = (
        db.query(AttendanceSheet)
        .filter(
            AttendanceSheet.company_id == comp_id if comp_id else True,
            AttendanceSheet.status == SheetStatus.SUBMITTED,
        )
        .all()
    )
    sheets_to_review = [
        {
            "id": s.id,
            "squad_name": s.squad.name if s.squad else "Squad",
            "parade_title": s.parade.title if s.parade else "Parade",
            "submitted_at": s.submitted_at.isoformat() if s.submitted_at else "",
            "status": s.status.value,
            "allowed_actions": ["REVIEW", "OPEN"],
        }
        for s in sheets
    ]

    leaves = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.company_id == comp_id if comp_id else True,
            LeaveRequest.status.in_([LeaveStatus.PENDING_LEADER, LeaveStatus.PENDING_JUO]),
        )
        .all()
    )
    leave_queue = [
        {
            "id": lv.id,
            "cadet_name": lv.cadet.user.full_name if lv.cadet and lv.cadet.user else "Cadet",
            "squad_name": lv.squad.name if lv.squad else "Squad",
            "from_date": lv.from_date.isoformat(),
            "to_date": lv.to_date.isoformat(),
            "status": lv.status.value,
            "allowed_actions": ["FORWARD", "VIEW"],
        }
        for lv in leaves
    ]

    sq_labels = []
    sq_data = []
    for sq in squads:
        recs = (
            db.query(AttendanceRecord)
            .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
            .filter(AttendanceSheet.squad_id == sq.id)
            .all()
        )
        sq_labels.append(sq.name)
        sq_data.append(_compute_pct_for_records(recs))

    return _render_page(
        request,
        "dashboards/juo.html",
        db,
        user,
        extra={
            "stat_cards": _compute_dashboard_cards(db, user),
            "company": {
                "name": company.name if company else "Company",
                "contingent_name": company.contingent.name
                if company and company.contingent
                else "Contingent",
                "squads_count": len(squads),
                "strength": strength,
            },
            "sheets_to_review": sheets_to_review,
            "leave_queue": leave_queue,
            "charts": {
                "company_by_squad": {
                    "type": "bar",
                    "labels": sq_labels or ["No Squads"],
                    "datasets": [{"label": "Attendance %", "data": sq_data or [0]}],
                }
            },
        },
    )


@router.get("/dashboard/ano", response_class=HTMLResponse)
def ano_dashboard(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"ANO", "CO"})
    if err:
        return err
    cont = (
        db.query(Contingent).filter(Contingent.id == user.contingent_id).first()
        if user.contingent_id
        else db.query(Contingent).filter(Contingent.unit_id == user.unit_id).first()
    )
    cont_id = cont.id if cont else None
    unit = db.query(Unit).filter(Unit.id == user.unit_id).first()
    comps = db.query(Company).filter(Company.contingent_id == cont_id).all() if cont_id else []
    cps = (
        db.query(CadetProfile)
        .filter(
            CadetProfile.contingent_id == cont_id
            if cont_id
            else CadetProfile.unit_id == user.unit_id
        )
        .all()
    )
    sd_cnt = sum(1 for c in cps if (c.division or "SD").upper() == "SD")
    sw_cnt = sum(1 for c in cps if (c.division or "").upper() == "SW")

    sheets = (
        db.query(AttendanceSheet)
        .filter(
            AttendanceSheet.contingent_id == cont_id if cont_id else True,
            AttendanceSheet.status.in_([SheetStatus.SUBMITTED, SheetStatus.JUO_REVIEWED]),
        )
        .all()
    )
    leaves = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.contingent_id == cont_id if cont_id else True,
            LeaveRequest.status.in_([LeaveStatus.PENDING_JUO, LeaveStatus.PENDING_ANO]),
        )
        .all()
    )
    approvals_pending = [
        {
            "kind": "Attendance",
            "title": s.parade.title if s.parade else "Parade",
            "subtitle": s.squad.name if s.squad else "Squad",
            "status": s.status.value,
            "href": f"/attendance/sheet/{s.id}?view=approval",
            "allowed_actions": ["APPROVE", "OPEN"],
        }
        for s in sheets
    ] + [
        {
            "kind": "Leave",
            "title": lv.cadet.user.full_name if lv.cadet and lv.cadet.user else "Cadet",
            "subtitle": f"{lv.from_date} → {lv.to_date}",
            "status": lv.status.value,
            "href": f"/leave/{lv.id}",
            "allowed_actions": ["DECIDE", "OPEN"],
        }
        for lv in leaves
    ]

    lv_all = db.query(LeaveRequest).filter(LeaveRequest.unit_id == user.unit_id).all()
    lv_approved = sum(1 for x in lv_all if x.status == LeaveStatus.APPROVED)
    lv_pending = sum(
        1
        for x in lv_all
        if x.status
        in (
            LeaveStatus.PENDING_LEADER,
            LeaveStatus.PENDING_JUO,
            LeaveStatus.PENDING_ANO,
            LeaveStatus.PENDING_CO,
        )
    )
    lv_rejected = sum(1 for x in lv_all if x.status == LeaveStatus.REJECTED)

    return _render_page(
        request,
        "dashboards/ano.html",
        db,
        user,
        extra={
            "stat_cards": _compute_dashboard_cards(db, user),
            "contingent": {
                "name": cont.name if cont else "Contingent",
                "battalion_name": unit.name if unit else "Battalion",
                "companies_count": len(comps),
            },
            "roster_counts": {
                "total": len(cps),
                "sd": sd_cnt,
                "sw": sw_cnt,
                "on_leave": lv_approved,
            },
            "approvals_pending": approvals_pending,
            "charts": {
                "contingent_trend": {
                    "type": "bar",
                    "labels": [c.name for c in comps] or ["Contingent"],
                    "datasets": [
                        {
                            "label": "Cadets",
                            "data": [
                                db.query(CadetProfile)
                                .filter(CadetProfile.company_id == c.id)
                                .count()
                                for c in comps
                            ]
                            or [len(cps)],
                        }
                    ],
                },
                "leave_stats": {
                    "type": "doughnut",
                    "labels": ["Approved", "Pending", "Rejected"],
                    "datasets": [
                        {"label": "Leave", "data": [lv_approved, lv_pending, lv_rejected]}
                    ],
                },
            },
        },
    )


@router.get("/dashboard/co", response_class=HTMLResponse)
def co_dashboard(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CO"})
    if err:
        return err
    unit = db.query(Unit).filter(Unit.id == user.unit_id).first()
    conts = db.query(Contingent).filter(Contingent.unit_id == user.unit_id).all()
    total_strength = db.query(CadetProfile).filter(CadetProfile.unit_id == user.unit_id).count()
    all_recs = db.query(AttendanceRecord).filter(AttendanceRecord.unit_id == user.unit_id).all()
    avg_pct = _compute_pct_for_records(all_recs)

    comp_rows = []
    for c in conts:
        ano_u = db.query(User).filter(User.contingent_id == c.id, User.role == Role.ANO).first()
        c_strength = db.query(CadetProfile).filter(CadetProfile.contingent_id == c.id).count()
        c_recs = db.query(AttendanceRecord).filter(AttendanceRecord.contingent_id == c.id).all()
        c_pending = (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.contingent_id == c.id,
                AttendanceSheet.status != SheetStatus.LOCKED,
            )
            .count()
        )
        comp_rows.append(
            {
                "name": c.name,
                "ano_name": ano_u.full_name if ano_u else "Unassigned",
                "strength": c_strength,
                "attendance_pct": _compute_pct_for_records(c_recs),
                "pending_approvals": c_pending,
            }
        )

    escalations = [
        {
            "id": lv.id,
            "cadet_name": lv.cadet.user.full_name if lv.cadet and lv.cadet.user else "Cadet",
            "contingent_name": lv.cadet.squad.company.contingent.name
            if lv.cadet and lv.cadet.squad
            else "",
            "escalation_reason": lv.reason,
            "from_date": lv.from_date.isoformat(),
            "to_date": lv.to_date.isoformat(),
            "allowed_actions": ["DECIDE", "VIEW"],
        }
        for lv in db.query(LeaveRequest)
        .filter(LeaveRequest.unit_id == user.unit_id, LeaveRequest.status == LeaveStatus.PENDING_CO)
        .all()
    ]

    return _render_page(
        request,
        "dashboards/co.html",
        db,
        user,
        extra={
            "stat_cards": _compute_dashboard_cards(db, user),
            "battalion": {
                "name": unit.name if unit else "Battalion",
                "contingents_count": len(conts),
                "total_strength": total_strength,
                "avg_attendance_pct": avg_pct,
            },
            "contingent_comparison": comp_rows,
            "escalations": escalations,
            "charts": {
                "battalion_by_contingent": {
                    "type": "bar",
                    "labels": [r["name"] for r in comp_rows] or ["No Contingents"],
                    "datasets": [
                        {
                            "label": "Attendance %",
                            "data": [r["attendance_pct"] for r in comp_rows] or [0],
                        }
                    ],
                }
            },
        },
    )


# ---------------------------------------------------------------------------
# Attendance Pages
# ---------------------------------------------------------------------------


@router.get("/attendance/sheet/{sheet_id}", response_class=HTMLResponse)
def attendance_sheet_page(
    request: Request,
    sheet_id: str,
    view: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    vm = build_sheet_view_model(db, user, sheet_id)
    role = _role_str(user)
    use_approval = (
        view == "approval"
        or (view is None and role in {"JUO", "ANO", "CO"})
        or vm["status"] != "DRAFT"
    )
    tmpl = "attendance/approval.html" if use_approval else "attendance/marking_sheet.html"
    return _render_page(
        request,
        tmpl,
        db,
        user,
        extra={"sheet": vm, "allowed_actions": vm["allowed_actions"]},
    )


@router.get("/attendance/review", response_class=HTMLResponse)
def attendance_review_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    role = _role_str(user)
    cp = getattr(user, "cadet_profile", None)
    q = db.query(AttendanceSheet).filter(AttendanceSheet.unit_id == user.unit_id)
    if role == "CADET_LEADER" and cp:
        q = q.filter(AttendanceSheet.squad_id == cp.squad_id)
    elif role == "JUO" and cp:
        q = q.filter(AttendanceSheet.company_id == cp.company_id)
    elif role == "ANO" and user.contingent_id:
        q = q.filter(AttendanceSheet.contingent_id == user.contingent_id)

    sheets = q.order_by(AttendanceSheet.created_at.desc()).all()
    submitter_ids = {s.submitted_by_id for s in sheets if s.submitted_by_id}
    submitter_map = (
        {
            u.id: u.full_name
            for u in db.query(User).filter(User.id.in_(submitter_ids)).all()
        }
        if submitter_ids
        else {}
    )
    items = []
    for s in sheets:
        st = s.status.value if hasattr(s.status, "value") else str(s.status)
        view_mode = "marking" if st == "DRAFT" and role == "CADET_LEADER" else "approval"
        items.append(
            {
                "id": s.id,
                "parade": s.parade.title if s.parade else "Parade",
                "squad": s.squad.name if s.squad else "Squad",
                "submitted_by": submitter_map.get(s.submitted_by_id, "Pending")
                if s.submitted_by_id
                else "Pending",
                "status": st,
                "actions": (
                    f'<a href="/attendance/sheet/{s.id}?view={view_mode}" '
                    'class="btn btn-xs btn-cadence">Open</a>'
                ),
            }
        )
    squads_q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
    if role == "CADET_LEADER" and cp:
        squads_q = squads_q.filter(Squad.id == cp.squad_id)
    elif role == "JUO" and cp:
        squads_q = squads_q.filter(Squad.company_id == cp.company_id)
    elif role == "ANO" and user.contingent_id:
        squads_q = squads_q.filter(Squad.contingent_id == user.contingent_id)
    scoped_squads = [
        {"id": sq.id, "name": sq.name}
        for sq in squads_q.order_by(Squad.name.asc()).all()
    ]

    return _render_page(
        request,
        "attendance/review_list.html",
        db,
        user,
        extra={
            "items": items,
            "can_create_parade": role in {"JUO", "ANO", "CO"},
            "squads": scoped_squads,
            "default_parade_date": datetime.now().strftime("%Y-%m-%dT06:30"),
        },
    )


@router.get("/attendance/history", response_class=HTMLResponse)
def attendance_history_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    cp = getattr(user, "cadet_profile", None)
    recs = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.cadet_id == cp.id)
        .order_by(AttendanceRecord.created_at.desc())
        .all()
        if cp
        else []
    )
    pct = _compute_pct_for_records(recs) if recs else 0.0
    counts = {"PRESENT": 0, "ABSENT": 0, "LEAVE": 0, "LATE": 0}
    items = []
    chronological: list[tuple[date, str, str]] = []
    for r in recs:
        parade = r.sheet.parade if r.sheet else None
        st = r.status.value if hasattr(r.status, "value") else str(r.status)
        if st in counts:
            counts[st] += 1
        rec_date = (
            parade.parade_date
            if parade and parade.parade_date
            else (r.created_at.date() if r.created_at else date.today())
        )
        p_title = parade.title if parade else "Parade"
        chronological.append((rec_date, p_title, st))
        items.append(
            {
                "parade": p_title,
                "date": parade.parade_date.isoformat() if parade and parade.parade_date else "",
                "status": st,
                "remark": r.remarks or "",
            }
        )

    chronological.sort(key=lambda entry: entry[0])
    attended_statuses = {"PRESENT", "LATE"}
    month_buckets: dict[str, dict[str, Any]] = {}
    for rec_date, _p_title, st in chronological:
        ym_key = rec_date.strftime("%Y-%m")
        if ym_key not in month_buckets:
            month_buckets[ym_key] = {
                "label": rec_date.strftime("%b %Y"),
                "attended": 0,
                "total": 0,
            }
        month_buckets[ym_key]["total"] += 1
        if st in attended_statuses:
            month_buckets[ym_key]["attended"] += 1

    if not chronological:
        chart_labels = ["No Parades Recorded"]
        chart_data = [0.0]
        chart_label = "Attendance %"
    elif len(month_buckets) >= 2:
        ordered_months = sorted(month_buckets.keys())
        chart_labels = [month_buckets[k]["label"] for k in ordered_months]
        chart_data = [
            round(month_buckets[k]["attended"] / month_buckets[k]["total"] * 100.0, 1)
            for k in ordered_months
        ]
        chart_label = "Monthly Attendance %"
    else:
        chart_labels = []
        chart_data = []
        attended_running = 0
        for idx, (rec_date, p_title, st) in enumerate(chronological[-10:], start=1):
            if st in attended_statuses:
                attended_running += 1
            chart_labels.append(f"{p_title[:14]} ({rec_date.strftime('%d %b')})")
            chart_data.append(round(attended_running / idx * 100.0, 1))
        chart_label = "Cumulative Attendance %"

    return _render_page(
        request,
        "attendance/history.html",
        db,
        user,
        extra={
            "attendance_pct": pct,
            "counts": counts,
            "items": items,
            "charts": {
                "attendance_history": {
                    "type": "bar",
                    "labels": chart_labels,
                    "datasets": [{"label": chart_label, "data": chart_data}],
                    "suggested_max": 100,
                }
            },
        },
    )


# ---------------------------------------------------------------------------
# Leave Pages (with JSON compatibility on /leave and /leave/{id})
# ---------------------------------------------------------------------------


@router.get("/leave/apply", response_class=HTMLResponse)
def leave_apply_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET", "CADET_LEADER", "JUO"})
    if err:
        return err
    return _render_page(request, "leave/apply.html", db, user)


@router.get("/leave")
def leave_queue_or_api(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
):
    if not _wants_html(request):
        # Delegate to JSON API with strict Bearer/cookie auth
        user = get_current_user(
            token=(
                request.headers.get("authorization", "").split(" ", 1)[1].strip()
                if request.headers.get("authorization", "").lower().startswith("bearer ")
                else request.cookies.get("access_token")
            ),
            db=db,
        )
        return list_leave_requests(db, user, status_filter=status_filter)

    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    leaves = list_leave_requests(db, user, status_filter=status_filter)
    rows = [
        {
            "id": lv.id,
            "cadet_name": lv.cadet_name or "Cadet",
            "from_date": str(lv.from_date),
            "to_date": str(lv.to_date),
            "status": lv.status,
            "actions": f'<a href="/leave/{lv.id}" class="btn btn-xs btn-outline">View</a>',
        }
        for lv in leaves
    ]
    return _render_page(request, "leave/queue.html", db, user, extra={"items": rows})


@router.get("/leave/{leave_id}")
def leave_detail_or_api(
    leave_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    if not _wants_html(request):
        user = get_current_user(
            token=(
                request.headers.get("authorization", "").split(" ", 1)[1].strip()
                if request.headers.get("authorization", "").lower().startswith("bearer ")
                else request.cookies.get("access_token")
            ),
            db=db,
        )
        return get_leave_request(db, user, leave_id)

    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err

    leave_resp = get_leave_request(db, user, leave_id)
    leave_obj = db.query(LeaveRequest).filter(LeaveRequest.id == leave_id).first()
    steps = (
        db.query(ApprovalStep)
        .filter(ApprovalStep.leave_request_id == leave_id)
        .order_by(ApprovalStep.created_at.asc())
        .all()
    )
    timeline = [
        {
            "label": st.action.replace("_", " ").title(),
            "actor": st.actor.full_name if st.actor else "System",
            "state": "done",
            "at": st.created_at.isoformat() if st.created_at else "",
        }
        for st in steps
    ]
    role = _role_str(user)
    st_val = leave_resp.status
    allowed_actions: list[str] = []
    if st_val in {"PENDING_LEADER", "PENDING_JUO"} and role in {"CADET_LEADER", "JUO"}:
        allowed_actions.extend(["FORWARD", "REJECT"])
    if st_val in {"PENDING_LEADER", "PENDING_JUO", "PENDING_ANO"} and role == "ANO":
        allowed_actions.extend(["APPROVE", "REJECT"])
    if st_val in {"PENDING_ANO", "PENDING_CO"} and role == "CO":
        allowed_actions.extend(["APPROVE", "REJECT"])
    if (
        leave_obj
        and getattr(user, "cadet_profile", None)
        and leave_obj.cadet_id == user.cadet_profile.id
        and st_val in {"PENDING_LEADER", "PENDING_JUO", "PENDING_ANO", "PENDING_CO"}
    ):
        allowed_actions.append("CANCEL")

    return _render_page(
        request,
        "leave/detail.html",
        db,
        user,
        extra={
            "leave": {
                "id": leave_resp.id,
                "cadet_name": leave_resp.cadet_name or "Cadet",
                "status": st_val,
                "from_date": str(leave_resp.from_date),
                "to_date": str(leave_resp.to_date),
                "reason": leave_resp.reason,
                "timeline": timeline,
            },
            "allowed_actions": allowed_actions,
        },
    )


# ---------------------------------------------------------------------------
# Notices Pages (with JSON compatibility on /notices and /notices/{id})
# ---------------------------------------------------------------------------


@router.get("/notices/new", response_class=HTMLResponse)
def notice_create_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"JUO", "ANO", "CO"})
    if err:
        return err
    role = _role_str(user)
    scope_options: list[dict[str, str]] = []
    if role in {"ANO", "CO"} and user.unit_id:
        scope_options.append({"value": f"BATTALION:{user.unit_id}", "label": "Whole Battalion"})
    if user.contingent_id:
        scope_options.append(
            {"value": f"CONTINGENT:{user.contingent_id}", "label": "My Contingent"}
        )
    cp = getattr(user, "cadet_profile", None)
    if cp and cp.company_id:
        scope_options.append({"value": f"COMPANY:{cp.company_id}", "label": "My Company"})
    if cp and cp.squad_id:
        scope_options.append({"value": f"SQUAD:{cp.squad_id}", "label": "My Squad"})
    if not scope_options:
        scope_options.append({"value": "BATTALION", "label": "Unit"})

    return _render_page(
        request, "notices/create.html", db, user, extra={"scope_options": scope_options}
    )


@router.get("/notices")
def notices_page_or_api(request: Request, db: Session = Depends(get_db)):
    if not _wants_html(request):
        user = get_current_user(
            token=(
                request.headers.get("authorization", "").split(" ", 1)[1].strip()
                if request.headers.get("authorization", "").lower().startswith("bearer ")
                else request.cookies.get("access_token")
            ),
            db=db,
        )
        return list_notices(db, user)

    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    notices = list_notices(db, user)
    read_ids = {
        r.notice_id for r in db.query(NoticeReceipt).filter(NoticeReceipt.user_id == user.id).all()
    }
    items = [
        {
            "id": n.id,
            "title": n.title,
            "content": n.body,
            "created_at": n.created_at.isoformat() if n.created_at else "",
            "read": n.id in read_ids,
        }
        for n in notices
    ]
    return _render_page(
        request,
        "notices/inbox.html",
        db,
        user,
        extra={"items": items, "unread_count": sum(1 for i in items if not i["read"])},
    )


@router.get("/notices/{notice_id}")
def notice_detail_api(notice_id: str, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(
        token=(
            request.headers.get("authorization", "").split(" ", 1)[1].strip()
            if request.headers.get("authorization", "").lower().startswith("bearer ")
            else request.cookies.get("access_token")
        ),
        db=db,
    )
    return get_notice(db, user, notice_id)


# ---------------------------------------------------------------------------
# Tasks Pages (with JSON compatibility on /tasks and /tasks/{id})
# ---------------------------------------------------------------------------


@router.get("/tasks")
def tasks_page_or_api(
    request: Request,
    status_filter: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
):
    if not _wants_html(request):
        user = get_current_user(
            token=(
                request.headers.get("authorization", "").split(" ", 1)[1].strip()
                if request.headers.get("authorization", "").lower().startswith("bearer ")
                else request.cookies.get("access_token")
            ),
            db=db,
        )
        return list_tasks(db, user, status_filter=status_filter)

    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err

    clean_status = (status_filter or "").strip().upper() or None
    tasks = list_tasks(db, user, status_filter=clean_status)
    role = _role_str(user)
    cp = getattr(user, "cadet_profile", None)
    can_create_task = role in {"CADET_LEADER", "JUO", "ANO", "CO"}

    squads = []
    assignees = []
    if can_create_task:
        sq_q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
        if role == "CADET_LEADER" and cp:
            sq_q = sq_q.filter(Squad.id == cp.squad_id)
        elif role == "JUO" and cp:
            sq_q = sq_q.filter(Squad.company_id == cp.company_id)
        elif role == "ANO" and user.contingent_id:
            sq_q = sq_q.filter(Squad.contingent_id == user.contingent_id)
        squads = [{"id": s.id, "name": s.name} for s in sq_q.order_by(Squad.name.asc()).all()]

        cp_q = db.query(CadetProfile).filter(CadetProfile.unit_id == user.unit_id)
        if role == "CADET_LEADER" and cp:
            cp_q = cp_q.filter(CadetProfile.squad_id == cp.squad_id)
        elif role == "JUO" and cp:
            cp_q = cp_q.filter(CadetProfile.company_id == cp.company_id)
        elif role == "ANO" and user.contingent_id:
            cp_q = cp_q.filter(CadetProfile.contingent_id == user.contingent_id)
        for profile in cp_q.order_by(CadetProfile.cadet_no.asc()).all():
            if profile.user and profile.user.is_active:
                assignees.append(
                    {
                        "user_id": profile.user.id,
                        "full_name": profile.user.full_name,
                        "cadet_no": profile.cadet_no,
                        "squad_name": profile.squad.name if profile.squad else "",
                    }
                )

    return _render_page(
        request,
        "tasks/list.html",
        db,
        user,
        extra={
            "tasks": tasks,
            "active_status": clean_status or "ALL",
            "status_choices": [s.value for s in TaskStatus],
            "priority_choices": [p.value for p in TaskPriority],
            "can_create_task": can_create_task,
            "squads": squads,
            "assignees": assignees,
            "default_due_date": date.today().isoformat(),
        },
    )


@router.get("/tasks/{task_id}")
def task_detail_or_api(
    task_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    if not _wants_html(request):
        user = get_current_user(
            token=(
                request.headers.get("authorization", "").split(" ", 1)[1].strip()
                if request.headers.get("authorization", "").lower().startswith("bearer ")
                else request.cookies.get("access_token")
            ),
            db=db,
        )
        return get_task(db, user, task_id)

    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err

    task = get_task(db, user, task_id)
    role = _role_str(user)
    cp = getattr(user, "cadet_profile", None)
    user_squad = cp.squad_id if cp else None
    is_assignee = (task.assignee_id == user.id) or (
        task.assignee_id is None and user_squad is not None and task.squad_id == user_squad
    )
    is_open = task.status in {TaskStatus.TODO.value, TaskStatus.IN_PROGRESS.value}
    can_start = is_assignee and task.status == TaskStatus.TODO.value
    can_submit = is_assignee and is_open
    can_review = role in {"CADET_LEADER", "JUO", "ANO", "CO"} and is_open

    return _render_page(
        request,
        "tasks/detail.html",
        db,
        user,
        extra={
            "task": task,
            "can_start": can_start,
            "can_submit": can_submit,
            "can_review": can_review,
        },
    )


# ---------------------------------------------------------------------------
# Exam Resources, Reports, Admin & Errors
# ---------------------------------------------------------------------------


@router.get("/exam-resources", response_class=HTMLResponse)
def exam_resources_page(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    role = _role_str(user) if user else "GUEST"
    items = list_exam_resources(db)
    return _render_page(
        request,
        "exam_resources/list.html",
        db,
        user,
        extra={
            "items": items,
            "levels": ["A", "B", "C"],
            "can_manage": role in {"ANO", "CO"},
        },
    )


def _reports_context(
    db: Session,
    user: User,
    from_raw: str | None = None,
    to_raw: str | None = None,
    level: str | None = None,
) -> dict[str, Any]:
    clean_from_str = (from_raw or "").strip()
    clean_to_str = (to_raw or "").strip()
    clean_level = (level or "").strip().lower() or "battalion"
    parsed_from: date | None = None
    parsed_to: date | None = None
    err_msg: str | None = None

    try:
        if clean_from_str:
            parsed_from = date.fromisoformat(clean_from_str)
        if clean_to_str:
            parsed_to = date.fromisoformat(clean_to_str)
    except ValueError:
        err_msg = "Invalid date format. Expected YYYY-MM-DD."

    att_summary = None
    leave_summary = None
    if not err_msg:
        try:
            att_summary = get_attendance_summary(
                db, user, from_date=parsed_from, to_date=parsed_to, level=clean_level
            )
            leave_summary = get_leave_summary(
                db, user, from_date=parsed_from, to_date=parsed_to, level=clean_level
            )
        except HTTPException as exc:
            err_msg = str(exc.detail)

    q_params: list[tuple[str, str]] = [("format", "csv")]
    if clean_from_str:
        q_params.append(("from", clean_from_str))
    if clean_to_str:
        q_params.append(("to", clean_to_str))
    if clean_level:
        q_params.append(("level", clean_level))

    return {
        "from_date": clean_from_str,
        "to_date": clean_to_str,
        "level": clean_level,
        "report_query": urlencode(q_params),
        "attendance_summary": att_summary,
        "leave_summary": leave_summary,
        "error_message": err_msg,
    }


@router.get("/reports", response_class=HTMLResponse)
def reports_page(
    request: Request,
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    level: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(request, db, {"JUO", "ANO", "CO"})
    if err:
        return err
    return _render_page(
        request,
        "reports/index.html",
        db,
        user,
        extra=_reports_context(db, user, from_date, to_date, level),
    )


@router.get("/fragments/reports/preview", response_class=HTMLResponse)
def fragment_reports_preview(
    request: Request,
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    level: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(request, db, {"JUO", "ANO", "CO"})
    if err:
        return err
    return _render_page(
        request,
        "fragments/reports/preview.html",
        db,
        user,
        extra=_reports_context(db, user, from_date, to_date, level),
    )


def _format_roster_rows(cadets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for c in cadets:
        c["actions"] = f'<span class="badge badge-xs badge-outline">{c["role"]}</span>'
    return cadets


@router.get("/admin/roster", response_class=HTMLResponse)
def admin_roster_page(
    request: Request,
    q: str | None = None,
    rank: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(request, db, {"JUO", "ANO", "CO"})
    if err:
        return err
    clean_q = (q or "").strip() or None
    clean_rank = (rank or "").strip() or None
    if clean_rank and clean_rank not in {r.value for r in Rank}:
        clean_rank = None
    cadets = _format_roster_rows(list_cadets(db, user, rank=clean_rank, q=clean_q))
    ranks = [r.value for r in Rank if r != Rank.OFFICER]
    return _render_page(
        request,
        "admin/roster.html",
        db,
        user,
        extra={
            "cadets": cadets,
            "q": clean_q or "",
            "rank": clean_rank or "",
            "ranks": ranks,
        },
    )


@router.get("/fragments/admin/roster", response_class=HTMLResponse)
def fragment_admin_roster(
    request: Request,
    q: str | None = None,
    rank: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(request, db, {"JUO", "ANO", "CO"})
    if err:
        return err
    clean_q = (q or "").strip() or None
    clean_rank = (rank or "").strip() or None
    if clean_rank and clean_rank not in {r.value for r in Rank}:
        clean_rank = None
    cadets = _format_roster_rows(list_cadets(db, user, rank=clean_rank, q=clean_q))
    return _render_page(
        request,
        "fragments/admin/roster_table.html",
        db,
        user,
        extra={"cadets": cadets},
    )


@router.get("/admin/import", response_class=HTMLResponse)
def admin_import_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"ANO", "CO"})
    if err:
        return err
    return _render_page(request, "admin/csv_upload.html", db, user)


@router.get("/admin/squads", response_class=HTMLResponse)
def admin_squads_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"ANO", "CO"})
    if err:
        return err
    q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
    if _role_str(user) == "ANO" and user.contingent_id:
        q = q.filter(Squad.contingent_id == user.contingent_id)
    squads_data = []
    for sq in q.order_by(Squad.name.asc()).all():
        cps = (
            db.query(CadetProfile)
            .filter(CadetProfile.squad_id == sq.id)
            .order_by(CadetProfile.cadet_no.asc())
            .all()
        )
        squads_data.append(
            {
                "id": sq.id,
                "name": sq.name,
                "cadets": [
                    {
                        "id": cp.id,
                        "full_name": cp.user.full_name if cp.user else "Cadet",
                        "rank": cp.rank.value if hasattr(cp.rank, "value") else str(cp.rank),
                    }
                    for cp in cps
                ],
            }
        )
    return _render_page(request, "admin/squad_board.html", db, user, extra={"squads": squads_data})


@router.get("/admin/audit", response_class=HTMLResponse)
def admin_audit_page(
    request: Request,
    cursor: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(request, db, {"ANO", "CO"})
    if err:
        return err
    res = list_audit_logs(db, user, cursor=cursor)
    return _render_page(
        request,
        "admin/audit_log.html",
        db,
        user,
        extra={"items": res["items"], "next_cursor": res["next_cursor"]},
    )


@router.get("/errors/403", response_class=HTMLResponse)
def err_403_page(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    return _render_page(request, "errors/403.html", db, user, status_code=403)


@router.get("/errors/404", response_class=HTMLResponse)
def err_404_page(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    return _render_page(request, "errors/404.html", db, user, status_code=404)


@router.get("/errors/500", response_class=HTMLResponse)
def err_500_page(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    return _render_page(request, "errors/500.html", db, user, status_code=500)


# ---------------------------------------------------------------------------
# HTMX Fragments (real DB-backed)
# ---------------------------------------------------------------------------


@router.get("/fragments/bell", response_class=HTMLResponse)
def fragment_bell(request: Request, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    return _render_page(request, "components/bell.html", db, user)


@router.get("/fragments/dashboard/cards", response_class=HTMLResponse)
def fragment_dashboard_cards(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db)
    if err:
        return err
    return _render_page(
        request,
        "fragments/dashboard_cards.html",
        db,
        user,
        extra={"stat_cards": _compute_dashboard_cards(db, user)},
    )


@router.get("/fragments/attendance/sheet/{sheet_id}/body", response_class=HTMLResponse)
def fragment_sheet_body(request: Request, sheet_id: str, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    vm = build_sheet_view_model(db, user, sheet_id)
    return _render_page(
        request,
        "fragments/attendance/sheet_body.html",
        db,
        user,
        extra={"entity_id": sheet_id, "records": vm["records"]},
    )


@router.get("/fragments/attendance/sheet/{sheet_id}/timeline", response_class=HTMLResponse)
def fragment_sheet_timeline(request: Request, sheet_id: str, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    sheet = db.query(AttendanceSheet).filter(AttendanceSheet.id == sheet_id).first()
    if not sheet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sheet not found")
    enforce_scope(
        user,
        target_unit_id=sheet.unit_id,
        target_contingent_id=sheet.contingent_id,
        target_company_id=sheet.company_id,
        target_squad_id=sheet.squad_id,
    )
    return _render_page(
        request,
        "components/status_timeline.html",
        db,
        user,
        extra={
            "timeline": _sheet_timeline(sheet),
            "entity_id": sheet_id,
            "refresh_url": f"/fragments/attendance/sheet/{sheet_id}/timeline",
            "title": "Approval Chain",
        },
    )


@router.get("/fragments/leave/queue", response_class=HTMLResponse)
def fragment_leave_queue(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    leaves = list_leave_requests(db, user)
    items = [
        {
            "id": lv.id,
            "cadet_name": lv.cadet_name or "Cadet",
            "status": lv.status,
            "from_date": str(lv.from_date),
            "to_date": str(lv.to_date),
        }
        for lv in leaves
    ]
    return _render_page(request, "fragments/leave/queue.html", db, user, extra={"items": items})


@router.get("/fragments/leave/{leave_id}/timeline", response_class=HTMLResponse)
def fragment_leave_timeline(request: Request, leave_id: str, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    get_leave_request(db, user, leave_id)
    steps = (
        db.query(ApprovalStep)
        .filter(ApprovalStep.leave_request_id == leave_id)
        .order_by(ApprovalStep.created_at.asc())
        .all()
    )
    timeline = [
        {
            "label": st.action.replace("_", " ").title(),
            "actor": st.actor.full_name if st.actor else "System",
            "state": "done",
            "at": st.created_at.isoformat() if st.created_at else "",
        }
        for st in steps
    ]
    return _render_page(
        request,
        "components/status_timeline.html",
        db,
        user,
        extra={
            "timeline": timeline,
            "entity_id": leave_id,
            "refresh_url": f"/fragments/leave/{leave_id}/timeline",
            "title": "Approval Chain",
        },
    )


@router.get("/fragments/notices/list", response_class=HTMLResponse)
def fragment_notices_list(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    notices = list_notices(db, user)
    read_ids = {
        r.notice_id for r in db.query(NoticeReceipt).filter(NoticeReceipt.user_id == user.id).all()
    }
    items = [
        {
            "id": n.id,
            "title": n.title,
            "content": n.body,
            "created_at": n.created_at.isoformat() if n.created_at else "",
            "read": n.id in read_ids,
        }
        for n in notices
    ]
    return _render_page(request, "fragments/notices/list.html", db, user, extra={"items": items})


@router.get("/fragments/presence/{entity}/{entity_id}", response_class=HTMLResponse)
def fragment_presence(request: Request, entity: str, entity_id: str, db: Session = Depends(get_db)):
    user = _get_optional_user(request, db)
    viewers = manager.get_viewers(entity, entity_id)
    return _render_page(
        request,
        "components/presence_badge.html",
        db,
        user,
        extra={"entity": entity, "entity_id": entity_id, "viewers": viewers},
    )
