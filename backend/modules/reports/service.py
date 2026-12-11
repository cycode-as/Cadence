"""Reporting and Analytics service providing aggregated metrics and CSV export."""

import csv
import io

from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    CadetProfile,
    LeaveRequest,
    LeaveStatus,
    Parade,
    Squad,
    Task,
    User,
)
from sqlalchemy import func
from sqlalchemy.orm import Session

from modules.reports.schemas import (
    AttendanceSummaryResponse,
    CadetParticipationItem,
    LeaveSummaryResponse,
    ParticipationReportResponse,
    SquadAttendanceStat,
)


def _get_user_squad_id(user: User) -> str | None:
    if hasattr(user, "cadet_profile") and user.cadet_profile:
        return user.cadet_profile.squad_id
    return getattr(user, "squad_id", None)


def get_attendance_summary(db: Session, user: User) -> AttendanceSummaryResponse:
    """Compute aggregated attendance metrics for unit or squad."""
    query = (
        db.query(AttendanceRecord)
        .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
        .join(Parade, AttendanceSheet.parade_id == Parade.id)
        .filter(Parade.unit_id == user.unit_id)
    )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(AttendanceRecord.cadet_id.in_([user.id, cadet_prof_id]))
    elif user_role_val in ("Leader", "CADET_LEADER") and user_squad:
        query = query.filter(AttendanceSheet.squad_id == user_squad)

    records = query.all()
    total = len(records)
    present = sum(1 for r in records if r.status in (AttendanceStatus.PRESENT, "PRESENT"))
    absent = sum(1 for r in records if r.status in (AttendanceStatus.ABSENT, "ABSENT"))
    on_leave = sum(1 for r in records if r.status in (AttendanceStatus.LEAVE, "LEAVE", "ON_LEAVE"))
    rate = round((present / total * 100.0), 2) if total > 0 else 0.0

    parades_count = (
        db.query(func.count(Parade.id)).filter(Parade.unit_id == user.unit_id).scalar() or 0
    )

    squad_stats = []
    if user_role_val in ("CO", "ANO", "JUO", "Leader", "CADET_LEADER"):
        squads = db.query(Squad).filter(Squad.unit_id == user.unit_id).all()
        for squad in squads:
            if user_role_val in ("Leader", "CADET_LEADER") and squad.id != user_squad:
                continue
            squad_records = (
                db.query(AttendanceRecord)
                .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
                .join(Parade, AttendanceSheet.parade_id == Parade.id)
                .filter(AttendanceSheet.squad_id == squad.id, Parade.unit_id == user.unit_id)
                .all()
            )
            s_total = len(squad_records)
            s_present = sum(
                1 for r in squad_records if r.status in (AttendanceStatus.PRESENT, "PRESENT")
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


def get_leave_summary(db: Session, user: User) -> LeaveSummaryResponse:
    """Compute leave statistics aggregation."""
    query = db.query(LeaveRequest).filter(LeaveRequest.unit_id == user.unit_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(LeaveRequest.cadet_id.in_([user.id, cadet_prof_id]))
    elif user_role_val in ("Leader", "CADET_LEADER") and user_squad:
        query = query.filter(LeaveRequest.squad_id == user_squad)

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
        .filter(CadetProfile.unit_id == user.unit_id)
    )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(CadetProfile.id == cadet_prof_id)
    elif user_role_val in ("Leader", "CADET_LEADER") and user_squad:
        query = query.filter(CadetProfile.squad_id == user_squad)

    cadet_profiles = query.all()
    total_unit_parades = (
        db.query(func.count(Parade.id)).filter(Parade.unit_id == user.unit_id).scalar() or 0
    )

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


def export_attendance_csv(db: Session, user: User) -> str:
    """Export attendance data as a sanitized, structured CSV string."""
    query = (
        db.query(AttendanceRecord)
        .join(AttendanceSheet, AttendanceRecord.sheet_id == AttendanceSheet.id)
        .join(Parade, AttendanceSheet.parade_id == Parade.id)
        .filter(Parade.unit_id == user.unit_id)
    )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        cadet_prof_id = user.cadet_profile.id if getattr(user, "cadet_profile", None) else user.id
        query = query.filter(AttendanceRecord.cadet_id.in_([user.id, cadet_prof_id]))
    elif user_role_val in ("Leader", "CADET_LEADER") and user_squad:
        query = query.filter(AttendanceSheet.squad_id == user_squad)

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
