"""Attendance management service implementing state transitions and audit logging."""

from datetime import datetime

from database.base import new_uuid, utc_now
from database.models import (
    AttendanceRecord,
    AttendanceSheet,
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    Parade,
    SheetStatus,
    Squad,
    User,
)
from database.models.enums import AttendanceStatus
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.attendance.schemas import (
    ApproveAttendanceRequest,
    AttendanceRecordResponse,
    CorrectRecordRequest,
    ParadeCreateRequest,
    ParadeDetailResponse,
    ParadeResponse,
    ReviewAttendanceRequest,
    SubmitAttendanceRequest,
)
from policy.permissions import enforce_scope


def _get_user_squad_id(user: User) -> str | None:
    cadet_prof = getattr(user, "cadet_profile", None)
    return getattr(cadet_prof, "squad_id", getattr(user, "squad_id", None))


def _resolve_contingent_id(db: Session, unit_id: str, squad_id: str | None = None) -> str:
    if squad_id:
        squad = db.query(Squad).filter(Squad.id == str(squad_id)).first()
        if squad and squad.contingent_id:
            return squad.contingent_id
    contingent = db.query(Contingent).filter(Contingent.unit_id == unit_id).first()
    if contingent:
        return contingent.id
    # Fallback to creating a contingent if unit exists
    new_c = Contingent(id=new_uuid(), unit_id=unit_id, name="Default Contingent")
    db.add(new_c)
    db.flush()
    return new_c.id


def _find_sheet_and_parade(
    db: Session,
    parade_or_sheet_id: str,
) -> tuple[Parade, AttendanceSheet]:
    pid = str(parade_or_sheet_id)
    # Check if ID is a sheet ID
    sheet = db.query(AttendanceSheet).filter(AttendanceSheet.id == pid).first()
    if sheet:
        parade = db.query(Parade).filter(Parade.id == sheet.parade_id).first()
        if parade:
            return parade, sheet

    # Check if ID is a parade ID
    parade = db.query(Parade).filter(Parade.id == pid).first()
    if parade:
        sheet = db.query(AttendanceSheet).filter(AttendanceSheet.parade_id == parade.id).first()
        if not sheet:
            # Create a default sheet for the parade
            contingent_id = parade.contingent_id or _resolve_contingent_id(db, parade.unit_id)
            company = db.query(Company).filter(Company.contingent_id == contingent_id).first()
            company_id = company.id if company else None
            squad = db.query(Squad).filter(Squad.unit_id == parade.unit_id).first()
            squad_id = squad.id if squad else new_uuid()
            sheet = AttendanceSheet(
                id=new_uuid(),
                unit_id=parade.unit_id,
                contingent_id=contingent_id,
                company_id=company_id or new_uuid(),
                parade_id=parade.id,
                squad_id=squad_id,
                status=SheetStatus.DRAFT,
            )
            db.add(sheet)
            db.flush()
        return parade, sheet

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Parade session not found",
    )


def create_parade(
    db: Session,
    user: User,
    data: ParadeCreateRequest,
) -> ParadeResponse:
    """Create a new parade or attendance session in DRAFT status."""
    enforce_scope(user, target_unit_id=user.unit_id, target_squad_id=data.squad_id)

    contingent_id = user.contingent_id or _resolve_contingent_id(
        db, str(user.unit_id), data.squad_id
    )
    parade_date = data.date.date() if isinstance(data.date, datetime) else data.date
    scheduled_at = (
        data.date
        if isinstance(data.date, datetime)
        else datetime.combine(data.date, datetime.min.time())
    )

    company_id = None
    if data.squad_id:
        squad = db.query(Squad).filter(Squad.id == str(data.squad_id)).first()
        if squad:
            company_id = squad.company_id

    parade = Parade(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=contingent_id,
        company_id=company_id,
        title=data.title,
        parade_date=parade_date,
        scheduled_at=scheduled_at,
        created_by_id=user.id,
    )
    db.add(parade)
    db.flush()

    # Create AttendanceSheet in DRAFT
    target_squad_id = str(data.squad_id) if data.squad_id else None
    if not target_squad_id:
        squad = db.query(Squad).filter(Squad.unit_id == user.unit_id).first()
        target_squad_id = squad.id if squad else new_uuid()

    if not company_id:
        squad = db.query(Squad).filter(Squad.id == target_squad_id).first()
        company_id = squad.company_id if squad else new_uuid()

    sheet = AttendanceSheet(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=contingent_id,
        company_id=company_id or new_uuid(),
        parade_id=parade.id,
        squad_id=target_squad_id,
        status=SheetStatus.DRAFT,
    )
    db.add(sheet)
    db.flush()

    # Transaction-consistent audit record
    audit = AuditLog(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=contingent_id,
        actor_id=user.id,
        action="ATTENDANCE_SESSION_CREATED",
        entity_type="ParadeSession",
        entity_id=parade.id,
        before_data=None,
        after_data={"status": "DRAFT", "title": parade.title, "sheet_id": sheet.id},
        reason=f"Parade session '{parade.title}' created",
    )
    db.add(audit)
    db.commit()

    return ParadeResponse(
        id=parade.id,
        unit_id=parade.unit_id,
        squad_id=target_squad_id,
        title=parade.title,
        date=scheduled_at,
        status="DRAFT",
        created_by_id=user.id,
        created_at=parade.created_at or utc_now(),
    )


