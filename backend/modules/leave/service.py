"""Leave management service implementing multi-tier approvals and attendance synchronization."""

import uuid
from datetime import date, datetime

from database.base import utc_now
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
    Parade,
    SheetStatus,
    Squad,
    User,
)
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.leave.schemas import (
    LeaveApproveRequest,
    LeaveCreateRequest,
    LeaveRejectRequest,
    LeaveResponse,
    LeaveReviewRequest,
)


def new_uuid() -> str:
    return str(uuid.uuid4())


def _get_cadet_profile_for_user(db: Session, user: User) -> CadetProfile | None:
    if hasattr(user, "cadet_profile") and user.cadet_profile:
        return user.cadet_profile
    return db.query(CadetProfile).filter(CadetProfile.user_id == user.id).first()


def map_leave_response(leave: LeaveRequest, db: Session | None = None) -> LeaveResponse:
    """Format LeaveRequest entity into LeaveResponse schema."""
    cadet_prof = leave.cadet
    cadet_user = getattr(cadet_prof, "user", None) if cadet_prof else None

    cadet_name = cadet_user.full_name if cadet_user else None
    cadet_no = cadet_prof.cadet_no if cadet_prof else None
    user_id = (
        cadet_user.id if cadet_user else (cadet_prof.user_id if cadet_prof else leave.cadet_id)
    )

    start_dt = (
        datetime.combine(leave.from_date, datetime.min.time())
        if isinstance(leave.from_date, date)
        else leave.from_date
    )
    end_dt = (
        datetime.combine(leave.to_date, datetime.min.time())
        if isinstance(leave.to_date, date)
        else leave.to_date
    )

    reviewed_by = None
    if getattr(leave, "approval_steps", None):
        for st in leave.approval_steps:
            if "REVIEW" in st.action or "FORWARD" in st.action:
                reviewed_by = st.actor_id

    status_val = leave.status.value if hasattr(leave.status, "value") else str(leave.status)

    return LeaveResponse(
        id=leave.id,
        cadet_id=user_id,
        cadet_name=cadet_name,
        cadet_number=cadet_no,
        squad_id=leave.squad_id,
        start_date=start_dt,
        end_date=end_dt,
        from_date=leave.from_date,
        to_date=leave.to_date,
        reason=leave.reason,
        status=status_val,
        reviewed_by_id=reviewed_by,
        approved_by_id=leave.decided_by_id if status_val == LeaveStatus.APPROVED.value else None,
        decided_by_id=leave.decided_by_id,
        rejection_reason=leave.decision_remarks
        if status_val == LeaveStatus.REJECTED.value
        else None,
        created_at=leave.created_at,
        updated_at=leave.updated_at,
    )


def create_leave_request(
    db: Session,
    user: User,
    data: LeaveCreateRequest,
) -> LeaveResponse:
    """Submit a new leave request (Cadet or authorized personnel)."""
    cadet_profile = _get_cadet_profile_for_user(db, user)
    if not cadet_profile:
        cadet_profile = db.query(CadetProfile).filter(CadetProfile.id == user.id).first()

    unit_id = user.unit_id
    contingent_id = getattr(cadet_profile, "contingent_id", None)
    if not contingent_id:
        contingent = db.query(Contingent).filter(Contingent.unit_id == unit_id).first()
        contingent_id = contingent.id if contingent else new_uuid()

    squad_id = getattr(cadet_profile, "squad_id", None)
    if not squad_id:
        squad = db.query(Squad).filter(Squad.unit_id == unit_id).first()
        squad_id = squad.id if squad else new_uuid()

    company_id = getattr(cadet_profile, "company_id", None)
    if not company_id:
        squad = db.query(Squad).filter(Squad.id == squad_id).first()
        company_id = squad.company_id if squad else None
    if not company_id:
        company = db.query(Company).filter(Company.unit_id == unit_id).first()
        company_id = company.id if company else new_uuid()

    cadet_profile_id = cadet_profile.id if cadet_profile else user.id

    from_d = data.from_date or data.start_date
    to_d = data.to_date or data.end_date
    if isinstance(from_d, datetime):
        from_d = from_d.date()
    if isinstance(to_d, datetime):
        to_d = to_d.date()

    leave = LeaveRequest(
        id=new_uuid(),
        unit_id=unit_id,
        contingent_id=contingent_id,
        company_id=company_id,
        squad_id=squad_id,
        cadet_id=cadet_profile_id,
        from_date=from_d,
        to_date=to_d,
        reason=data.reason,
        status=LeaveStatus.PENDING_LEADER,
        version=1,
    )
    db.add(leave)
    db.flush()

    step = ApprovalStep(
        id=new_uuid(),
        unit_id=unit_id,
        contingent_id=contingent_id,
        leave_request_id=leave.id,
        actor_id=user.id,
        action="APPLY",
        from_status=None,
        to_status=LeaveStatus.PENDING_LEADER.value,
        remarks=f"Leave requested from {from_d} to {to_d}",
    )
    db.add(step)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=unit_id,
        contingent_id=contingent_id,
        actor_id=user.id,
        action="LEAVE_SUBMITTED",
        entity_type="LeaveRequest",
        entity_id=leave.id,
        before_data=None,
        after_data={"status": LeaveStatus.PENDING_LEADER.value},
        reason=f"Leave requested from {from_d} to {to_d}",
    )
    db.add(audit)
    db.commit()

    return map_leave_response(leave, db)


