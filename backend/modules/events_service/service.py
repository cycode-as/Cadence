"""Business logic for NCC Events and Community Service (SSCD)."""

from __future__ import annotations

from typing import Any

from database.base import new_uuid
from database.models import (
    CadetProfile,
    Contingent,
    Event,
    EventRegistration,
    ServiceActivity,
    ServiceParticipation,
)
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.events_service.schemas import (
    EventAttendanceRequest,
    EventCreateRequest,
    ServiceActivityCreateRequest,
    ServiceLogRequest,
)
from modules.expansion_common import (
    apply_unit_or_contingent_read_filter,
    enforce_cadet_target_scope,
    enforce_contingent_or_unit_write,
    record_audit,
    require_cadet_profile,
    role_str,
)
from policy.permissions import require_ano_contingent


def _event_dict(ev: Event) -> dict[str, Any]:
    active_regs = sum(1 for r in ev.registrations if r.status != "CANCELLED")
    attended_cnt = sum(1 for r in ev.registrations if r.status == "ATTENDED")
    return {
        "id": ev.id,
        "unit_id": ev.unit_id,
        "contingent_id": ev.contingent_id,
        "title": ev.title,
        "event_type": ev.event_type,
        "event_date": ev.event_date.isoformat(),
        "location": ev.location,
        "description": ev.description,
        "capacity": ev.capacity,
        "registered_count": active_regs,
        "attended_count": attended_cnt,
    }


def _reg_dict(reg: EventRegistration) -> dict[str, Any]:
    cp = reg.cadet
    return {
        "id": reg.id,
        "event_id": reg.event_id,
        "cadet_id": reg.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "status": reg.status,
    }


def _service_dict(act: ServiceActivity) -> dict[str, Any]:
    verified_hrs = sum(float(p.hours) for p in act.participations if p.verified)
    total_hrs = sum(float(p.hours) for p in act.participations)
    return {
        "id": act.id,
        "unit_id": act.unit_id,
        "contingent_id": act.contingent_id,
        "title": act.title,
        "activity_type": act.activity_type,
        "activity_date": act.activity_date.isoformat(),
        "location": act.location,
        "default_hours": float(act.default_hours),
        "description": act.description,
        "participant_count": len(act.participations),
        "verified_hours": round(verified_hrs, 1),
        "logged_hours": round(total_hrs, 1),
    }


def _part_dict(p: ServiceParticipation) -> dict[str, Any]:
    cp = p.cadet
    return {
        "id": p.id,
        "activity_id": p.activity_id,
        "cadet_id": p.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "hours": float(p.hours),
        "verified": bool(p.verified),
        "remarks": p.remarks,
    }


def _resolve_target_contingent(
    db: Session, actor: Any, requested_contingent_id: str | None
) -> str | None:
    if role_str(actor) == "ANO":
        ano_cont = require_ano_contingent(actor)
        if requested_contingent_id and str(requested_contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ANO cannot create records for another contingent",
            )
        return ano_cont
    if requested_contingent_id:
        cont = (
            db.query(Contingent)
            .filter(
                Contingent.id == str(requested_contingent_id),
                Contingent.unit_id == str(actor.unit_id),
            )
            .first()
        )
        if not cont:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Contingent not found in unit",
            )
        return cont.id
    return None


def _check_entity_read(actor: Any, unit_id: str, contingent_id: str | None) -> None:
    if not actor.unit_id or str(unit_id) != str(actor.unit_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Cross-unit access denied"
        )
    if role_str(actor) == "ANO":
        ano_cont = require_ano_contingent(actor)
        if contingent_id and str(contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Cross-contingent access denied"
            )
    elif contingent_id and actor.contingent_id and str(contingent_id) != str(actor.contingent_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Cross-contingent access denied"
        )


def list_events(db: Session, actor: Any) -> list[dict[str, Any]]:
    q = apply_unit_or_contingent_read_filter(db.query(Event), Event, actor)
    rows = q.order_by(Event.event_date.desc(), Event.created_at.desc()).all()
    return [_event_dict(ev) for ev in rows]