def get_parades(
    db: Session,
    user: User,
    status_filter: str | None = None,
) -> list[ParadeResponse]:
    """List parades filtered by user scope and optional status."""
    query = db.query(Parade).filter(Parade.unit_id == user.unit_id)
    parades = query.order_by(Parade.parade_date.desc()).all()

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    responses = []
    for p in parades:
        sheet = db.query(AttendanceSheet).filter(AttendanceSheet.parade_id == p.id).first()
        status_val = sheet.status.value if sheet else "DRAFT"

        if status_filter and status_val != status_filter:
            continue

        if user_role_val in ("Cadet", "CADET", "Leader", "CADET_LEADER") and user_squad:
            if sheet and sheet.squad_id != user_squad:
                continue

        responses.append(
            ParadeResponse(
                id=p.id,
                unit_id=p.unit_id,
                squad_id=sheet.squad_id if sheet else None,
                title=p.title,
                date=datetime.combine(p.parade_date, datetime.min.time()),
                status=status_val,
                created_by_id=p.created_by_id,
                created_at=p.created_at,
            )
        )
    return responses


def get_parade_detail(
    db: Session,
    user: User,
    parade_id: str,
) -> ParadeDetailResponse:
    """Get complete parade details with all associated cadet attendance records."""
    parade, sheet = _find_sheet_and_parade(db, parade_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET"):
        if user.unit_id != parade.unit_id or (sheet.squad_id and user_squad != sheet.squad_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Parade is outside your assigned unit/squad",
            )
    else:
        enforce_scope(user, target_unit_id=parade.unit_id, target_squad_id=sheet.squad_id)

    records = db.query(AttendanceRecord).filter(AttendanceRecord.sheet_id == sheet.id).all()

    record_responses = []
    for r in records:
        cadet_prof = db.query(CadetProfile).filter(CadetProfile.id == r.cadet_id).first()
        cadet_user = cadet_prof.user if cadet_prof else None
        cadet_user_id = cadet_user.id if cadet_user else None

        # Cadets can only see their own attendance record within a parade
        if (
            user_role_val in ("Cadet", "CADET")
            and cadet_user_id != user.id
            and r.cadet_id != user.id
        ):
            continue

        record_responses.append(
            AttendanceRecordResponse(
                id=r.id,
                session_id=parade.id,
                sheet_id=sheet.id,
                cadet_id=cadet_user_id or r.cadet_id,
                cadet_name=cadet_user.full_name if cadet_user else None,
                cadet_number=cadet_prof.cadet_no if cadet_prof else None,
                status=r.status.value if hasattr(r.status, "value") else str(r.status),
                remarks=r.remarks,
                recorded_by_id=r.marked_by_id,
                updated_at=r.updated_at,
            )
        )

    status_val = sheet.status.value if hasattr(sheet.status, "value") else str(sheet.status)
    dt = parade.scheduled_at or datetime.combine(parade.parade_date, datetime.min.time())

    return ParadeDetailResponse(
        id=parade.id,
        unit_id=parade.unit_id,
        squad_id=sheet.squad_id,
        title=parade.title,
        date=dt,
        status=status_val,
        created_by_id=parade.created_by_id,
        created_at=parade.created_at,
        records=record_responses,
    )


def submit_squad_attendance(
    db: Session,
    user: User,
    parade_id: str,
    data: SubmitAttendanceRequest,
) -> ParadeDetailResponse:
    """Submit squad-level attendance entries (DRAFT/SUBMITTED -> SUBMITTED)."""
    parade, sheet = _find_sheet_and_parade(db, parade_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if sheet.status not in (SheetStatus.DRAFT, SheetStatus.SUBMITTED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot submit attendance when status is {sheet.status.value}",
        )

    # Leader can only submit for their assigned squad
    if user_role_val in ("Leader", "CADET_LEADER"):
        target_s = str(data.squad_id) if data.squad_id else sheet.squad_id
        if target_s and user_squad and target_s != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Leaders may only submit attendance for their assigned squad",
            )

    # Collect existing cadet IDs to prevent duplicate attendance records
    existing_records = (
        db.query(AttendanceRecord.cadet_id).filter(AttendanceRecord.sheet_id == sheet.id).all()
    )
    existing_cadet_ids = {row[0] for row in existing_records}

    for item in data.records:
        cid = str(item.cadet_id)
        # Look up CadetProfile by id or user_id
        cadet_prof = (
            db.query(CadetProfile)
            .filter((CadetProfile.id == cid) | (CadetProfile.user_id == cid))
            .first()
        )
        if not cadet_prof:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cadet ID {item.cadet_id} does not exist",
            )

        # Leader scope: verify cadet belongs to leader's squad
        if user_role_val in ("Leader", "CADET_LEADER") and user_squad:
            if cadet_prof.squad_id != user_squad:
                c_name = cadet_prof.user.full_name if cadet_prof.user else "Cadet"
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Cadet {c_name} does not belong to your squad",
                )

        if cadet_prof.id in existing_cadet_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate attendance record for cadet ID {item.cadet_id}",
            )

        # Normalize status string to AttendanceStatus
        status_str = item.status.upper()
        if status_str in ("ON_LEAVE", "LEAVE"):
            att_status = AttendanceStatus.LEAVE
        elif status_str in ("ABSENT",):
            att_status = AttendanceStatus.ABSENT
        elif status_str in ("LATE",):
            att_status = AttendanceStatus.LATE
        else:
            att_status = AttendanceStatus.PRESENT

        record = AttendanceRecord(
            id=new_uuid(),
            unit_id=sheet.unit_id,
            contingent_id=sheet.contingent_id,
            sheet_id=sheet.id,
            cadet_id=cadet_prof.id,
            status=att_status,
            remarks=item.remarks,
            marked_by_id=user.id,
            marked_at=utc_now(),
        )
        db.add(record)
        existing_cadet_ids.add(cadet_prof.id)

    prev_state = sheet.status.value
    sheet.status = SheetStatus.SUBMITTED
    sheet.submitted_by_id = user.id
    sheet.submitted_at = utc_now()
    db.add(sheet)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=sheet.unit_id,
        contingent_id=sheet.contingent_id,
        actor_id=user.id,
        action="ATTENDANCE_SUBMITTED",
        entity_type="ParadeSession",
        entity_id=parade.id,
        before_data={"status": prev_state},
        after_data={"status": "SUBMITTED", "records_count": len(data.records)},
        reason=f"Attendance submitted with {len(data.records)} records",
    )
    db.add(audit)
    db.commit()

    return get_parade_detail(db, user, parade.id)