def list_leave_requests(
    db: Session,
    user: User,
    status_filter: str | None = None,
) -> list[LeaveResponse]:
    """List leave requests based on user scope and permissions."""
    query = db.query(LeaveRequest).filter(LeaveRequest.unit_id == user.unit_id)
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = (
        getattr(user.cadet_profile, "squad_id", None) if hasattr(user, "cadet_profile") else None
    )

    cadet_prof = _get_cadet_profile_for_user(db, user)
    cadet_prof_id = cadet_prof.id if cadet_prof else user.id

    if user_role_val in ("Cadet", "CADET"):
        query = query.filter(LeaveRequest.cadet_id.in_([user.id, cadet_prof_id]))
    elif user_role_val in ("Leader", "CADET_LEADER"):
        if user_squad:
            query = query.filter(LeaveRequest.squad_id == user_squad)
    elif user_role_val == "JUO":
        if user_squad:
            query = query.filter(LeaveRequest.squad_id == user_squad)

    if status_filter:
        query = query.filter(LeaveRequest.status == status_filter)

    leaves = query.order_by(LeaveRequest.created_at.desc()).all()
    return [map_leave_response(item, db) for item in leaves]


def get_leave_request(
    db: Session,
    user: User,
    leave_id: str,
) -> LeaveResponse:
    """Retrieve details of a specific leave request with scope enforcement."""
    leave = db.query(LeaveRequest).filter(LeaveRequest.id == str(leave_id)).first()
    if not leave:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Leave request not found",
        )

    cadet_prof = leave.cadet
    cadet_user_id = (
        cadet_prof.user_id if (cadet_prof and hasattr(cadet_prof, "user_id")) else leave.cadet_id
    )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = (
        getattr(user.cadet_profile, "squad_id", None) if hasattr(user, "cadet_profile") else None
    )

    if user_role_val in ("Cadet", "CADET"):
        if cadet_user_id != user.id and leave.cadet_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Cadets may only view their own leave requests",
            )
    elif user_role_val in ("Leader", "CADET_LEADER"):
        if user_squad and leave.squad_id != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Leaders may only view leave requests for their squad",
            )

    return map_leave_response(leave, db)


def review_leave_request(
    db: Session,
    user: User,
    leave_id: str,
    data: LeaveReviewRequest,
) -> LeaveResponse:
    """Leader or JUO reviews a submitted leave request: forwards through approval chain."""
    leave = db.query(LeaveRequest).filter(LeaveRequest.id == str(leave_id)).first()
    if not leave:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Leave request not found",
        )

    if leave.status not in (LeaveStatus.PENDING_LEADER, LeaveStatus.PENDING_JUO):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot review leave request in status {leave.status.value}",
        )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = (
        getattr(user.cadet_profile, "squad_id", None) if hasattr(user, "cadet_profile") else None
    )

    if user_role_val in ("Leader", "CADET_LEADER") and (
        not user_squad or leave.squad_id != user_squad
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Leaders may only review leave requests for cadets in their squad",
        )

    prev_state = leave.status.value
    new_state = LeaveStatus.PENDING_ANO if user_role_val == "JUO" else LeaveStatus.PENDING_JUO
    leave.status = new_state
    leave.version += 1
    db.add(leave)

    step = ApprovalStep(
        id=new_uuid(),
        unit_id=leave.unit_id,
        contingent_id=leave.contingent_id,
        leave_request_id=leave.id,
        actor_id=user.id,
        action="FORWARD",
        from_status=prev_state,
        to_status=new_state.value,
        remarks=data.notes or "Leave reviewed by squad leadership",
    )
    db.add(step)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=leave.unit_id,
        contingent_id=leave.contingent_id,
        actor_id=user.id,
        action="LEAVE_REVIEWED",
        entity_type="LeaveRequest",
        entity_id=leave.id,
        before_data={"status": prev_state},
        after_data={"status": new_state.value},
        reason=data.notes or "Leave reviewed by squad leadership",
    )
    db.add(audit)
    db.commit()

    return map_leave_response(leave, db)


