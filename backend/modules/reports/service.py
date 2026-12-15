"""Reporting and Analytics service providing aggregated metrics and CSV export."""

import csv
import io
from datetime import date

from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    CadetProfile,
    Company,
    LeaveRequest,
    LeaveStatus,
    Parade,
    Squad,
    Task,
    User,
)
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from modules.reports.schemas import (
    AttendanceSummaryResponse,
    CadetParticipationItem,
    LeaveSummaryResponse,
    ParticipationReportResponse,
    SquadAttendanceStat,
)
from policy.permissions import (
    _get_assigned_scope_ids,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
)

VALID_REPORT_LEVELS = {"battalion", "contingent", "company", "squad"}


def _validate_report_filters(
    from_date: date | None, to_date: date | None, level: str | None
) -> str | None:
    if from_date and to_date and from_date > to_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="'from' date cannot be after 'to' date",
        )
    if level is None or not str(level).strip():
        return None
    clean = str(level).strip().lower()
    if clean not in VALID_REPORT_LEVELS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid report level. Must be battalion, contingent, company, or squad",
        )
    return clean


def _get_user_squad_id(user: User) -> str | None:
    _, squad_id = _get_assigned_scope_ids(user)
    return squad_id


def _get_user_company_id(user: User) -> str | None:
    company_id, _ = _get_assigned_scope_ids(user)
    return company_id


def _attendance_record_query(
    db: Session,
    user: User,
    from_date: date | None = None,
    to_date: date | None = None,
    level: str | None = None,
):
    clean_level = _validate_report_filters(from_date, to_date, level)
    query = (
        db.query(AttendanceRecord)
        .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
        .join(Parade, AttendanceSheet.parade_id == Parade.id)
        .filter(Parade.unit_id == user.unit_id)
    )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)
    user_company = _get_user_company_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(AttendanceRecord.cadet_id.in_([user.id, cadet_prof_id]))
    elif user_role_val in ("Leader", "CADET_LEADER"):
        user_squad = require_leader_squad(
            user, "Forbidden: Leader account has no assigned squad."
        )
        query = query.filter(AttendanceSheet.squad_id == user_squad)
    elif user_role_val == "JUO":
        user_company = require_juo_company(
            user, "Forbidden: JUO account has no assigned company."
        )
        query = query.filter(AttendanceSheet.company_id == user_company)
    elif user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        query = query.filter(AttendanceSheet.contingent_id == user.contingent_id)

    if clean_level == "squad" and user_squad:
        query = query.filter(AttendanceSheet.squad_id == user_squad)
    elif clean_level == "company" and user_company:
        query = query.filter(AttendanceSheet.company_id == user_company)
    elif clean_level == "contingent" and user.contingent_id:
        query = query.filter(AttendanceSheet.contingent_id == user.contingent_id)

    if from_date:
        query = query.filter(Parade.parade_date >= from_date)
    if to_date:
        query = query.filter(Parade.parade_date <= to_date)
    return query, clean_level


def _filter_parades_for_company(
    parade_q,
    db: Session,
    company_id: str,
    fallback_contingent_id: str | None = None,
):
    """Restrict parade count to a company and unit/contingent parades within its contingent."""
    comp = db.query(Company).filter(Company.id == str(company_id)).first()
    cont_id = comp.contingent_id if comp else fallback_contingent_id
    if cont_id:
        parade_q = parade_q.filter(Parade.contingent_id == cont_id)
    return parade_q.filter((Parade.company_id == company_id) | (Parade.company_id.is_(None)))


