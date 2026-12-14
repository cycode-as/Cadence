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
    LeaveRequest,
    LeaveStatus,
    Parade,
    SheetStatus,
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
from policy.permissions import (
    AuthorizationError,
    _get_assigned_scope_ids,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_squad_scope,
)


def new_uuid() -> str:
    return str(uuid.uuid4())


def _get_cadet_profile_for_user(db: Session, user: User) -> CadetProfile | None:
    if hasattr(user, "cadet_profile") and user.cadet_profile:
        return user.cadet_profile
    return db.query(CadetProfile).filter(CadetProfile.user_id == user.id).first()


def _enforce_leave_scope(db: Session, user: User, leave: LeaveRequest) -> None:
    """Resolve leave hierarchy from DB and enforce caller scope."""
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")

    cadet_prof = leave.cadet
    cadet_user_id = (
        cadet_prof.user_id if (cadet_prof and hasattr(cadet_prof, "user_id")) else leave.cadet_id
    )
    target_unit_id = leave.unit_id
    target_contingent_id = leave.contingent_id
    target_company_id = leave.company_id
    target_squad_id = leave.squad_id

    if leave.squad_id:
        sq = resolve_squad_scope(db, str(leave.squad_id))
        if (
            (leave.unit_id and str(leave.unit_id) != str(sq.unit_id))
            or (leave.contingent_id and str(leave.contingent_id) != str(sq.contingent_id))
            or (leave.company_id and str(leave.company_id) != str(sq.company_id))
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Inconsistent leave request hierarchy",
            )
        target_unit_id = sq.unit_id
        target_contingent_id = sq.contingent_id
        target_company_id = sq.company_id

    enforce_scope(
        user,
        target_unit_id=target_unit_id,
        target_contingent_id=target_contingent_id,
        target_company_id=target_company_id,
        target_squad_id=target_squad_id,
        target_cadet_id=cadet_user_id,
    )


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
    """Submit a new leave request (Cadet or authorized senior cadet with CadetProfile)."""
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if role_val in {"CO", "ANO", "PARENT"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Commanding Officers, ANOs, and Parents cannot submit cadet leave applications",
        )

    from_d = data.from_date or data.start_date
    to_d = data.to_date or data.end_date
    if isinstance(from_d, datetime):
        from_d = from_d.date()
    if isinstance(to_d, datetime):
        to_d = to_d.date()
    if not from_d or not to_d:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Both start date and end date are required",
        )
    if to_d < from_d:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be greater than or equal to start_date",
        )

    cadet_profile = _get_cadet_profile_for_user(db, user)
    if not cadet_profile:
        cadet_profile = db.query(CadetProfile).filter(CadetProfile.id == user.id).first()
    if not cadet_profile or not cadet_profile.squad_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid cadet profile with an assigned squad is required to apply for leave",
        )

    squad = resolve_squad_scope(db, str(cadet_profile.squad_id))
    if (
        str(cadet_profile.unit_id) != str(squad.unit_id)
        or str(cadet_profile.contingent_id) != str(squad.contingent_id)
        or str(cadet_profile.company_id) != str(squad.company_id)
        or (user.unit_id and str(user.unit_id) != str(squad.unit_id))
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inconsistent cadet hierarchy for leave application",
        )

    unit_id = squad.unit_id
    contingent_id = squad.contingent_id
    company_id = squad.company_id
    squad_id = squad.id
    cadet_profile_id = cadet_profile.id

    overlapping = (
        db.query(LeaveRequest)
        .filter(
            LeaveRequest.cadet_id == cadet_profile_id,
            LeaveRequest.status.in_(
                [
                    LeaveStatus.PENDING_LEADER,
                    LeaveStatus.PENDING_JUO,
                    LeaveStatus.PENDING_ANO,
                    LeaveStatus.PENDING_CO,
                    LeaveStatus.APPROVED,
                ]
            ),
            LeaveRequest.from_date <= to_d,
            LeaveRequest.to_date >= from_d,
        )
        .first()
    )
    if overlapping:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Overlapping leave request already exists "
                f"({overlapping.from_date} to {overlapping.to_date})"
            ),
        )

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
    if not user.unit_id:
        raise AuthorizationError("Forbidden: Account has no assigned unit.")
    query = db.query(LeaveRequest).filter(LeaveRequest.unit_id == user.unit_id)
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    cadet_prof = _get_cadet_profile_for_user(db, user)
    cadet_prof_id = cadet_prof.id if cadet_prof else user.id

    if user_role_val in ("Cadet", "CADET"):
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

    if status_filter:
        try:
            validated_status = LeaveStatus(str(status_filter).strip().upper())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid leave status filter '{status_filter}'",
            ) from exc
        query = query.filter(LeaveRequest.status == validated_status)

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
    _, user_squad = _get_assigned_scope_ids(user)

    if user_role_val in ("Cadet", "CADET"):
        if cadet_user_id != user.id and leave.cadet_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Cadets may only view their own leave requests",
            )
    elif user_role_val in ("Leader", "CADET_LEADER"):
        if not user_squad or leave.squad_id != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Leaders may only view leave requests for their squad",
            )

    _enforce_leave_scope(db, user, leave)
    return map_leave_response(leave, db)