def create_event(db: Session, actor: Any, payload: EventCreateRequest) -> dict[str, Any]:
    target_cont = _resolve_target_contingent(db, actor, payload.contingent_id)
    enforce_contingent_or_unit_write(actor, actor.unit_id, target_cont)

    ev = Event(
        id=new_uuid(),
        unit_id=actor.unit_id,
        contingent_id=target_cont,
        title=payload.title.strip(),
        event_type=payload.event_type,
        event_date=payload.event_date,
        location=payload.location.strip(),
        description=payload.description.strip() if payload.description else None,
        capacity=payload.capacity,
        created_by_id=actor.id,
    )
    db.add(ev)
    record_audit(
        db,
        actor,
        "EVENT_CREATED",
        "Event",
        ev.id,
        unit_id=ev.unit_id,
        contingent_id=ev.contingent_id,
        after_data={"title": ev.title, "event_date": ev.event_date.isoformat()},
    )
    db.commit()
    db.refresh(ev)
    return _event_dict(ev)


def get_event_detail(db: Session, actor: Any, event_id: str) -> dict[str, Any]:
    ev = db.query(Event).filter(Event.id == str(event_id)).first()
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    _check_entity_read(actor, ev.unit_id, ev.contingent_id)

    visible_regs = []
    for reg in ev.registrations:
        try:
            enforce_cadet_target_scope(actor, reg.cadet)
            visible_regs.append(_reg_dict(reg))
        except HTTPException:
            continue
    out = _event_dict(ev)
    out["registrations"] = visible_regs
    return out


def register_for_event(db: Session, actor: Any, event_id: str) -> dict[str, Any]:
    cp = require_cadet_profile(db, actor)
    ev = db.query(Event).filter(Event.id == str(event_id)).first()
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    if str(ev.unit_id) != str(cp.unit_id) or (
        ev.contingent_id and str(ev.contingent_id) != str(cp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Event belongs to another scope"
        )
    existing = (
        db.query(EventRegistration)
        .filter(EventRegistration.event_id == ev.id, EventRegistration.cadet_id == cp.id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Already registered for this event"
        )
    active_cnt = sum(1 for r in ev.registrations if r.status != "CANCELLED")
    if active_cnt >= ev.capacity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Event capacity reached"
        )

    reg = EventRegistration(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        event_id=ev.id,
        cadet_id=cp.id,
        status="REGISTERED",
    )
    db.add(reg)
    record_audit(
        db,
        actor,
        "EVENT_REGISTERED",
        "EventRegistration",
        reg.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"event_id": ev.id, "cadet_id": cp.id},
    )
    db.commit()
    db.refresh(reg)
    return _reg_dict(reg)