def get_attendance_summary(
    db: Session,
    user: User,
    from_date: date | None = None,
    to_date: date | None = None,
    level: str | None = None,
) -> AttendanceSummaryResponse:
    """Compute aggregated attendance metrics for unit or squad."""
    query, clean_level = _attendance_record_query(
        db, user, from_date=from_date, to_date=to_date, level=level
    )
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)
    user_company = _get_user_company_id(user)

    records = query.all()
    total = len(records)
    present = sum(
        1
        for r in records
        if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE, "PRESENT", "LATE")
    )
    absent = sum(1 for r in records if r.status in (AttendanceStatus.ABSENT, "ABSENT"))
    on_leave = sum(1 for r in records if r.status in (AttendanceStatus.LEAVE, "LEAVE", "ON_LEAVE"))
    rate = round((present / total * 100.0), 2) if total > 0 else 0.0

    parade_q = db.query(func.count(Parade.id)).filter(Parade.unit_id == user.unit_id)
    if user_role_val == "ANO":
        parade_q = parade_q.filter(Parade.contingent_id == user.contingent_id)
    elif user_role_val == "JUO" and user_company:
        parade_q = _filter_parades_for_company(
            parade_q, db, user_company, fallback_contingent_id=user.contingent_id
        )
    elif clean_level == "contingent" and user.contingent_id:
        parade_q = parade_q.filter(Parade.contingent_id == user.contingent_id)
    elif clean_level == "company" and user_company:
        parade_q = _filter_parades_for_company(
            parade_q, db, user_company, fallback_contingent_id=user.contingent_id
        )
    if from_date:
        parade_q = parade_q.filter(Parade.parade_date >= from_date)
    if to_date:
        parade_q = parade_q.filter(Parade.parade_date <= to_date)
    parades_count = parade_q.scalar() or 0

    squad_stats = []
    if user_role_val in ("CO", "ANO", "JUO", "Leader", "CADET_LEADER"):
        squads_q = db.query(Squad).filter(Squad.unit_id == user.unit_id)
        if user_role_val in ("Leader", "CADET_LEADER") and user_squad:
            squads_q = squads_q.filter(Squad.id == user_squad)
        elif user_role_val == "JUO" and user_company:
            squads_q = squads_q.filter(Squad.company_id == user_company)
        elif user_role_val == "ANO":
            squads_q = squads_q.filter(Squad.contingent_id == user.contingent_id)

        if clean_level == "squad" and user_squad:
            squads_q = squads_q.filter(Squad.id == user_squad)
        elif clean_level == "company" and user_company:
            squads_q = squads_q.filter(Squad.company_id == user_company)
        elif clean_level == "contingent" and user.contingent_id:
            squads_q = squads_q.filter(Squad.contingent_id == user.contingent_id)

        for squad in squads_q.order_by(Squad.name.asc()).all():
            sr_q = (
                db.query(AttendanceRecord)
                .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
                .join(Parade, AttendanceSheet.parade_id == Parade.id)
                .filter(AttendanceSheet.squad_id == squad.id, Parade.unit_id == user.unit_id)
            )
            if from_date:
                sr_q = sr_q.filter(Parade.parade_date >= from_date)
            if to_date:
                sr_q = sr_q.filter(Parade.parade_date <= to_date)
            squad_records = sr_q.all()
            s_total = len(squad_records)
            s_present = sum(
                1
                for r in squad_records
                if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE, "PRESENT", "LATE")
            )
            s_absent = sum(
                1 for r in squad_records if r.status in (AttendanceStatus.ABSENT, "ABSENT")
            )
            s_leave = sum(
                1
                for r in squad_records
                if r.status in (AttendanceStatus.LEAVE, "LEAVE", "ON_LEAVE")
            )
            s_rate = round((s_present / s_total * 100.0), 2) if s_total > 0 else 0.0
            squad_stats.append(
                SquadAttendanceStat(
                    squad_id=squad.id,
                    squad_name=squad.name,
                    total_records=s_total,
                    present_count=s_present,
                    absent_count=s_absent,
                    on_leave_count=s_leave,
                    attendance_rate=s_rate,
                )
            )

    return AttendanceSummaryResponse(
        unit_id=user.unit_id,
        total_parades=parades_count,
        total_records=total,
        present_count=present,
        absent_count=absent,
        on_leave_count=on_leave,
        attendance_rate=rate,
        squad_summaries=squad_stats,
    )


def get_leave_summary(
    db: Session,
    user: User,
    from_date: date | None = None,
    to_date: date | None = None,
    level: str | None = None,
) -> LeaveSummaryResponse:
    """Compute leave statistics aggregation."""
    clean_level = _validate_report_filters(from_date, to_date, level)
    query = db.query(LeaveRequest).filter(LeaveRequest.unit_id == user.unit_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)
    user_company = _get_user_company_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(LeaveRequest.cadet_id.in_([user.id, cadet_prof_id]))
    elif user_role_val in ("Leader", "CADET_LEADER"):
        user_squad = require_leader_squad(
            user, "Forbidden: Leader account has no assigned squad."
        )
        query = query.filter(LeaveRequest.squad_id == user_squad)
    elif user_role_val == "JUO":
        user_company = require_juo_company(
            user, "Forbidden: JUO account has no assigned company."
        )
        query = query.filter(LeaveRequest.company_id == user_company)
    elif user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        query = query.filter(LeaveRequest.contingent_id == user.contingent_id)

    if clean_level == "squad" and user_squad:
        query = query.filter(LeaveRequest.squad_id == user_squad)
    elif clean_level == "company" and user_company:
        query = query.filter(LeaveRequest.company_id == user_company)
    elif clean_level == "contingent" and user.contingent_id:
        query = query.filter(LeaveRequest.contingent_id == user.contingent_id)

    if from_date:
        query = query.filter(LeaveRequest.to_date >= from_date)
    if to_date:
        query = query.filter(LeaveRequest.from_date <= to_date)

    leaves = query.all()
    total = len(leaves)

    pending_statuses = (
        LeaveStatus.PENDING_LEADER,
        LeaveStatus.PENDING_JUO,
        LeaveStatus.PENDING_ANO,
        LeaveStatus.PENDING_CO,
        "PENDING_LEADER",
        "PENDING_JUO",
        "PENDING_ANO",
        "PENDING_CO",
        "PENDING",
    )
    reviewed_statuses = (
        LeaveStatus.PENDING_JUO,
        LeaveStatus.PENDING_ANO,
        "PENDING_JUO",
        "PENDING_ANO",
        "REVIEWED",
    )

    pending = sum(1 for req in leaves if req.status in pending_statuses)
    reviewed = sum(1 for req in leaves if req.status in reviewed_statuses)
    approved = sum(1 for req in leaves if req.status in (LeaveStatus.APPROVED, "APPROVED"))
    rejected = sum(1 for req in leaves if req.status in (LeaveStatus.REJECTED, "REJECTED"))

    return LeaveSummaryResponse(
        total_requests=total,
        pending_count=pending,
        reviewed_count=reviewed,
        approved_count=approved,
        rejected_count=rejected,
    )