def _forbid_self_leave_action(user: User, leave: LeaveRequest, verb: str) -> None:
    """Prevent officers/leaders from reviewing, approving, or rejecting their own leave request."""
    actor_cp = getattr(user, "cadet_profile", None)
    if (actor_cp and str(leave.cadet_id) == str(actor_cp.id)) or str(leave.cadet_id) == str(
        user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Forbidden: Cannot {verb} your own leave request",
        )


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

    _forbid_self_leave_action(user, leave, "forward")

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    _, user_squad = _get_assigned_scope_ids(user)

    if user_role_val in ("Leader", "CADET_LEADER") and (
        not user_squad or leave.squad_id != user_squad
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Leaders may only review leave requests for cadets in their squad",
        )
    _enforce_leave_scope(db, user, leave)

    prev_state = leave.status.value
    if user_role_val in ("Leader", "CADET_LEADER"):
        if leave.status != LeaveStatus.PENDING_LEADER:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Leader can only forward leave in PENDING_LEADER status "
                    f"(current: {prev_state})"
                ),
            )
        new_state = LeaveStatus.PENDING_JUO
    elif user_role_val == "JUO":
        if leave.status not in (LeaveStatus.PENDING_LEADER, LeaveStatus.PENDING_JUO):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"JUO cannot forward leave in status {prev_state}",
            )
        new_state = LeaveStatus.PENDING_ANO
    elif user_role_val in ("ANO", "CO"):
        if leave.status not in (
            LeaveStatus.PENDING_LEADER,
            LeaveStatus.PENDING_JUO,
            LeaveStatus.PENDING_ANO,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot forward leave request in status {prev_state}",
            )
        new_state = LeaveStatus.PENDING_CO
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{user_role_val}' cannot forward leave requests",
        )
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

    _enforce_leave_scope(db, user, leave)
    _forbid_self_leave_action(user, leave, "approve")

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if leave.status == LeaveStatus.PENDING_CO and user_role_val != "CO":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only CO may approve leave requests escalated to CO",
        )

    if leave.status in (LeaveStatus.APPROVED, LeaveStatus.REJECTED, LeaveStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve leave request already in status {leave.status.value}",
        )

    cadet_profile = leave.cadet
    if not cadet_profile and leave.cadet_id:
        cadet_profile = (
            db.query(CadetProfile)
            .filter(
                (CadetProfile.id == str(leave.cadet_id))
                | (CadetProfile.user_id == str(leave.cadet_id))
            )
            .first()
        )
    authoritative_squad_id = cadet_profile.squad_id if cadet_profile else leave.squad_id
    if not authoritative_squad_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot synchronize leave attendance: cadet squad could not be resolved",
        )
    squad = resolve_squad_scope(db, str(authoritative_squad_id))
    if str(squad.unit_id) != str(leave.unit_id) or (
        leave.contingent_id and str(squad.contingent_id) != str(leave.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot synchronize leave attendance: cadet squad scope mismatch",
        )
    if cadet_profile and (
        str(cadet_profile.unit_id) != str(squad.unit_id)
        or str(cadet_profile.contingent_id) != str(squad.contingent_id)
        or str(cadet_profile.company_id) != str(squad.company_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot synchronize leave attendance: inconsistent cadet profile hierarchy",
        )

    prev_state = leave.status.value
    leave.status = LeaveStatus.APPROVED
    leave.decided_by_id = user.id
    leave.decided_at = utc_now()
    leave.decision_remarks = data.notes or "Approved"
    leave.version += 1
    db.add(leave)

    # Attendance synchronization:
    # Synchronize presence records for overlapping parades within the cadet's validated scope
    parades = (
        db.query(Parade)
        .filter(
            Parade.unit_id == squad.unit_id,
            Parade.contingent_id == squad.contingent_id,
            (Parade.company_id.is_(None) | (Parade.company_id == squad.company_id)),
            Parade.parade_date >= leave.from_date,
            Parade.parade_date <= leave.to_date,
        )
        .all()
    )

    for parade in parades:
        sheet = (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.parade_id == parade.id,
                AttendanceSheet.squad_id == squad.id,
            )
            .first()
        )
        if sheet:
            if (
                str(sheet.unit_id) != str(squad.unit_id)
                or str(sheet.contingent_id) != str(squad.contingent_id)
                or str(sheet.company_id) != str(squad.company_id)
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Attendance sheet scope does not match cadet squad hierarchy",
                )
            if sheet.status in (SheetStatus.ANO_APPROVED, SheetStatus.LOCKED):
                continue
        else:
            sheet = AttendanceSheet(
                id=new_uuid(),
                unit_id=squad.unit_id,
                contingent_id=squad.contingent_id,
                company_id=squad.company_id,
                parade_id=parade.id,
                squad_id=squad.id,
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
                unit_id=squad.unit_id,
                contingent_id=squad.contingent_id,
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

    _enforce_leave_scope(db, user, leave)
    _forbid_self_leave_action(user, leave, "reject")

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    _, user_squad = _get_assigned_scope_ids(user)

    if user_role_val in ("Leader", "CADET_LEADER") and (
        not user_squad or leave.squad_id != user_squad
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Leaders may only reject leave requests for cadets in their squad",
        )

    if user_role_val in ("Leader", "CADET_LEADER") and leave.status != LeaveStatus.PENDING_LEADER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Leaders may only reject leave requests in PENDING_LEADER status",
        )
    if user_role_val == "JUO" and leave.status not in (
        LeaveStatus.PENDING_LEADER,
        LeaveStatus.PENDING_JUO,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: JUO may not reject leave requests escalated beyond JUO",
        )

    if leave.status == LeaveStatus.PENDING_CO and user_role_val != "CO":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only CO may reject leave requests escalated to CO",
        )

    if leave.status in (LeaveStatus.APPROVED, LeaveStatus.REJECTED, LeaveStatus.CANCELLED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot reject leave request already in status {leave.status.value}",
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