def mark_event_attendance(
    db: Session, actor: Any, event_id: str, payload: EventAttendanceRequest
) -> dict[str, Any]:
    if role_str(actor) not in {"CO", "ANO", "JUO", "CADET_LEADER"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    ev = db.query(Event).filter(Event.id == str(event_id)).first()
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_cadet_target_scope(actor, cp)
    if str(ev.unit_id) != str(cp.unit_id) or (
        ev.contingent_id and str(ev.contingent_id) != str(cp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Cadet is outside event scope"
        )

    reg = (
        db.query(EventRegistration)
        .filter(EventRegistration.event_id == ev.id, EventRegistration.cadet_id == cp.id)
        .first()
    )
    if reg:
        reg.status = payload.status
    else:
        reg = EventRegistration(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            event_id=ev.id,
            cadet_id=cp.id,
            status=payload.status,
        )
        db.add(reg)
    record_audit(
        db,
        actor,
        "EVENT_ATTENDANCE_MARKED",
        "EventRegistration",
        reg.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"event_id": ev.id, "cadet_id": cp.id, "status": payload.status},
    )
    db.commit()
    db.refresh(reg)
    return _reg_dict(reg)


def list_service_activities(db: Session, actor: Any) -> list[dict[str, Any]]:
    q = apply_unit_or_contingent_read_filter(db.query(ServiceActivity), ServiceActivity, actor)
    rows = q.order_by(ServiceActivity.activity_date.desc(), ServiceActivity.created_at.desc()).all()
    return [_service_dict(act) for act in rows]


def create_service_activity(
    db: Session, actor: Any, payload: ServiceActivityCreateRequest
) -> dict[str, Any]:
    target_cont = _resolve_target_contingent(db, actor, payload.contingent_id)
    enforce_contingent_or_unit_write(actor, actor.unit_id, target_cont)

    act = ServiceActivity(
        id=new_uuid(),
        unit_id=actor.unit_id,
        contingent_id=target_cont,
        title=payload.title.strip(),
        activity_type=payload.activity_type,
        activity_date=payload.activity_date,
        location=payload.location.strip(),
        default_hours=payload.default_hours,
        description=payload.description.strip() if payload.description else None,
        created_by_id=actor.id,
    )
    db.add(act)
    record_audit(
        db,
        actor,
        "SERVICE_ACTIVITY_CREATED",
        "ServiceActivity",
        act.id,
        unit_id=act.unit_id,
        contingent_id=act.contingent_id,
        after_data={"title": act.title, "default_hours": float(act.default_hours)},
    )
    db.commit()
    db.refresh(act)
    return _service_dict(act)


def get_service_detail(db: Session, actor: Any, activity_id: str) -> dict[str, Any]:
    act = db.query(ServiceActivity).filter(ServiceActivity.id == str(activity_id)).first()
    if not act:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Service activity not found"
        )
    _check_entity_read(actor, act.unit_id, act.contingent_id)

    visible_parts = []
    for p in act.participations:
        try:
            enforce_cadet_target_scope(actor, p.cadet)
            visible_parts.append(_part_dict(p))
        except HTTPException:
            continue
    out = _service_dict(act)
    out["participations"] = visible_parts
    return out


def log_service_hours(
    db: Session, actor: Any, activity_id: str, payload: ServiceLogRequest
) -> dict[str, Any]:
    act = db.query(ServiceActivity).filter(ServiceActivity.id == str(activity_id)).first()
    if not act:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Service activity not found"
        )

    r = role_str(actor)
    if payload.cadet_id:
        if r not in {"CO", "ANO", "JUO", "CADET_LEADER"}:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
        if not cp:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
        enforce_cadet_target_scope(actor, cp)
    else:
        cp = require_cadet_profile(db, actor)

    if str(act.unit_id) != str(cp.unit_id) or (
        act.contingent_id and str(act.contingent_id) != str(cp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Activity belongs to another contingent/unit",
        )

    existing = (
        db.query(ServiceParticipation)
        .filter(
            ServiceParticipation.activity_id == act.id,
            ServiceParticipation.cadet_id == cp.id,
        )
        .first()
    )
    if existing:
        existing.hours = payload.hours
        existing.remarks = payload.remarks.strip() if payload.remarks else existing.remarks
        part = existing
    else:
        part = ServiceParticipation(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            activity_id=act.id,
            cadet_id=cp.id,
            hours=payload.hours,
            verified=False,
            remarks=payload.remarks.strip() if payload.remarks else None,
        )
        db.add(part)
    record_audit(
        db,
        actor,
        "SERVICE_HOURS_LOGGED",
        "ServiceParticipation",
        part.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"activity_id": act.id, "cadet_id": cp.id, "hours": float(payload.hours)},
    )
    db.commit()
    db.refresh(part)
    return _part_dict(part)


def verify_service_participation(
    db: Session, actor: Any, part_id: str
) -> dict[str, Any]:
    if role_str(actor) not in {"CO", "ANO", "JUO"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only CO, ANO, or JUO may verify service hours",
        )
    part = (
        db.query(ServiceParticipation).filter(ServiceParticipation.id == str(part_id)).first()
    )
    if not part:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Service participation record not found"
        )
    enforce_cadet_target_scope(actor, part.cadet)
    part.verified = True
    part.verified_by_id = actor.id
    record_audit(
        db,
        actor,
        "SERVICE_HOURS_VERIFIED",
        "ServiceParticipation",
        part.id,
        unit_id=part.unit_id,
        contingent_id=part.contingent_id,
        after_data={"cadet_id": part.cadet_id, "hours": float(part.hours), "verified": True},
    )
    db.commit()
    db.refresh(part)
    return _part_dict(part)