def get_participation_report(db: Session, user: User) -> ParticipationReportResponse:
    """Generate per-cadet participation report."""
    query = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.unit_id == user.unit_id, User.is_active.is_(True))
    )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(CadetProfile.id == cadet_prof_id)
    elif user_role_val in ("Leader", "CADET_LEADER"):
        user_squad = require_leader_squad(
            user, "Forbidden: Leader account has no assigned squad."
        )
        query = query.filter(CadetProfile.squad_id == user_squad)
    elif user_role_val == "JUO":
        user_company = require_juo_company(
            user, "Forbidden: JUO account has no assigned company."
        )
        query = query.filter(CadetProfile.company_id == user_company)
    elif user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        query = query.filter(CadetProfile.contingent_id == user.contingent_id)

    cadet_profiles = query.all()
    parade_count_q = db.query(func.count(Parade.id)).filter(Parade.unit_id == user.unit_id)
    if user_role_val == "ANO":
        parade_count_q = parade_count_q.filter(Parade.contingent_id == user.contingent_id)
    elif user_role_val == "JUO":
        parade_count_q = _filter_parades_for_company(
            parade_count_q, db, user_company, fallback_contingent_id=user.contingent_id
        )
    total_unit_parades = parade_count_q.scalar() or 0

    items = []
    for cp in cadet_profiles:
        cadet_user = cp.user
        attended = (
            db.query(func.count(AttendanceRecord.id))
            .filter(
                AttendanceRecord.cadet_id.in_([cp.id, cp.user_id]),
                AttendanceRecord.status.in_([AttendanceStatus.PRESENT, "PRESENT"]),
            )
            .scalar()
            or 0
        )
        rate = round((attended / total_unit_parades * 100.0), 2) if total_unit_parades > 0 else 0.0

        tasks_done = (
            db.query(func.count(Task.id))
            .filter(
                Task.assignee_id.in_([cp.id, cp.user_id]),
                Task.status == "DONE",
            )
            .scalar()
            or 0
        )

        rank_val = cp.rank.value if hasattr(cp.rank, "value") else str(cp.rank) if cp.rank else None

        items.append(
            CadetParticipationItem(
                cadet_id=cadet_user.id if cadet_user else cp.id,
                full_name=cadet_user.full_name if cadet_user else "Cadet",
                cadet_number=cp.cadet_no,
                rank=rank_val,
                squad_name=cp.squad.name if cp.squad else None,
                parades_attended=attended,
                total_parades=total_unit_parades,
                attendance_rate=rate,
                tasks_completed=tasks_done,
            )
        )

    return ParticipationReportResponse(
        unit_id=user.unit_id,
        total_cadets=len(cadet_profiles),
        cadets=items,
    )


def export_attendance_csv(
    db: Session,
    user: User,
    from_date: date | None = None,
    to_date: date | None = None,
    level: str | None = None,
) -> str:
    """Export attendance data as a sanitized, structured CSV string."""
    query, _ = _attendance_record_query(
        db, user, from_date=from_date, to_date=to_date, level=level
    )

    records = query.order_by(Parade.parade_date.desc()).all()

    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
    writer.writerow(
        [
            "Parade Title",
            "Date",
            "Cadet Regt Number",
            "Cadet Name",
            "Squad",
            "Attendance Status",
            "Remarks",
        ]
    )

    for r in records:
        sheet = r.sheet
        parade = sheet.parade if sheet else None
        cadet_prof = r.cadet
        cadet_user = cadet_prof.user if (cadet_prof and hasattr(cadet_prof, "user")) else None
        squad = (
            cadet_prof.squad
            if (cadet_prof and hasattr(cadet_prof, "squad"))
            else (sheet.squad if sheet else None)
        )
        status_val = r.status.value if hasattr(r.status, "value") else str(r.status)

        p_title = parade.title if parade else "N/A"
        p_date = (
            parade.parade_date.strftime("%Y-%m-%d") if (parade and parade.parade_date) else "N/A"
        )
        c_num = cadet_prof.cadet_no if cadet_prof else "N/A"
        c_name = cadet_user.full_name if cadet_user else "N/A"
        sq_name = squad.name if squad else "N/A"

        writer.writerow(
            [
                p_title,
                p_date,
                c_num,
                c_name,
                sq_name,
                status_val,
                r.remarks or "",
            ]
        )

    return output.getvalue()
