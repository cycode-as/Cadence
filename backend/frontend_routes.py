"""Integrated database-backed FastAPI page & HTMX fragment router for CADENCE."""

from __future__ import annotations

import html
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import urlencode

from database.models import (
    AcademicRecord,
    Achievement,
    ApprovalStep,
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    CadetProfile,
    CampApplication,
    Certificate,
    Company,
    Contingent,
    DisciplineRecord,
    ExamResult,
    LeaveRequest,
    LeaveStatus,
    Notice,
    NoticeReceipt,
    Parade,
    PromotionProposal,
    Rank,
    Role,
    RoleAssignment,
    ScopeType,
    SheetStatus,
    Squad,
    Task,
    TrainingParticipation,
    Unit,
    User,
    WelfareRequest,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from frontend.pages.common import ROLE_DASHBOARD_MAP, templates
from sqlalchemy.orm import Session

from core.csrf import ensure_csrf_cookie
from core.database import get_db
from core.dependencies import MUST_CHANGE_PASSWORD_ALLOWED_PATHS, get_current_user
from core.security import TOKEN_TYPE_ACCESS, decode_token
from modules.attendance.service import _enforce_sheet_scope
from modules.auth.service import setup_mfa
from modules.contract_api.router import (
    _compute_pct_for_records,
    _sheet_timeline,
    build_sheet_view_model,
)
from modules.leave.service import get_leave_request, list_leave_requests
from modules.notices.service import get_notice, list_notices
from modules.org.service import (
    CADET_RANK_ORDER,
    _cadet_dict,
    _resolve_cadet_profile,
    get_bell_counts,
    get_cadet_rank_history,
    list_audit_logs,
    list_cadets,
    list_exam_resources,
    list_user_accounts,
)
from modules.reports.service import get_attendance_summary, get_leave_summary
from modules.tasks.schemas import TaskPriority, TaskStatus
from modules.tasks.service import get_task, list_tasks
from policy.permissions import (
    AuthorizationError,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_company_scope,
)
from realtime.websocket import authorize_presence_target, manager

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
    token = None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1].strip()
    if not token:
        token = request.cookies.get("access_token")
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
            {"label": "My Profile", "href": "/me", "active_prefix": "/me"},
            {
                "label": "Attendance History",
                "href": "/attendance/history",
                "active_prefix": "/attendance",
            },
            {"label": "Apply Leave", "href": "/leave/apply", "active_prefix": "/leave/apply"},
            {"label": "My Leave Requests", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Camps", "href": "/camps", "active_prefix": "/camps"},
            {"label": "Training", "href": "/training", "active_prefix": "/training"},
            {"label": "Academics", "href": "/academics", "active_prefix": "/academics"},
            {"label": "Exams", "href": "/exams", "active_prefix": "/exams"},
            {"label": "Certificates", "href": "/certificates", "active_prefix": "/certificates"},
            {"label": "Achievements", "href": "/achievements", "active_prefix": "/achievements"},
            {"label": "Events", "href": "/events", "active_prefix": "/events"},
            {"label": "Service", "href": "/service", "active_prefix": "/service"},
            {"label": "Stores", "href": "/stores", "active_prefix": "/stores"},
            {"label": "Welfare", "href": "/welfare", "active_prefix": "/welfare"},
            {"label": "Discipline", "href": "/discipline", "active_prefix": "/discipline"},
            {"label": "Privacy", "href": "/me/privacy", "active_prefix": "/me/privacy"},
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
            {"label": "Cadets", "href": "/cadets", "active_prefix": "/cadets"},
            {
                "label": "Mark Attendance",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
                "badge": pending,
            },
            {"label": "Leave Queue", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Camps", "href": "/camps", "active_prefix": "/camps"},
            {"label": "Training", "href": "/training", "active_prefix": "/training"},
            {"label": "Academics", "href": "/academics", "active_prefix": "/academics"},
            {"label": "Exams", "href": "/exams", "active_prefix": "/exams"},
            {"label": "Achievements", "href": "/achievements", "active_prefix": "/achievements"},
            {"label": "Promotions", "href": "/promotions", "active_prefix": "/promotions"},
            {"label": "Events", "href": "/events", "active_prefix": "/events"},
            {"label": "Service", "href": "/service", "active_prefix": "/service"},
            {"label": "Stores", "href": "/stores", "active_prefix": "/stores"},
            {"label": "Welfare", "href": "/welfare", "active_prefix": "/welfare"},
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
            {"label": "Cadets", "href": "/cadets", "active_prefix": "/cadets"},
            {
                "label": "Attendance Review",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
                "badge": pending,
            },
            {"label": "Leave Queue", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Camps", "href": "/camps", "active_prefix": "/camps"},
            {"label": "Training", "href": "/training", "active_prefix": "/training"},
            {"label": "Academics", "href": "/academics", "active_prefix": "/academics"},
            {"label": "Exams", "href": "/exams", "active_prefix": "/exams"},
            {"label": "Achievements", "href": "/achievements", "active_prefix": "/achievements"},
            {"label": "Promotions", "href": "/promotions", "active_prefix": "/promotions"},
            {"label": "Events", "href": "/events", "active_prefix": "/events"},
            {"label": "Service", "href": "/service", "active_prefix": "/service"},
            {"label": "Stores", "href": "/stores", "active_prefix": "/stores"},
            {"label": "Welfare", "href": "/welfare", "active_prefix": "/welfare"},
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
            {"label": "Cadets", "href": "/cadets", "active_prefix": "/cadets"},
            {
                "label": "Attendance Approvals",
                "href": "/attendance/review",
                "active_prefix": "/attendance",
                "badge": pending,
            },
            {"label": "Leave Approvals", "href": "/leave", "active_prefix": "/leave"},
            {"label": "Tasks", "href": "/tasks", "active_prefix": "/tasks"},
            {"label": "Camps", "href": "/camps", "active_prefix": "/camps"},
            {"label": "Training", "href": "/training", "active_prefix": "/training"},
            {"label": "Academics", "href": "/academics", "active_prefix": "/academics"},
            {"label": "Exams", "href": "/exams", "active_prefix": "/exams"},
            {"label": "Certificates", "href": "/certificates", "active_prefix": "/certificates"},
            {"label": "Achievements", "href": "/achievements", "active_prefix": "/achievements"},
            {"label": "Promotions", "href": "/promotions", "active_prefix": "/promotions"},
            {"label": "Events", "href": "/events", "active_prefix": "/events"},
            {"label": "Service", "href": "/service", "active_prefix": "/service"},
            {"label": "Stores", "href": "/stores", "active_prefix": "/stores"},
            {"label": "Welfare", "href": "/welfare", "active_prefix": "/welfare"},
            {"label": "Discipline", "href": "/discipline", "active_prefix": "/discipline"},
            {"label": "Guardians", "href": "/admin/guardians", "active_prefix": "/admin/guardians"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {"label": "Publish Notice", "href": "/notices/new", "active_prefix": "/notices/new"},
            {"label": "Roster", "href": "/admin/roster", "active_prefix": "/admin/roster"},
            {"label": "Accounts", "href": "/admin/users", "active_prefix": "/admin/users"},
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
            {"label": "Cadets", "href": "/cadets", "active_prefix": "/cadets"},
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
            {"label": "Camps", "href": "/camps", "active_prefix": "/camps"},
            {"label": "Training", "href": "/training", "active_prefix": "/training"},
            {"label": "Academics", "href": "/academics", "active_prefix": "/academics"},
            {"label": "Exams", "href": "/exams", "active_prefix": "/exams"},
            {"label": "Certificates", "href": "/certificates", "active_prefix": "/certificates"},
            {"label": "Achievements", "href": "/achievements", "active_prefix": "/achievements"},
            {"label": "Promotions", "href": "/promotions", "active_prefix": "/promotions"},
            {"label": "Events", "href": "/events", "active_prefix": "/events"},
            {"label": "Service", "href": "/service", "active_prefix": "/service"},
            {"label": "Stores", "href": "/stores", "active_prefix": "/stores"},
            {"label": "Welfare", "href": "/welfare", "active_prefix": "/welfare"},
            {"label": "Discipline", "href": "/discipline", "active_prefix": "/discipline"},
            {"label": "Guardians", "href": "/admin/guardians", "active_prefix": "/admin/guardians"},
            {"label": "Notices", "href": "/notices", "active_prefix": "/notices", "badge": unread},
            {"label": "Publish Notice", "href": "/notices/new", "active_prefix": "/notices/new"},
            {
                "label": "Battalion Roster",
                "href": "/admin/roster",
                "active_prefix": "/admin/roster",
            },
            {"label": "Accounts", "href": "/admin/users", "active_prefix": "/admin/users"},
            {"label": "Squad Board", "href": "/admin/squads", "active_prefix": "/admin/squads"},
            {"label": "Reports", "href": "/reports", "active_prefix": "/reports"},
            {"label": "Audit Log", "href": "/admin/audit", "active_prefix": "/admin/audit"},
            {
                "label": "Exam Resources",
                "href": "/exam-resources",
                "active_prefix": "/exam-resources",
            },
        ]
    if role == "PARENT":
        return [
            {"label": "Parent Dashboard", "href": "/parent", "active_prefix": "/parent"},
            {
                "label": "Consents",
                "href": "/parent/consents",
                "active_prefix": "/parent/consents",
                "badge": pending,
            },
            {
                "label": "Activity Alerts",
                "href": "/parent/notifications",
                "active_prefix": "/parent/notifications",
            },
        ]
    return []


def _resolve_user_org_scope(db: Session, user: User) -> tuple[str | None, str | None]:
    """Return (company_id, squad_id) from CadetProfile or active RoleAssignment."""
    cp = getattr(user, "cadet_profile", None)
    company_id = cp.company_id if cp else None
    squad_id = cp.squad_id if cp else None
    if company_id is None or squad_id is None:
        assignments = (
            db.query(RoleAssignment)
            .filter(RoleAssignment.user_id == user.id, RoleAssignment.is_active.is_(True))
            .all()
        )
        for ra in assignments:
            st = ra.scope_type.value if hasattr(ra.scope_type, "value") else str(ra.scope_type)
            if st == "COMPANY" and company_id is None:
                company_id = ra.scope_id
            elif st == "SQUAD" and squad_id is None:
                squad_id = ra.scope_id
                if company_id is None:
                    sq = db.query(Squad).filter(Squad.id == ra.scope_id).first()
                    if sq:
                        company_id = sq.company_id
    return company_id, squad_id


def _user_scope_summary(db: Session, user: User) -> tuple[str, str, str]:
    role = _role_str(user)
    cp = getattr(user, "cadet_profile", None)
    rank_val = (
        cp.rank.value
        if cp and hasattr(cp.rank, "value")
        else ("OFFICER" if role in {"ANO", "CO"} else ("JUO" if role == "JUO" else "CADET"))
    )
    comp_id, sq_id = _resolve_user_org_scope(db, user)
    if role == "CADET" and sq_id:
        sq = db.query(Squad).filter(Squad.id == sq_id).first()
        comp = sq.company if sq else None
        comp_n = comp.name if comp else "Company"
        sq_n = sq.name if sq else "Squad"
        return rank_val, "SELF", f"{comp_n} / {sq_n}"
    if role == "CADET_LEADER" and sq_id:
        sq = db.query(Squad).filter(Squad.id == sq_id).first()
        comp = sq.company if sq else None
        comp_n = comp.name if comp else "Company"
        sq_n = sq.name if sq else "Squad"
        return rank_val, "SQUAD", f"{comp_n} — {sq_n}"
    if role == "JUO" and comp_id:
        comp = db.query(Company).filter(Company.id == comp_id).first()
        return rank_val, "COMPANY", comp.name if comp else "Company"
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
) -> tuple[User | None, RedirectResponse | HTMLResponse | Response | None]:
    user = _get_optional_user(request, db)
    if user is None:
        if request.headers.get("hx-request", "").lower() == "true":
            return None, Response(
                status_code=status.HTTP_401_UNAUTHORIZED,
                headers={"HX-Redirect": f"/login?next={request.url.path}"},
            )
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
    if (
        getattr(user, "must_change_password", False)
        and request.url.path not in MUST_CHANGE_PASSWORD_ALLOWED_PATHS
    ):
        if _wants_html(request):
            return user, RedirectResponse(url="/change-password", status_code=303)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required before accessing this resource.",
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
        pct = _compute_pct_for_records(recs) if recs else 0.0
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
        _comp_id, sq_id = _resolve_user_org_scope(db, user)
        strength = (
            db.query(CadetProfile)
            .join(User, CadetProfile.user_id == User.id)
            .filter(CadetProfile.squad_id == sq_id, User.is_active.is_(True))
            .count()
            if sq_id
            else 0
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
        comp_id, _sq_id = _resolve_user_org_scope(db, user)
        sheets_rev = (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.company_id == comp_id,
                AttendanceSheet.status == SheetStatus.SUBMITTED,
            )
            .count()
            if comp_id
            else 0
        )
        leave_rev = (
            db.query(LeaveRequest)
            .filter(
                LeaveRequest.company_id == comp_id,
                LeaveRequest.status == LeaveStatus.PENDING_JUO,
            )
            .count()
            if comp_id
            else 0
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
        if not cont_id:
            total_cadets = 0
            sheets_app = 0
            leave_app = 0
        else:
            total_cadets = (
                db.query(CadetProfile)
                .join(User, CadetProfile.user_id == User.id)
                .filter(CadetProfile.contingent_id == cont_id, User.is_active.is_(True))
                .count()
            )
            sheets_app = (
                db.query(AttendanceSheet)
                .filter(
                    AttendanceSheet.contingent_id == cont_id,
                    AttendanceSheet.status == SheetStatus.JUO_REVIEWED,
                )
                .count()
            )
            leave_app = (
                db.query(LeaveRequest)
                .filter(
                    LeaveRequest.contingent_id == cont_id,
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
    total_cadets = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.unit_id == user.unit_id, User.is_active.is_(True))
        .count()
    )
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
def public_home(
    request: Request,
    unit_id: str | None = None,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    user = _get_optional_user(request, db)
    scoped_unit_id = user.unit_id if user and user.unit_id else unit_id
    notice_q = db.query(Notice).filter(
        Notice.is_public.is_(True),
        Notice.target_scope_type == ScopeType.BATTALION,
    )
    if scoped_unit_id:
        notice_q = notice_q.filter(Notice.unit_id == scoped_unit_id)
    public_notices = notice_q.order_by(Notice.created_at.desc()).limit(10).all()
    resources = list_exam_resources(db, unit_id=scoped_unit_id)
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
    active_user = _get_optional_user(request, db)
    if user.mfa_enabled and user.totp_secret:
        if active_user:
            role = _role_str(active_user)
            return RedirectResponse(
                url=ROLE_DASHBOARD_MAP.get(role, "/dashboard"), status_code=303
            )
        return RedirectResponse(url="/mfa/verify", status_code=303)
    mfa_data = setup_mfa(db, user)
    return _render_page(
        request,
        "auth/mfa_setup.html",
        db,
        active_user,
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
    recs = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.cadet_id == cp.id)
        .order_by(AttendanceRecord.created_at.asc())
        .all()
        if cp
        else []
    )
    pct = _compute_pct_for_records(recs) if recs else 0.0
    parade_q = db.query(Parade).filter(
        Parade.unit_id == user.unit_id,
        Parade.parade_date >= date.today(),
    )
    if cp and cp.contingent_id:
        parade_q = parade_q.filter(Parade.contingent_id == cp.contingent_id)
    if cp and cp.company_id:
        parade_q = parade_q.filter(
            (Parade.company_id.is_(None)) | (Parade.company_id == cp.company_id)
        )
    next_p = parade_q.order_by(Parade.parade_date.asc(), Parade.scheduled_at.asc()).first()
    trend_labels: list[str] = []
    trend_data: list[float] = []
    for rec in recs[-6:]:
        parade_title = (
            rec.sheet.parade.title
            if rec.sheet and rec.sheet.parade and rec.sheet.parade.title
            else "Parade"
        )
        trend_labels.append(parade_title[:16])
        trend_data.append(
            100.0
            if rec.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
            else 0.0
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
                    "scheduled_at": next_p.scheduled_at.isoformat()
                    if next_p.scheduled_at
                    else str(next_p.parade_date),
                    "venue": next_p.location or "Parade Ground",
                    "dress_code": next_p.parade_type.value
                    if hasattr(next_p, "parade_type") and next_p.parade_type
                    else "Parade",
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
                    "labels": trend_labels or ["No Parades"],
                    "datasets": [{"label": "Attendance %", "data": trend_data or [0]}],
                }
            },
        },
    )