def review_attendance(
    db: Session,
    user: User,
    parade_id: str,
    data: ReviewAttendanceRequest,
) -> ParadeResponse:
    """Transition parade attendance: SUBMITTED -> JUO_REVIEWED."""
    parade, sheet = _find_sheet_and_parade(db, parade_id)

    if sheet.status != SheetStatus.SUBMITTED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Expected SUBMITTED status for JUO review, got {sheet.status.value}",
        )

    prev_state = sheet.status.value
    sheet.status = SheetStatus.JUO_REVIEWED
    sheet.reviewed_by_id = user.id
    sheet.reviewed_at = utc_now()
    db.add(sheet)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=sheet.unit_id,
        contingent_id=sheet.contingent_id,
        actor_id=user.id,
        action="ATTENDANCE_REVIEWED",
        entity_type="ParadeSession",
        entity_id=parade.id,
        before_data={"status": prev_state},
        after_data={"status": "JUO_REVIEWED"},
        reason=data.notes or "JUO reviewed squad attendance",
    )
    db.add(audit)
    db.commit()

    dt = parade.scheduled_at or datetime.combine(parade.parade_date, datetime.min.time())
    return ParadeResponse(
        id=parade.id,
        unit_id=parade.unit_id,
        squad_id=sheet.squad_id,
        title=parade.title,
        date=dt,
        status="JUO_REVIEWED",
        created_by_id=parade.created_by_id,
        created_at=parade.created_at,
    )


