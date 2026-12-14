"""Business logic for Achievements, Rank Eligibility, and Promotion Proposals."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from database.base import new_uuid
from database.models import (
    AcademicRecord,
    Achievement,
    AttendanceRecord,
    AttendanceStatus,
    CadetProfile,
    CampApplication,
    ExamResult,
    PromotionProposal,
    RankHistory,
)
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.expansion_common import (
    enforce_cadet_target_scope,
    enforce_contingent_or_unit_write,
    record_audit,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.org.service import CADET_RANK_ORDER
from modules.recognition.schemas import (
    AchievementCreateRequest,
    PromotionDecisionRequest,
    PromotionProposalCreateRequest,
)


def _rank_val(r: Any) -> str:
    return r.value if hasattr(r, "value") else str(r)


def _achievement_dict(a: Achievement) -> dict[str, Any]:
    cp = a.cadet
    return {
        "id": a.id,
        "cadet_id": a.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "unit_id": a.unit_id,
        "contingent_id": a.contingent_id,
        "title": a.title,
        "category": a.category,
        "level": a.level,
        "awarded_date": a.awarded_date.isoformat(),
        "issuer": a.issuer,
        "description": a.description,
    }


def _proposal_dict(p: PromotionProposal) -> dict[str, Any]:
    cp = p.cadet
    return {
        "id": p.id,
        "cadet_id": p.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "from_rank": _rank_val(p.from_rank),
        "to_rank": _rank_val(p.to_rank),
        "reason": p.reason,
        "status": p.status,
        "proposed_by_id": p.proposed_by_id,
        "proposed_by_name": p.proposed_by.full_name if p.proposed_by else "Officer",
        "decided_by_name": p.decided_by.full_name if p.decided_by else None,
        "decision_notes": p.decision_notes,
        "decided_at": p.decided_at.isoformat() if p.decided_at else None,
        "created_at": p.created_at.isoformat() if p.created_at else "",
    }


def list_achievements(
    db: Session, actor: Any, *, cadet_id: str | None = None
) -> list[dict[str, Any]]:
    scoped_ids = [cp.id for cp in scoped_cadet_profiles_query(db, actor).all()]
    if not scoped_ids:
        return []
    q = db.query(Achievement).filter(Achievement.cadet_id.in_(scoped_ids))
    if cadet_id:
        if cadet_id not in scoped_ids:
            cp = db.query(CadetProfile).filter(CadetProfile.id == str(cadet_id)).first()
            if not cp:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
            enforce_cadet_target_scope(actor, cp)
        q = q.filter(Achievement.cadet_id == str(cadet_id))
    rows = q.order_by(Achievement.awarded_date.desc(), Achievement.created_at.desc()).all()
    return [_achievement_dict(a) for a in rows]


def create_achievement(
    db: Session, actor: Any, payload: AchievementCreateRequest
) -> dict[str, Any]:
    if role_str(actor) not in {"CO", "ANO", "JUO"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only CO, ANO, or JUO may record achievements",
        )
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_cadet_target_scope(actor, cp)

    ach = Achievement(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        cadet_id=cp.id,
        title=payload.title.strip(),
        category=payload.category,
        level=payload.level,
        awarded_date=payload.awarded_date,
        issuer=payload.issuer.strip(),
        description=payload.description.strip() if payload.description else None,
        recorded_by_id=actor.id,
    )
    db.add(ach)
    record_audit(
        db,
        actor,
        "ACHIEVEMENT_RECORDED",
        "Achievement",
        ach.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"cadet_id": cp.id, "title": ach.title, "level": ach.level},
    )
    db.commit()
    db.refresh(ach)
    return _achievement_dict(ach)


def compute_rank_eligibility(db: Session, cp: CadetProfile) -> dict[str, Any]:
    """Compute data-backed promotion readiness metrics for a cadet."""
    cur_rank = _rank_val(cp.rank)
    next_rank = None
    if cur_rank in CADET_RANK_ORDER:
        idx = CADET_RANK_ORDER.index(cur_rank)
        if idx + 1 < len(CADET_RANK_ORDER):
            next_rank = CADET_RANK_ORDER[idx + 1]

    att_rows = db.query(AttendanceRecord).filter(AttendanceRecord.cadet_id == cp.id).all()
    att_total = len(att_rows)
    att_present = sum(
        1
        for r in att_rows
        if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE, AttendanceStatus.EXCUSED)
    )
    att_pct = round((att_present / att_total) * 100, 1) if att_total else 0.0

    latest_acad = (
        db.query(AcademicRecord)
        .filter(AcademicRecord.cadet_id == cp.id)
        .order_by(AcademicRecord.academic_year.desc(), AcademicRecord.semester.desc())
        .first()
    )
    cgpa = round(float(latest_acad.cgpa), 2) if latest_acad else None

    passed_exams = (
        db.query(ExamResult)
        .filter(ExamResult.cadet_id == cp.id, ExamResult.passed.is_(True))
        .count()
    )
    completed_camps = (
        db.query(CampApplication)
        .filter(
            CampApplication.cadet_id == cp.id,
            CampApplication.status.in_(("SELECTED", "COMPLETED")),
        )
        .count()
    )
    return {
        "cadet_id": cp.id,
        "cadet_name": cp.user.full_name if cp.user else "Cadet",
        "cadet_no": cp.cadet_no,
        "current_rank": cur_rank,
        "next_rank": next_rank,
        "attendance_pct": att_pct,
        "attendance_count": att_total,
        "cgpa": cgpa,
        "passed_exams": passed_exams,
        "completed_camps": completed_camps,
        "eligible_next": bool(next_rank and att_pct >= 75.0),
    }


def list_promotion_proposals(
    db: Session,
    actor: Any,
    *,
    status_filter: str | None = None,
    cadet_id: str | None = None,
) -> list[dict[str, Any]]:
    scoped_ids = [cp.id for cp in scoped_cadet_profiles_query(db, actor).all()]
    if not scoped_ids:
        return []
    q = db.query(PromotionProposal).filter(PromotionProposal.cadet_id.in_(scoped_ids))
    if status_filter:
        q = q.filter(PromotionProposal.status == status_filter)
    if cadet_id:
        q = q.filter(PromotionProposal.cadet_id == str(cadet_id))
    rows = q.order_by(PromotionProposal.created_at.desc()).all()
    return [_proposal_dict(p) for p in rows]


def create_promotion_proposal(
    db: Session, actor: Any, payload: PromotionProposalCreateRequest
) -> dict[str, Any]:
    if role_str(actor) not in {"CO", "ANO", "JUO", "CADET_LEADER"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only officers or Cadet Leaders may submit promotion proposals",
        )
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_cadet_target_scope(actor, cp)

    from_val = _rank_val(cp.rank)
    to_val = _rank_val(payload.to_rank)
    if from_val not in CADET_RANK_ORDER or to_val not in CADET_RANK_ORDER:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unsupported rank transition",
        )
    if CADET_RANK_ORDER.index(to_val) <= CADET_RANK_ORDER.index(from_val):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Proposed rank must be strictly higher than current rank",
        )

    pending_dup = (
        db.query(PromotionProposal)
        .filter(
            PromotionProposal.cadet_id == cp.id,
            PromotionProposal.status == "PENDING",
        )
        .first()
    )
    if pending_dup:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A pending promotion proposal already exists for this cadet",
        )

    prop = PromotionProposal(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        cadet_id=cp.id,
        from_rank=cp.rank,
        to_rank=payload.to_rank,
        proposed_by_id=actor.id,
        reason=payload.reason.strip(),
        status="PENDING",
    )
    db.add(prop)
    record_audit(
        db,
        actor,
        "PROMOTION_PROPOSED",
        "PromotionProposal",
        prop.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"cadet_id": cp.id, "from_rank": from_val, "to_rank": to_val},
        reason=prop.reason,
    )
    db.commit()
    db.refresh(prop)
    return _proposal_dict(prop)


def decide_promotion_proposal(
    db: Session, actor: Any, proposal_id: str, payload: PromotionDecisionRequest
) -> dict[str, Any]:
    prop = (
        db.query(PromotionProposal)
        .filter(PromotionProposal.id == str(proposal_id))
        .first()
    )
    if not prop:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Promotion proposal not found"
        )
    enforce_contingent_or_unit_write(actor, prop.unit_id, prop.contingent_id)
    if prop.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Promotion proposal already decided ({prop.status})",
        )

    prop.status = payload.decision
    prop.decided_by_id = actor.id
    prop.decision_notes = payload.decision_notes.strip() if payload.decision_notes else None
    prop.decided_at = datetime.now(timezone.utc)

    cp = prop.cadet
    if payload.decision == "APPROVED":
        prev_rank = cp.rank
        cp.rank = prop.to_rank
        db.add(cp)
        db.add(
            RankHistory(
                id=new_uuid(),
                unit_id=cp.unit_id,
                contingent_id=cp.contingent_id,
                cadet_id=cp.id,
                from_rank=prev_rank,
                to_rank=prop.to_rank,
                changed_by_id=actor.id,
                reason=f"Promotion proposal approved: {prop.reason}",
            )
        )

    record_audit(
        db,
        actor,
        f"PROMOTION_{payload.decision}",
        "PromotionProposal",
        prop.id,
        unit_id=prop.unit_id,
        contingent_id=prop.contingent_id,
        before_data={"status": "PENDING", "rank": _rank_val(cp.rank)},
        after_data={
            "status": prop.status,
            "to_rank": _rank_val(prop.to_rank),
            "cadet_id": cp.id,
        },
        reason=prop.decision_notes or prop.reason,
    )
    db.commit()
    db.refresh(prop)
    return _proposal_dict(prop)