@router.get("/dashboard/leader", response_class=HTMLResponse)
def leader_dashboard(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    role = _role_str(user)
    comp_id, resolved_sq_id = _resolve_user_org_scope(db, user)
    if role == "CADET_LEADER" and not resolved_sq_id:
        require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")
    if resolved_sq_id:
        squad = db.query(Squad).filter(Squad.id == resolved_sq_id).first()
    else:
        sq_q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
        if role == "JUO":
            juo_comp = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
            sq_q = sq_q.filter(Squad.company_id == juo_comp)
        elif role == "ANO":
            require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
            sq_q = sq_q.filter(Squad.contingent_id == user.contingent_id)
        elif comp_id:
            sq_q = sq_q.filter(Squad.company_id == comp_id)
        squad = sq_q.order_by(Squad.name.asc()).first()
    squad_id = squad.id if squad else None
    strength = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.squad_id == squad_id, User.is_active.is_(True))
        .count()
        if squad_id
        else 0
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

    latest_sheet = sheets[0] if sheets else None
    latest_recs = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.sheet_id == latest_sheet.id)
        .all()
        if latest_sheet
        else []
    )
    present_cnt = sum(
        1 for r in latest_recs if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
    )
    absent_recs = [
        r for r in latest_recs if r.status in (AttendanceStatus.ABSENT, AttendanceStatus.LEAVE)
    ]
    absentees_today = [
        {
            "full_name": r.cadet.user.full_name if r.cadet and r.cadet.user else "Cadet",
            "cadet_no": r.cadet.cadet_no if r.cadet else "",
            "status": r.status.value,
        }
        for r in absent_recs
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
            "has_records": len(latest_recs) > 0,
            "pending_sheets": pending_sheets,
            "pending_leave": pending_leave,
            "charts": {
                "squad_attendance": {
                    "type": "bar",
                    "labels": ["Present", "Absent / Leave"],
                    "datasets": [
                        {
                            "label": "Cadets",
                            "data": [present_cnt, len(absent_recs)],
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
    role = _role_str(user)
    resolved_comp_id, _sq_id = _resolve_user_org_scope(db, user)
    if role == "JUO" and not resolved_comp_id:
        require_juo_company(user, "Forbidden: JUO account has no assigned company.")
    if resolved_comp_id:
        company = db.query(Company).filter(Company.id == resolved_comp_id).first()
    else:
        comp_q = db.query(Company).filter(Company.unit_id == user.unit_id)
        if role == "ANO":
            require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
            comp_q = comp_q.filter(Company.contingent_id == user.contingent_id)
        company = comp_q.order_by(Company.name.asc()).first()
    comp_id = company.id if company else None
    squads = db.query(Squad).filter(Squad.company_id == comp_id).all() if comp_id else []
    strength = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.company_id == comp_id, User.is_active.is_(True))
        .count()
        if comp_id
        else 0
    )

    sheets = (
        db.query(AttendanceSheet)
        .filter(
            AttendanceSheet.company_id == comp_id,
            AttendanceSheet.status == SheetStatus.SUBMITTED,
        )
        .all()
        if comp_id
        else []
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
            LeaveRequest.company_id == comp_id,
            LeaveRequest.status.in_([LeaveStatus.PENDING_LEADER, LeaveStatus.PENDING_JUO]),
        )
        .all()
        if comp_id
        else []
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
    if _role_str(user) == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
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
        .join(User, CadetProfile.user_id == User.id)
        .filter(
            CadetProfile.contingent_id == cont_id
            if cont_id
            else CadetProfile.unit_id == user.unit_id,
            User.is_active.is_(True),
        )
        .all()
    )
    sd_cnt = sum(1 for c in cps if (c.division or "SD").upper() == "SD")
    sw_cnt = sum(1 for c in cps if (c.division or "").upper() == "SW")

    sheets = (
        db.query(AttendanceSheet)
        .filter(
            AttendanceSheet.contingent_id == cont_id
            if cont_id
            else AttendanceSheet.unit_id == user.unit_id,
            AttendanceSheet.status.in_([SheetStatus.SUBMITTED, SheetStatus.JUO_REVIEWED]),
        )
        .all()
    )
    leaves = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.contingent_id == cont_id
            if cont_id
            else LeaveRequest.unit_id == user.unit_id,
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

    lv_all = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.contingent_id == cont_id
            if cont_id
            else LeaveRequest.unit_id == user.unit_id
        )
        .all()
    )
    today = date.today()
    lv_on_leave_today = sum(
        1
        for x in lv_all
        if x.status == LeaveStatus.APPROVED and x.from_date <= today <= x.to_date
    )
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

    comp_att_data = [
        _compute_pct_for_records(
            db.query(AttendanceRecord)
            .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
            .filter(AttendanceSheet.company_id == c.id)
            .all()
        )
        for c in comps
    ]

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
                "on_leave": lv_on_leave_today,
            },
            "approvals_pending": approvals_pending,
            "charts": {
                "contingent_trend": {
                    "type": "bar",
                    "labels": [c.name for c in comps] or ["Contingent"],
                    "datasets": [
                        {
                            "label": "Attendance %",
                            "data": comp_att_data or [0],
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
    total_strength = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.unit_id == user.unit_id, User.is_active.is_(True))
        .count()
    )
    all_recs = db.query(AttendanceRecord).filter(AttendanceRecord.unit_id == user.unit_id).all()
    avg_pct = _compute_pct_for_records(all_recs)

    comp_rows = []
    for c in conts:
        ano_u = (
            db.query(User)
            .filter(User.contingent_id == c.id, User.role == Role.ANO, User.is_active.is_(True))
            .first()
        )
        c_strength = (
            db.query(CadetProfile)
            .join(User, CadetProfile.user_id == User.id)
            .filter(CadetProfile.contingent_id == c.id, User.is_active.is_(True))
            .count()
        )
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
        or vm["status"] != "DRAFT"
        or (view is None and role == "JUO")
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
    comp_id, sq_id = _resolve_user_org_scope(db, user)
    q = db.query(AttendanceSheet).filter(AttendanceSheet.unit_id == user.unit_id)
    if role == "CADET_LEADER":
        sq_id = require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")
        q = q.filter(AttendanceSheet.squad_id == sq_id)
    elif role == "JUO":
        comp_id = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        q = q.filter(AttendanceSheet.company_id == comp_id)
    elif role == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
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
        view_mode = (
            "marking" if st == "DRAFT" and role in {"CADET_LEADER", "ANO", "CO"} else "approval"
        )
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
    if role == "CADET_LEADER":
        squads_q = squads_q.filter(Squad.id == sq_id)
    elif role == "JUO":
        squads_q = squads_q.filter(Squad.company_id == comp_id)
    elif role == "ANO":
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
            request=request,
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
            request=request,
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
    if st_val == "PENDING_LEADER" and role == "CADET_LEADER":
        allowed_actions.extend(["FORWARD", "REJECT"])
    if st_val in {"PENDING_LEADER", "PENDING_JUO"} and role == "JUO":
        allowed_actions.extend(["FORWARD", "REJECT"])
    if st_val in {"PENDING_LEADER", "PENDING_JUO", "PENDING_ANO"} and role == "ANO":
        allowed_actions.extend(["APPROVE", "ESCALATE", "REJECT"])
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
    comp_id, sq_id = _resolve_user_org_scope(db, user)
    if comp_id:
        scope_options.append({"value": f"COMPANY:{comp_id}", "label": "My Company"})
    if sq_id:
        scope_options.append({"value": f"SQUAD:{sq_id}", "label": "My Squad"})
    if not scope_options:
        scope_options.append({"value": "BATTALION", "label": "Unit"})

    return _render_page(
        request, "notices/create.html", db, user, extra={"scope_options": scope_options}
    )


@router.get("/notices")
def notices_page_or_api(request: Request, db: Session = Depends(get_db)):
    if not _wants_html(request):
        user = get_current_user(
            request=request,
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
        request=request,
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
            request=request,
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
    comp_id, sq_id = _resolve_user_org_scope(db, user)
    can_create_task = role in {"CADET_LEADER", "JUO", "ANO", "CO"}

    squads = []
    assignees = []
    if can_create_task:
        sq_q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
        if role == "CADET_LEADER":
            sq_id = require_leader_squad(user, "Forbidden: Leader account has no assigned squad.")
            sq_q = sq_q.filter(Squad.id == sq_id)
        elif role == "JUO":
            comp_id = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
            sq_q = sq_q.filter(Squad.company_id == comp_id)
        elif role == "ANO":
            require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
            sq_q = sq_q.filter(Squad.contingent_id == user.contingent_id)
        squads = [{"id": s.id, "name": s.name} for s in sq_q.order_by(Squad.name.asc()).all()]

        cp_q = db.query(CadetProfile).filter(CadetProfile.unit_id == user.unit_id)
        if role == "CADET_LEADER":
            cp_q = cp_q.filter(CadetProfile.squad_id == sq_id)
        elif role == "JUO":
            cp_q = cp_q.filter(CadetProfile.company_id == comp_id)
        elif role == "ANO":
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
            request=request,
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
    has_submission = bool(task.submitted_at or task.submission_text)
    can_review = (
        role in {"CADET_LEADER", "JUO", "ANO", "CO"}
        and is_open
        and has_submission
        and str(task.assignee_id or "") != str(user.id)
    )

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
def exam_resources_page(
    request: Request,
    unit_id: str | None = None,
    db: Session = Depends(get_db),
):
    user = _get_optional_user(request, db)
    role = _role_str(user) if user else "GUEST"
    scoped_unit_id = user.unit_id if user and user.unit_id else unit_id
    items = list_exam_resources(db, unit_id=scoped_unit_id)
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
        cid = html.escape(str(c["id"]))
        role_label = html.escape(str(c["role"]))
        c["actions"] = (
            f'<div class="inline-flex items-center gap-1.5">'
            f'<span class="badge badge-xs badge-outline">{role_label}</span>'
            f'<a href="/cadets/{cid}" class="btn btn-xs btn-outline">Profile</a>'
            f'<a href="/cadets/{cid}/rank" class="btn btn-xs btn-ghost">Rank</a>'
            f"</div>"
        )
    return cadets


def _format_rank_tenure_label(since_dt: datetime | date | None) -> str:
    if not since_dt:
        return "Current tenure"
    if isinstance(since_dt, datetime):
        base_date = since_dt.date()
    else:
        base_date = since_dt
    days = max(0, (datetime.now(timezone.utc).date() - base_date).days)
    if days >= 30:
        months = days // 30
        return f"{months} month(s)"
    return f"{days} day(s)"


def _build_cadet_profile_context(
    db: Session, actor: User, cp: CadetProfile
) -> dict[str, Any]:
    """Assemble strictly database-backed unified cadet profile & rank context."""
    cadet = _cadet_dict(cp)
    unit_obj = db.query(Unit).filter(Unit.id == cp.unit_id).first() if cp.unit_id else None
    cont_obj = (
        db.query(Contingent).filter(Contingent.id == cp.contingent_id).first()
        if cp.contingent_id
        else None
    )
    cadet["unit_name"] = unit_obj.name if unit_obj else "Battalion"
    cadet["contingent_name"] = cont_obj.name if cont_obj else "—"
    cadet["guardian_name"] = cp.guardian_name
    cadet["guardian_phone"] = cp.guardian_phone

    att_recs = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.cadet_id.in_([cp.id, cp.user_id]))
        .order_by(AttendanceRecord.created_at.desc())
        .all()
    )
    attended_cnt = sum(
        1 for r in att_recs if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE)
    )
    absent_cnt = sum(1 for r in att_recs if r.status == AttendanceStatus.ABSENT)
    leave_cnt = sum(1 for r in att_recs if r.status == AttendanceStatus.LEAVE)
    att_pct = _compute_pct_for_records(att_recs) if att_recs else 0.0
    recent_attendance = [
        {
            "parade_title": (
                r.sheet.parade.title if (r.sheet and r.sheet.parade) else "Parade Session"
            ),
            "parade_date": (
                r.sheet.parade.parade_date.isoformat()
                if (r.sheet and r.sheet.parade and r.sheet.parade.parade_date)
                else "—"
            ),
            "status": r.status.value if hasattr(r.status, "value") else str(r.status),
        }
        for r in att_recs[:5]
    ]

    task_q = db.query(Task).filter(Task.unit_id == cp.unit_id)
    if cp.squad_id:
        task_q = task_q.filter(
            (Task.assignee_id == cp.user_id)
            | ((Task.squad_id == cp.squad_id) & (Task.assignee_id.is_(None)))
        )
    else:
        task_q = task_q.filter(Task.assignee_id == cp.user_id)
    tasks_all = task_q.order_by(Task.created_at.desc()).all()
    tasks_done = sum(1 for t in tasks_all if t.status == TaskStatus.DONE.value)
    tasks_open = sum(
        1
        for t in tasks_all
        if t.status in (TaskStatus.TODO.value, TaskStatus.IN_PROGRESS.value)
    )
    recent_tasks = [
        {
            "id": t.id,
            "title": t.title,
            "status": t.status,
            "due_date": t.due_date.isoformat() if t.due_date else None,
        }
        for t in tasks_all[:5]
    ]

    leaves_all = (
        db.query(LeaveRequest)
        .filter(LeaveRequest.cadet_id.in_([cp.id, cp.user_id]))
        .order_by(LeaveRequest.created_at.desc())
        .all()
    )
    leaves_approved = sum(1 for lv in leaves_all if lv.status == LeaveStatus.APPROVED)
    leaves_pending = sum(
        1
        for lv in leaves_all
        if lv.status
        in (
            LeaveStatus.PENDING_LEADER,
            LeaveStatus.PENDING_JUO,
            LeaveStatus.PENDING_ANO,
            LeaveStatus.PENDING_CO,
        )
    )
    recent_leaves = [
        {
            "id": lv.id,
            "from_date": lv.from_date.isoformat(),
            "to_date": lv.to_date.isoformat(),
            "reason": lv.reason,
            "status": lv.status.value if hasattr(lv.status, "value") else str(lv.status),
        }
        for lv in leaves_all[:5]
    ]

    rank_history = get_cadet_rank_history(db, actor, cp.id)
    latest_rh_dt = None
    if rank_history and rank_history[0].get("date"):
        try:
            latest_rh_dt = datetime.fromisoformat(rank_history[0]["date"].replace("Z", "+00:00"))
        except ValueError:
            latest_rh_dt = None
    rank_tenure_label = _format_rank_tenure_label(
        latest_rh_dt or cp.enrollment_date or cp.created_at
    )

    cur_rank = cadet["rank"]
    if cur_rank in CADET_RANK_ORDER:
        idx = CADET_RANK_ORDER.index(cur_rank)
        allowed_promotions = CADET_RANK_ORDER[idx + 1 :]
        allowed_demotions = list(reversed(CADET_RANK_ORDER[:idx]))
    else:
        allowed_promotions = []
        allowed_demotions = []

    actor_role = _role_str(actor)
    allowed_actions: list[str] = []
    if actor_role in {"ANO", "CO"}:
        allowed_actions.extend(["PROMOTE", "DEMOTE"])

    rules = [
        {
            "description": "Active cadet account & squad placement",
            "met": bool(cadet["is_active"] and cp.squad_id),
            "current_value": "Active" if cadet["is_active"] else "Inactive",
        },
        {
            "description": "Attendance >= 75% across marked parades",
            "met": len(att_recs) > 0 and att_pct >= 75.0,
            "current_value": (
                f"{att_pct}% ({attended_cnt}/{len(att_recs)})"
                if att_recs
                else "No marked records"
            ),
        },
        {
            "description": "Completed at least 1 assigned task",
            "met": tasks_done >= 1,
            "current_value": f"{tasks_done} completed",
        },
        {
            "description": "Eligible for next cadet rank tier",
            "met": len(allowed_promotions) > 0,
            "current_value": (
                f"Next: {allowed_promotions[0]}" if allowed_promotions else "Highest tier (SUO)"
            ),
        },
    ]
    readiness = {
        "met_count": sum(1 for r in rules if r["met"]),
        "total_count": len(rules),
        "rules": rules,
    }

    academics = (
        db.query(AcademicRecord)
        .filter(AcademicRecord.cadet_id == cp.id)
        .order_by(AcademicRecord.academic_year.desc(), AcademicRecord.semester.desc())
        .all()
    )
    training_rows = (
        db.query(TrainingParticipation)
        .filter(TrainingParticipation.cadet_id == cp.id)
        .order_by(TrainingParticipation.created_at.desc())
        .all()
    )
    camp_rows = (
        db.query(CampApplication)
        .filter(CampApplication.cadet_id == cp.id)
        .order_by(CampApplication.created_at.desc())
        .all()
    )
    achievement_rows = (
        db.query(Achievement)
        .filter(Achievement.cadet_id == cp.id)
        .order_by(Achievement.awarded_date.desc())
        .all()
    )
    cert_rows = (
        db.query(Certificate)
        .filter(Certificate.cadet_id == cp.id)
        .order_by(Certificate.issued_date.desc())
        .all()
    )
    exam_rows = (
        db.query(ExamResult)
        .filter(ExamResult.cadet_id == cp.id)
        .order_by(ExamResult.exam_year.desc())
        .all()
    )
    proposal_rows = (
        db.query(PromotionProposal)
        .filter(PromotionProposal.cadet_id == cp.id)
        .order_by(PromotionProposal.created_at.desc())
        .all()
    )

    is_self = str(cp.user_id) == str(actor.id)
    is_authorized_confidential = (
        is_self
        or actor_role == "CO"
        or (
            actor_role == "ANO"
            and actor.contingent_id
            and str(actor.contingent_id) == str(cp.contingent_id)
        )
    )
    discipline_rows: list[DisciplineRecord] = []
    if is_authorized_confidential:
        discipline_rows = (
            db.query(DisciplineRecord)
            .filter(DisciplineRecord.cadet_id == cp.id)
            .order_by(DisciplineRecord.incident_date.desc())
            .all()
        )
    welfare_rows: list[WelfareRequest] = []
    if is_authorized_confidential:
        welfare_rows = (
            db.query(WelfareRequest)
            .filter(WelfareRequest.cadet_id == cp.id)
            .order_by(WelfareRequest.created_at.desc())
            .all()
        )
    else:
        welfare_rows = (
            db.query(WelfareRequest)
            .filter(
                WelfareRequest.cadet_id == cp.id,
                WelfareRequest.assigned_to_id == actor.id,
            )
            .order_by(WelfareRequest.created_at.desc())
            .all()
        )

    return {
        "cadet": cadet,
        "attendance_summary": {
            "total": len(att_recs),
            "attended": attended_cnt,
            "absent": absent_cnt,
            "leave": leave_cnt,
            "attendance_pct": att_pct,
        },
        "recent_attendance": recent_attendance,
        "task_summary": {
            "total": len(tasks_all),
            "completed": tasks_done,
            "open_count": tasks_open,
        },
        "recent_tasks": recent_tasks,
        "leave_summary": {
            "total": len(leaves_all),
            "approved": leaves_approved,
            "pending": leaves_pending,
        },
        "recent_leaves": recent_leaves,
        "rank_history": rank_history,
        "rank_tenure_label": rank_tenure_label,
        "readiness": readiness,
        "allowed_actions": allowed_actions,
        "allowed_promotions": allowed_promotions,
        "allowed_demotions": allowed_demotions,
        "academic_records": [
            {
                "semester": a.semester,
                "academic_year": a.academic_year,
                "standing": a.standing,
                "cgpa": a.cgpa,
            }
            for a in academics[:4]
        ],
        "latest_cgpa": round(float(academics[0].cgpa), 2) if academics else None,
        "training_participations": [
            {
                "title": tp.session.title if tp.session else "Training",
                "date": tp.session.session_date.isoformat() if tp.session else "",
                "attended": tp.attended,
                "score": tp.assessment_score,
            }
            for tp in training_rows[:5]
        ],
        "camp_participations": [
            {
                "title": ca.camp.title if ca.camp else "Camp",
                "type": ca.camp.camp_type if ca.camp else "",
                "status": ca.status,
            }
            for ca in camp_rows[:5]
        ],
        "achievements": [
            {
                "title": ac.title,
                "level": ac.level,
                "awarded_date": ac.awarded_date.isoformat(),
            }
            for ac in achievement_rows[:5]
        ],
        "certificates": [
            {
                "id": c.id,
                "title": c.title,
                "certificate_no": c.certificate_no,
                "issued_date": c.issued_date.isoformat(),
            }
            for c in cert_rows[:5]
        ],
        "exam_results": [
            {
                "exam_level": (
                    er.exam_level.value
                    if hasattr(er.exam_level, "value")
                    else str(er.exam_level)
                ),
                "exam_year": er.exam_year,
                "marks": er.marks,
                "grade": er.grade,
                "passed": er.passed,
            }
            for er in exam_rows[:5]
        ],
        "promotion_proposals": [
            {
                "from_rank": (
                    pr.from_rank.value if hasattr(pr.from_rank, "value") else str(pr.from_rank)
                ),
                "to_rank": pr.to_rank.value if hasattr(pr.to_rank, "value") else str(pr.to_rank),
                "status": pr.status,
            }
            for pr in proposal_rows[:5]
        ],
        "can_view_confidential": bool(is_authorized_confidential),
        "discipline_records": [
            {
                "record_type": dr.record_type,
                "incident_date": dr.incident_date.isoformat(),
                "description": dr.description,
                "resolved": dr.resolved,
            }
            for dr in discipline_rows[:5]
        ],
        "welfare_requests": [
            {
                "kind": wr.kind,
                "subject": wr.subject,
                "status": wr.status,
            }
            for wr in welfare_rows[:5]
        ],
    }