def approve_leave_request(
    db: Session,
    user: User,
    leave_id: str,
    data: LeaveApproveRequest,
) -> LeaveResponse:
    """Final leave approval by ANO or CO with attendance presence synchronization."""
    leave = db.query(LeaveRequest).filter(LeaveRequest.id == str(leave_id)).first()
    if not leave:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Leave request not found",
        )

    if leave.status in (LeaveStatus.APPROVED, LeaveStatus.REJECTED, LeaveStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve leave request already in status {leave.status.value}",
        )

    prev_state = leave.status.value
    leave.status = LeaveStatus.APPROVED
    leave.decided_by_id = user.id
    leave.decided_at = utc_now()
    leave.decision_remarks = data.notes or "Approved"
    leave.version += 1
    db.add(leave)

    # Attendance synchronization:
    # Synchronize presence records for any parades overlapping the approved leave
    parades = (
        db.query(Parade)
        .filter(
            Parade.unit_id == leave.unit_id,
            Parade.parade_date >= leave.from_date,
            Parade.parade_date <= leave.to_date,
        )
        .all()
    )

    for parade in parades:
        sheet = (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.parade_id == parade.id, AttendanceSheet.squad_id == leave.squad_id
            )
            .first()
        )
        if not sheet:
            sheet = db.query(AttendanceSheet).filter(AttendanceSheet.parade_id == parade.id).first()
        if not sheet:
            sheet = AttendanceSheet(
                id=new_uuid(),
                unit_id=parade.unit_id,
                contingent_id=parade.contingent_id,
                company_id=parade.company_id or leave.company_id,
                parade_id=parade.id,
                squad_id=leave.squad_id,
                status=SheetStatus.DRAFT,
            )
            db.add(sheet)
            db.flush()

        existing_record = (
            db.query(AttendanceRecord)
            .filter(
                AttendanceRecord.sheet_id == sheet.id,
                AttendanceRecord.cadet_id == leave.cadet_id,
            )
            .first()
        )

        if existing_record:
            existing_record.status = AttendanceStatus.LEAVE
            existing_record.remarks = "Approved Leave"
            existing_record.marked_by_id = user.id
            existing_record.marked_at = utc_now()
            db.add(existing_record)
        else:
            new_record = AttendanceRecord(
                id=new_uuid(),
                unit_id=leave.unit_id,
                contingent_id=leave.contingent_id,
                sheet_id=sheet.id,
                cadet_id=leave.cadet_id,
                status=AttendanceStatus.LEAVE,
                remarks="Approved Leave",
                marked_by_id=user.id,
                marked_at=utc_now(),
            )
            db.add(new_record)

    step = ApprovalStep(
        id=new_uuid(),
        unit_id=leave.unit_id,
        contingent_id=leave.contingent_id,
        leave_request_id=leave.id,
        actor_id=user.id,
        action="DECIDE",
        from_status=prev_state,
        to_status=LeaveStatus.APPROVED.value,
        remarks=data.notes or "Leave approved",
    )
    db.add(step)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=leave.unit_id,
        contingent_id=leave.contingent_id,
        actor_id=user.id,
        action="LEAVE_APPROVED",
        entity_type="LeaveRequest",
        entity_id=leave.id,
        before_data={"status": prev_state},
        after_data={"status": LeaveStatus.APPROVED.value},
        reason=data.notes or "Leave approved with attendance presence synchronization",
    )
    db.add(audit)
    db.commit()

    return map_leave_response(leave, db)


def reject_leave_request(
    db: Session,
    user: User,
    leave_id: str,
    data: LeaveRejectRequest,
) -> LeaveResponse:
    """Reject a leave request with mandatory rejection reason."""
    leave = db.query(LeaveRequest).filter(LeaveRequest.id == str(leave_id)).first()
    if not leave:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Leave request not found",
        )

    if leave.status in (LeaveStatus.APPROVED, LeaveStatus.REJECTED, LeaveStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject leave request already in status {leave.status.value}",
        )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = (
        getattr(user.cadet_profile, "squad_id", None) if hasattr(user, "cadet_profile") else None
    )

    if user_role_val in ("Leader", "CADET_LEADER") and (
        not user_squad or leave.squad_id != user_squad
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Leaders may only reject leave requests for cadets in their squad",
        )

    prev_state = leave.status.value
    leave.status = LeaveStatus.REJECTED
    leave.decided_by_id = user.id
    leave.decided_at = utc_now()
    leave.decision_remarks = data.rejection_reason
    leave.version += 1
    db.add(leave)

    step = ApprovalStep(
        id=new_uuid(),
        unit_id=leave.unit_id,
        contingent_id=leave.contingent_id,
        leave_request_id=leave.id,
        actor_id=user.id,
        action="DECIDE",
        from_status=prev_state,
        to_status=LeaveStatus.REJECTED.value,
        remarks=data.rejection_reason,
    )
    db.add(step)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=leave.unit_id,
        contingent_id=leave.contingent_id,
        actor_id=user.id,
        action="LEAVE_REJECTED",
        entity_type="LeaveRequest",
        entity_id=leave.id,
        before_data={"status": prev_state},
        after_data={"status": LeaveStatus.REJECTED.value},
        reason=f"Rejected: {data.rejection_reason}",
    )
    db.add(audit)
    db.commit()

    return map_leave_response(leave, db)
