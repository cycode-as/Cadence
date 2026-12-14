"""Business logic for Confidential Welfare / Grievances & Discipline Records."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from database.base import new_uuid
from database.models import (
    CadetProfile,
    DisciplineRecord,
    Role,
    User,
    WelfareRequest,
)
from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from modules.expansion_common import (
    enforce_cadet_target_scope,
    enforce_contingent_or_unit_write,
    record_audit,
    require_cadet_profile,
    role_str,
)
from modules.welfare.schemas import (
    DisciplineCreateRequest,
    DisciplineResolveRequest,
    WelfareAssignRequest,
    WelfareCreateRequest,
    WelfareResolveRequest,
)
from policy.permissions import require_ano_contingent


def _welfare_dict(w: WelfareRequest) -> dict[str, Any]:
    cp = w.cadet
    return {
        "id": w.id,
        "unit_id": w.unit_id,
        "contingent_id": w.contingent_id,
        "cadet_id": w.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "kind": w.kind,
        "subject": w.subject,
        "description": w.description,
        "status": w.status,
        "assigned_to_id": w.assigned_to_id,
        "assigned_to_name": w.assigned_to.full_name if w.assigned_to else None,
        "resolution_notes": w.resolution_notes,
        "resolved_at": w.resolved_at.isoformat() if w.resolved_at else None,
        "created_at": w.created_at.isoformat() if w.created_at else "",
    }


def _discipline_dict(d: DisciplineRecord) -> dict[str, Any]:
    cp = d.cadet
    return {
        "id": d.id,
        "unit_id": d.unit_id,
        "contingent_id": d.contingent_id,
        "cadet_id": d.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "record_type": d.record_type,
        "incident_date": d.incident_date.isoformat(),
        "description": d.description,
        "action_taken": d.action_taken,
        "resolved": bool(d.resolved),
    }


def list_welfare_requests(db: Session, actor: Any) -> list[dict[str, Any]]:
    r = role_str(actor)
    if not actor.unit_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing unit assignment")
    q = db.query(WelfareRequest).filter(WelfareRequest.unit_id == str(actor.unit_id))
    if r == "CO":
        pass
    elif r == "ANO":
        ano_cont = require_ano_contingent(actor)
        q = q.filter(WelfareRequest.contingent_id == str(ano_cont))
    elif r in {"JUO", "CADET_LEADER", "CADET"}:
        own_cp = db.query(CadetProfile).filter(CadetProfile.user_id == actor.id).first()
        if own_cp:
            q = q.filter(
                or_(
                    WelfareRequest.cadet_id == own_cp.id,
                    WelfareRequest.assigned_to_id == actor.id,
                )
            )
        else:
            q = q.filter(WelfareRequest.assigned_to_id == actor.id)
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    rows = q.order_by(WelfareRequest.created_at.desc()).all()
    return [_welfare_dict(row) for row in rows]


def create_welfare_request(
    db: Session, actor: Any, payload: WelfareCreateRequest
) -> dict[str, Any]:
    r = role_str(actor)
    if payload.cadet_id and r in {"CO", "ANO"}:
        cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
        if not cp:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
        enforce_cadet_target_scope(actor, cp)
    elif r in {"CADET", "CADET_LEADER", "JUO"}:
        cp = require_cadet_profile(db, actor)
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Select a cadet in your scope or submit from a cadet profile",
        )

    req = WelfareRequest(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        cadet_id=cp.id,
        kind=payload.kind,
        subject=payload.subject.strip(),
        description=payload.description.strip(),
        status="OPEN",
        created_by_id=actor.id,
    )
    db.add(req)
    record_audit(
        db,
        actor,
        "WELFARE_SUBMITTED",
        "WelfareRequest",
        req.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"cadet_id": cp.id, "kind": req.kind, "status": "OPEN"},
    )
    db.commit()
    db.refresh(req)
    return _welfare_dict(req)


def assign_welfare_request(
    db: Session, actor: Any, req_id: str, payload: WelfareAssignRequest
) -> dict[str, Any]:
    req = db.query(WelfareRequest).filter(WelfareRequest.id == str(req_id)).first()
    if not req:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Welfare request not found"
        )
    enforce_contingent_or_unit_write(actor, req.unit_id, req.contingent_id)

    assignee = db.query(User).filter(User.id == str(payload.assigned_to_id)).first()
    if not assignee or not assignee.is_active or str(assignee.unit_id) != str(req.unit_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assignee not found in unit or inactive",
        )
    if assignee.role in {Role.CADET, Role.PARENT}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Welfare cases must be assigned to an officer or leader",
        )
    if role_str(actor) == "ANO" and assignee.contingent_id:
        ano_cont = require_ano_contingent(actor)
        if str(assignee.contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot assign across contingents",
            )

    req.assigned_to_id = assignee.id
    if req.status == "OPEN":
        req.status = "ASSIGNED"
    record_audit(
        db,
        actor,
        "WELFARE_ASSIGNED",
        "WelfareRequest",
        req.id,
        unit_id=req.unit_id,
        contingent_id=req.contingent_id,
        after_data={"assigned_to_id": assignee.id, "status": req.status},
    )
    db.commit()
    db.refresh(req)
    return _welfare_dict(req)


def resolve_welfare_request(
    db: Session, actor: Any, req_id: str, payload: WelfareResolveRequest
) -> dict[str, Any]:
    req = db.query(WelfareRequest).filter(WelfareRequest.id == str(req_id)).first()
    if not req:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Welfare request not found"
        )
    if req.assigned_to_id and str(req.assigned_to_id) == str(actor.id):
        if not actor.unit_id or str(actor.unit_id) != str(req.unit_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    else:
        enforce_contingent_or_unit_write(actor, req.unit_id, req.contingent_id)

    req.status = payload.status
    req.resolution_notes = payload.resolution_notes.strip()
    if payload.status in {"RESOLVED", "CLOSED"}:
        req.resolved_at = datetime.now(timezone.utc)

    record_audit(
        db,
        actor,
        "WELFARE_UPDATED",
        "WelfareRequest",
        req.id,
        unit_id=req.unit_id,
        contingent_id=req.contingent_id,
        after_data={"status": req.status},
    )
    db.commit()
    db.refresh(req)
    return _welfare_dict(req)


def list_discipline_records(db: Session, actor: Any) -> list[dict[str, Any]]:
    """Confidential discipline listing strictly limited to CADET(self), ANO(contingent), CO."""
    r = role_str(actor)
    if r not in {"CO", "ANO", "CADET"} or not actor.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Confidential discipline records are restricted to Cadet (self), ANO, and CO",
        )
    q = db.query(DisciplineRecord).filter(DisciplineRecord.unit_id == str(actor.unit_id))
    if r == "ANO":
        ano_cont = require_ano_contingent(actor)
        q = q.filter(DisciplineRecord.contingent_id == str(ano_cont))
    elif r == "CADET":
        cp = require_cadet_profile(db, actor)
        q = q.filter(DisciplineRecord.cadet_id == cp.id)
    rows = q.order_by(
        DisciplineRecord.incident_date.desc(), DisciplineRecord.created_at.desc()
    ).all()
    return [_discipline_dict(d) for d in rows]


def create_discipline_record(
    db: Session, actor: Any, payload: DisciplineCreateRequest
) -> dict[str, Any]:
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_contingent_or_unit_write(actor, cp.unit_id, cp.contingent_id)

    rec = DisciplineRecord(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        cadet_id=cp.id,
        record_type=payload.record_type,
        incident_date=payload.incident_date,
        description=payload.description.strip(),
        action_taken=payload.action_taken.strip() if payload.action_taken else None,
        resolved=False,
        recorded_by_id=actor.id,
    )
    db.add(rec)
    record_audit(
        db,
        actor,
        "DISCIPLINE_RECORDED",
        "DisciplineRecord",
        rec.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"cadet_id": cp.id, "record_type": rec.record_type},
    )
    db.commit()
    db.refresh(rec)
    return _discipline_dict(rec)


def resolve_discipline_record(
    db: Session, actor: Any, rec_id: str, payload: DisciplineResolveRequest
) -> dict[str, Any]:
    rec = db.query(DisciplineRecord).filter(DisciplineRecord.id == str(rec_id)).first()
    if not rec:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Discipline record not found"
        )
    enforce_contingent_or_unit_write(actor, rec.unit_id, rec.contingent_id)
    rec.resolved = True
    if payload.action_taken:
        rec.action_taken = payload.action_taken.strip()
    record_audit(
        db,
        actor,
        "DISCIPLINE_RESOLVED",
        "DisciplineRecord",
        rec.id,
        unit_id=rec.unit_id,
        contingent_id=rec.contingent_id,
        after_data={"resolved": True},
    )
    db.commit()
    db.refresh(rec)
    return _discipline_dict(rec)