@router.get("/cadets", response_class=HTMLResponse)
def cadets_directory_page(
    request: Request,
    q: str | None = None,
    company_id: str | None = None,
    rank: str | None = None,
    db: Session = Depends(get_db),
):
    user, err = _require_auth_or_redirect(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    role = _role_str(user)
    clean_q = (q or "").strip() or None
    clean_rank = (rank or "").strip().upper() or None
    if clean_rank and clean_rank not in {r.value for r in Rank}:
        clean_rank = None

    clean_company_id = (company_id or "").strip() or None
    if clean_company_id:
        comp = resolve_company_scope(db, clean_company_id)
        if role in {"CADET", "CADET_LEADER"}:
            u_comp, _ = _resolve_user_org_scope(db, user)
            if not u_comp or str(comp.id) != str(u_comp):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Company is outside your assigned scope",
                )
        else:
            enforce_scope(
                user,
                target_unit_id=comp.unit_id,
                target_contingent_id=comp.contingent_id,
                target_company_id=comp.id,
            )

    cadets = list_cadets(
        db, user, company_id=clean_company_id, rank=clean_rank, q=clean_q
    )
    for c in cadets:
        recs = (
            db.query(AttendanceRecord)
            .filter(AttendanceRecord.cadet_id.in_([c["id"], c["user_id"]]))
            .all()
        )
        c["total_attendance_records"] = len(recs)
        c["attendance_pct"] = _compute_pct_for_records(recs) if recs else 0.0

    companies: list[dict[str, str]] = []
    if role == "CO" and user.unit_id:
        companies = [
            {"id": comp.id, "name": comp.name}
            for comp in db.query(Company)
            .filter(Company.unit_id == user.unit_id)
            .order_by(Company.name.asc())
            .all()
        ]
    elif role == "ANO":
        ano_cont = require_ano_contingent(
            user, "Forbidden: ANO account has no assigned contingent."
        )
        companies = [
            {"id": comp.id, "name": comp.name}
            for comp in db.query(Company)
            .filter(Company.contingent_id == ano_cont)
            .order_by(Company.name.asc())
            .all()
        ]
    elif role == "JUO":
        juo_comp = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        comp_obj = db.query(Company).filter(Company.id == juo_comp).first()
        if comp_obj:
            companies = [{"id": comp_obj.id, "name": comp_obj.name}]

    allowed_actions: list[str] = []
    if role in {"JUO", "ANO", "CO"}:
        allowed_actions.append("EXPORT")
    if role in {"ANO", "CO"}:
        allowed_actions.append("IMPORT")

    ranks = [r.value for r in Rank if r != Rank.OFFICER]
    return _render_page(
        request,
        "cadets/roster.html",
        db,
        user,
        extra={
            "cadets": cadets,
            "companies": companies,
            "selected_company_id": clean_company_id or "",
            "selected_rank": clean_rank or "",
            "q": clean_q or "",
            "ranks": ranks,
            "allowed_actions": allowed_actions,
        },
    )