def approve_attendance(
    db: Session,
    user: User,
    parade_id: str,
    data: ApproveAttendanceRequest,
) -> ParadeResponse:
    """Transition parade attendance: JUO_REVIEWED -> ANO_APPROVED."""
    parade, sheet = _find_sheet_and_parade(db, parade_id)

    if sheet.status != SheetStatus.JUO_REVIEWED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Expected JUO_REVIEWED status for ANO approval, got {sheet.status.value}",
        )

    prev_state = sheet.status.value
    sheet.status = SheetStatus.ANO_APPROVED
    sheet.approved_by_id = user.id
    sheet.approved_at = utc_now()
    db.add(sheet)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=sheet.unit_id,
        contingent_id=sheet.contingent_id,
        actor_id=user.id,
        action="ATTENDANCE_APPROVED",
        entity_type="ParadeSession",
        entity_id=parade.id,
        before_data={"status": prev_state},
        after_data={"status": "ANO_APPROVED"},
        reason=data.notes or "ANO approved attendance",
    )
    db.add(audit)
    db.commit()

    dt = parade.scheduled_at or datetime.combine(parade.parade_date, datetime.min.time())
    return ParadeResponse(
        id=parade.id,
        unit_id=parade.unit_id,
        squad_id=sheet.squad_id,
        title=parade.title,
        date=dt,
        status="ANO_APPROVED",
        created_by_id=parade.created_by_id,
        created_at=parade.created_at,
    )


def lock_attendance(
    db: Session,
    user: User,
    parade_id: str,
) -> ParadeResponse:
    """Transition parade attendance: ANO_APPROVED -> LOCKED."""
    parade, sheet = _find_sheet_and_parade(db, parade_id)

    if sheet.status != SheetStatus.ANO_APPROVED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Expected ANO_APPROVED status to lock attendance, got {sheet.status.value}",
        )

    prev_state = sheet.status.value
    sheet.status = SheetStatus.LOCKED
    sheet.locked_at = utc_now()
    db.add(sheet)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=sheet.unit_id,
        contingent_id=sheet.contingent_id,
        actor_id=user.id,
        action="ATTENDANCE_LOCKED",
        entity_type="ParadeSession",
        entity_id=parade.id,
        before_data={"status": prev_state},
        after_data={"status": "LOCKED"},
        reason="Attendance session locked for permanent records",
    )
    db.add(audit)
    db.commit()

    dt = parade.scheduled_at or datetime.combine(parade.parade_date, datetime.min.time())
    return ParadeResponse(
        id=parade.id,
        unit_id=parade.unit_id,
        squad_id=sheet.squad_id,
        title=parade.title,
        date=dt,
        status="LOCKED",
        created_by_id=parade.created_by_id,
        created_at=parade.created_at,
    )


def correct_attendance_record(
    db: Session,
    user: User,
    parade_id: str,
    record_id: str,
    data: CorrectRecordRequest,
) -> AttendanceRecordResponse:
    """Apply an authorized correction to a locked/approved record with mandatory audit reason."""
    parade, sheet = _find_sheet_and_parade(db, parade_id)
    rid = str(record_id)
    record = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.id == rid, AttendanceRecord.sheet_id == sheet.id)
        .first()
    )
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Attendance record not found in this parade session",
        )

    prev_status = record.status.value if hasattr(record.status, "value") else str(record.status)
    status_str = data.status.upper()
    if status_str in ("ON_LEAVE", "LEAVE"):
        record.status = AttendanceStatus.LEAVE
    elif status_str in ("ABSENT",):
        record.status = AttendanceStatus.ABSENT
    elif status_str in ("LATE",):
        record.status = AttendanceStatus.LATE
    else:
        record.status = AttendanceStatus.PRESENT

    if data.remarks:
        record.remarks = data.remarks
    record.marked_by_id = user.id
    record.marked_at = utc_now()
    db.add(record)

    # Mandatory reason captured in immutable audit trail
    audit = AuditLog(
        id=new_uuid(),
        unit_id=sheet.unit_id,
        contingent_id=sheet.contingent_id,
        actor_id=user.id,
        action="ATTENDANCE_RECORD_CORRECTED",
        entity_type="AttendanceRecord",
        entity_id=record.id,
        before_data={"status": prev_status},
        after_data={"status": data.status},
        reason=data.reason,
    )
    db.add(audit)
    db.commit()

    cadet_prof = db.query(CadetProfile).filter(CadetProfile.id == record.cadet_id).first()
    cadet_user = cadet_prof.user if cadet_prof else None

    return AttendanceRecordResponse(
        id=record.id,
        session_id=parade.id,
        sheet_id=sheet.id,
        cadet_id=cadet_user.id if cadet_user else record.cadet_id,
        cadet_name=cadet_user.full_name if cadet_user else None,
        cadet_number=cadet_prof.cadet_no if cadet_prof else None,
        status=data.status,
        remarks=record.remarks,
        recorded_by_id=record.marked_by_id,
        updated_at=record.updated_at,
    )