@router.get("/me", response_class=HTMLResponse)
def my_cadet_twin_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db)
    if err:
        return err
    cp = db.query(CadetProfile).filter(CadetProfile.user_id == user.id).first()
    if not cp:
        return _render_page(
            request,
            "errors/404.html",
            db,
            user,
            extra={"message": "No cadet profile is linked to this account."},
            status_code=404,
        )
    return _render_page(
        request,
        "cadets/twin.html",
        db,
        user,
        extra=_build_cadet_profile_context(db, user, cp),
    )


@router.get("/cadets/{cadet_id}", response_class=HTMLResponse)
def cadet_twin_page(request: Request, cadet_id: str, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db)
    if err:
        return err
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        user,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
        target_cadet_id=cp.user_id,
    )
    return _render_page(
        request,
        "cadets/twin.html",
        db,
        user,
        extra=_build_cadet_profile_context(db, user, cp),
    )


@router.get("/cadets/{cadet_id}/rank", response_class=HTMLResponse)
def cadet_rank_page(request: Request, cadet_id: str, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db)
    if err:
        return err
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        user,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
        target_cadet_id=cp.user_id,
    )
    return _render_page(
        request,
        "cadets/rank.html",
        db,
        user,
        extra=_build_cadet_profile_context(db, user, cp),
    )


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


def _admin_users_context(db: Session, user: User) -> dict[str, Any]:
    role_val = _role_str(user)
    is_co = role_val == "CO"
    if not user.unit_id:
        raise AuthorizationError("Forbidden: Account has no assigned unit.")
    if not is_co:
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
    cont_q = db.query(Contingent).filter(Contingent.unit_id == user.unit_id)
    comp_q = db.query(Company).filter(Company.unit_id == user.unit_id)
    sq_q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
    if not is_co:
        cont_q = cont_q.filter(Contingent.id == user.contingent_id)
        comp_q = comp_q.filter(Company.contingent_id == user.contingent_id)
        sq_q = sq_q.filter(Squad.contingent_id == user.contingent_id)

    contingents = [
        {"id": c.id, "name": c.name} for c in cont_q.order_by(Contingent.name.asc()).all()
    ]
    companies = [
        {
            "id": cp.id,
            "name": cp.name,
            "contingent_id": cp.contingent_id,
            "contingent_name": cp.contingent.name if cp.contingent else "",
        }
        for cp in comp_q.order_by(Company.name.asc()).all()
    ]
    squads = [
        {
            "id": sq.id,
            "name": sq.name,
            "company_id": sq.company_id,
            "company_name": sq.company.name if sq.company else "",
        }
        for sq in sq_q.order_by(Squad.name.asc()).all()
    ]
    allowed_roles = (
        ["ANO", "JUO", "CADET_LEADER", "CADET"]
        if is_co
        else ["JUO", "CADET_LEADER", "CADET"]
    )
    return {
        "accounts": list_user_accounts(db, user),
        "allowed_roles": allowed_roles,
        "contingents": contingents,
        "companies": companies,
        "squads": squads,
        "is_co": is_co,
    }


@router.get("/admin/users", response_class=HTMLResponse)
def admin_users_page(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"ANO", "CO"})
    if err:
        return err
    return _render_page(
        request,
        "admin/users.html",
        db,
        user,
        extra=_admin_users_context(db, user),
    )


@router.get("/fragments/admin/users", response_class=HTMLResponse)
def fragment_admin_users(request: Request, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"ANO", "CO"})
    if err:
        return err
    return _render_page(
        request,
        "fragments/admin/users_table.html",
        db,
        user,
        extra={"accounts": list_user_accounts(db, user)},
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
    if _role_str(user) == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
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
    if request.headers.get("hx-request", "").lower() == "true":
        return templates.TemplateResponse(
            request=request,
            name="fragments/admin/audit_rows.html",
            context={
                "request": request,
                "items": res["items"],
                "next_cursor": res["next_cursor"],
                "table_id": "audit-table",
            },
        )
    fmt_ist = templates.env.filters.get("format_ist")
    formatted_items = [
        {
            **item,
            "timestamp": (
                fmt_ist(item["timestamp"])
                if fmt_ist and item.get("timestamp")
                else item.get("timestamp")
            ),
        }
        for item in res["items"]
    ]
    return _render_page(
        request,
        "admin/audit_log.html",
        db,
        user,
        extra={"items": formatted_items, "next_cursor": res["next_cursor"]},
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
    if user and getattr(user, "must_change_password", False):
        user = None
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
        extra={
            "entity_id": sheet_id,
            "records": vm["records"],
            "allowed_actions": vm["allowed_actions"],
        },
    )


@router.get("/fragments/attendance/sheet/{sheet_id}/timeline", response_class=HTMLResponse)
def fragment_sheet_timeline(request: Request, sheet_id: str, db: Session = Depends(get_db)):
    user, err = _require_auth_or_redirect(request, db, {"CADET_LEADER", "JUO", "ANO", "CO"})
    if err:
        return err
    sheet = db.query(AttendanceSheet).filter(AttendanceSheet.id == sheet_id).first()
    if not sheet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sheet not found")
    parade = db.query(Parade).filter(Parade.id == sheet.parade_id).first()
    _enforce_sheet_scope(db, user, parade, sheet)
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
    user, err = _require_auth_or_redirect(request, db)
    if err:
        return err
    if not authorize_presence_target(db, user, entity, entity_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Unauthorized presence target",
        )
    viewers = manager.get_viewers(entity, entity_id)
    return _render_page(
        request,
        "components/presence_badge.html",
        db,
        user,
        extra={"entity": entity, "entity_id": entity_id, "viewers": viewers},
    )
