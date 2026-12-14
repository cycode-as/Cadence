"""Service logic for Camps, Nominations, Training Sessions, and Assessments."""

from __future__ import annotations

from typing import Any

from database.base import new_uuid
from database.models import (
    CadetProfile,
    Camp,
    CampApplication,
    ConsentRecord,
    Contingent,
    GuardianLink,
    TrainingParticipation,
    TrainingSession,
    User,
)
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.camps_training.schemas import (
    CampCreateRequest,
    CampDecisionRequest,
    CampNominateRequest,
    TrainingParticipationRequest,
    TrainingSessionCreateRequest,
)
from modules.expansion_common import (
    apply_unit_or_contingent_read_filter,
    enforce_cadet_target_scope,
    enforce_contingent_or_unit_write,
    is_adult_cadet,
    record_audit,
    require_cadet_profile,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.org.service import _resolve_cadet_profile
from policy.permissions import (
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_company_scope,
    resolve_squad_scope,
)


def _camp_dict(camp: Camp) -> dict[str, Any]:
    approved_cnt = sum(
        1 for a in (camp.applications or []) if a.status in {"APPROVED", "ATTENDED"}
    )
    return {
        "id": camp.id,
        "unit_id": camp.unit_id,
        "contingent_id": camp.contingent_id,
        "title": camp.title,
        "camp_type": camp.camp_type,
        "location": camp.location,
        "start_date": camp.start_date.isoformat(),
        "end_date": camp.end_date.isoformat(),
        "capacity": camp.capacity,
        "approved_count": approved_cnt,
        "eligibility_notes": camp.eligibility_notes or "",
        "latitude": camp.latitude,
        "longitude": camp.longitude,
        "status": camp.status,
    }


def _app_dict(app: CampApplication) -> dict[str, Any]:
    cp = app.cadet
    u = cp.user if cp else None
    return {
        "id": app.id,
        "camp_id": app.camp_id,
        "camp_title": app.camp.title if app.camp else "Camp",
        "cadet_id": app.cadet_id,
        "cadet_no": cp.cadet_no if cp else "",
        "cadet_name": u.full_name if u else "Cadet",
        "contingent_id": app.contingent_id,
        "mode": app.mode,
        "status": app.status,
        "notes": app.notes or "",
        "consent_id": app.consent_id,
    }


def list_camps(db: Session, user: User) -> list[dict[str, Any]]:
    q = apply_unit_or_contingent_read_filter(db.query(Camp), Camp, user)
    camps = q.order_by(Camp.start_date.asc()).all()
    return [_camp_dict(c) for c in camps]


def create_camp(db: Session, user: User, data: CampCreateRequest) -> dict[str, Any]:
    r = role_str(user)
    if r not in {"CO", "ANO"} or not user.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only CO or assigned ANO can create camps",
        )
    if data.end_date < data.start_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="end_date must be on or after start_date",
        )
    cont_id = None
    if r == "ANO":
        ano_cont = require_ano_contingent(user)
        if data.contingent_id and str(data.contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ANO can only create camps for their assigned contingent",
            )
        cont_id = ano_cont
    elif data.contingent_id:
        cont = db.query(Contingent).filter(Contingent.id == data.contingent_id).first()
        if not cont or str(cont.unit_id) != str(user.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Contingent not found in unit",
            )
        cont_id = cont.id

    camp = Camp(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=cont_id,
        title=data.title.strip(),
        camp_type=data.camp_type.strip().upper(),
        location=data.location.strip(),
        start_date=data.start_date,
        end_date=data.end_date,
        capacity=data.capacity,
        eligibility_notes=data.eligibility_notes,
        latitude=data.latitude,
        longitude=data.longitude,
        status="OPEN",
        created_by_id=user.id,
    )
    db.add(camp)
    db.flush()
    record_audit(
        db,
        user,
        "CAMP_CREATED",
        "Camp",
        camp.id,
        unit_id=camp.unit_id,
        contingent_id=camp.contingent_id,
        after_data={"title": camp.title, "camp_type": camp.camp_type},
    )
    db.commit()
    db.refresh(camp)
    return _camp_dict(camp)


def get_camp_detail(db: Session, user: User, camp_id: str) -> dict[str, Any]:
    camp = db.query(Camp).filter(Camp.id == str(camp_id)).first()
    if not camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camp not found")
    r = role_str(user)
    if str(camp.unit_id) != str(user.unit_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Camp belongs to another unit",
        )
    if r == "ANO":
        ano_cont = require_ano_contingent(user)
        if camp.contingent_id and str(camp.contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Camp belongs to another contingent",
            )
    elif (
        camp.contingent_id
        and user.contingent_id
        and str(camp.contingent_id) != str(user.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Camp belongs to another contingent",
        )

    apps = (
        db.query(CampApplication)
        .filter(CampApplication.camp_id == camp.id)
        .order_by(CampApplication.created_at.desc())
        .all()
    )
    visible_apps = []
    for app in apps:
        try:
            enforce_cadet_target_scope(user, app.cadet)
            visible_apps.append(_app_dict(app))
        except HTTPException:
            continue
    out = _camp_dict(camp)
    out["applications"] = visible_apps
    return out


def apply_for_camp(
    db: Session, user: User, camp_id: str, notes: str | None = None
) -> dict[str, Any]:
    cp = require_cadet_profile(db, user)
    camp = db.query(Camp).filter(Camp.id == str(camp_id)).first()
    if not camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camp not found")
    if str(camp.unit_id) != str(cp.unit_id) or (
        camp.contingent_id and str(camp.contingent_id) != str(cp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Camp is outside your unit/contingent",
        )
    if camp.status != "OPEN":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Camp registration is closed"
        )
    existing = (
        db.query(CampApplication)
        .filter(CampApplication.camp_id == camp.id, CampApplication.cadet_id == cp.id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already registered or nominated for this camp",
        )

    # Minor (<18) with verified guardian requires explicit guardian consent
    consent_id = None
    initial_status = "APPLIED"
    if not is_adult_cadet(cp):
        link = (
            db.query(GuardianLink)
            .filter(GuardianLink.cadet_id == cp.id, GuardianLink.verified.is_(True))
            .first()
        )
        if link:
            consent = ConsentRecord(
                id=new_uuid(),
                unit_id=cp.unit_id,
                contingent_id=cp.contingent_id,
                cadet_id=cp.id,
                parent_user_id=link.parent_user_id,
                consent_type="CAMP",
                title=f"Camp Participation Consent: {camp.title}",
                details=(
                    f"{camp.camp_type} at {camp.location} ({camp.start_date} to {camp.end_date})"
                ),
                deadline=camp.start_date,
                status="PENDING",
                requested_by_id=user.id,
            )
            db.add(consent)
            db.flush()
            consent_id = consent.id
            initial_status = "PENDING_CONSENT"

    app = CampApplication(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        camp_id=camp.id,
        cadet_id=cp.id,
        mode="REGISTRATION",
        status=initial_status,
        notes=notes,
        consent_id=consent_id,
    )
    db.add(app)
    db.flush()
    record_audit(
        db,
        user,
        "CAMP_APPLIED",
        "CampApplication",
        app.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"camp_id": camp.id, "status": initial_status},
    )
    db.commit()
    db.refresh(app)
    return _app_dict(app)


def nominate_cadet_for_camp(
    db: Session, user: User, camp_id: str, data: CampNominateRequest
) -> dict[str, Any]:
    camp = db.query(Camp).filter(Camp.id == str(camp_id)).first()
    if not camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camp not found")
    cp = _resolve_cadet_profile(db, data.cadet_id)
    enforce_contingent_or_unit_write(
        user, camp.unit_id, camp.contingent_id or cp.contingent_id
    )
    enforce_cadet_target_scope(user, cp)
    if str(cp.unit_id) != str(camp.unit_id) or (
        camp.contingent_id and str(cp.contingent_id) != str(camp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cadet is outside this camp's scope",
        )
    existing = (
        db.query(CampApplication)
        .filter(CampApplication.camp_id == camp.id, CampApplication.cadet_id == cp.id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cadet already has an application/nomination for this camp",
        )
    app = CampApplication(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        camp_id=camp.id,
        cadet_id=cp.id,
        mode="NOMINATION",
        status="NOMINATED",
        notes=data.notes,
        decided_by_id=user.id,
    )
    db.add(app)
    db.flush()
    record_audit(
        db,
        user,
        "CAMP_NOMINATED",
        "CampApplication",
        app.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"camp_id": camp.id, "cadet_id": cp.id},
    )
    db.commit()
    db.refresh(app)
    return _app_dict(app)


def decide_camp_application(
    db: Session, user: User, app_id: str, data: CampDecisionRequest
) -> dict[str, Any]:
    app = db.query(CampApplication).filter(CampApplication.id == str(app_id)).first()
    if not app:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Camp application not found"
        )
    enforce_contingent_or_unit_write(user, app.unit_id, app.contingent_id)
    if app.status == "PENDING_CONSENT" and data.status == "APPROVED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot approve minor cadet before verified guardian consent is approved",
        )
    if data.status == "APPROVED":
        camp = app.camp
        approved_cnt = (
            db.query(CampApplication)
            .filter(
                CampApplication.camp_id == camp.id,
                CampApplication.status.in_(["APPROVED", "ATTENDED"]),
            )
            .count()
        )
        if approved_cnt >= camp.capacity:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Camp capacity reached"
            )
    prev = app.status
    app.status = data.status
    app.decided_by_id = user.id
    if data.notes:
        app.notes = data.notes
    db.add(app)
    record_audit(
        db,
        user,
        "CAMP_DECISION",
        "CampApplication",
        app.id,
        unit_id=app.unit_id,
        contingent_id=app.contingent_id,
        before_data={"status": prev},
        after_data={"status": app.status},
        reason=data.notes,
    )
    db.commit()
    db.refresh(app)
    return _app_dict(app)


def list_training_sessions(db: Session, user: User) -> list[dict[str, Any]]:
    r = role_str(user)
    if r == "PARENT" or not user.unit_id:
        return []
    q = db.query(TrainingSession).filter(TrainingSession.unit_id == user.unit_id)
    if r == "ANO":
        ano_cont = require_ano_contingent(user)
        q = q.filter(
            TrainingSession.contingent_id.is_(None)
            | (TrainingSession.contingent_id == ano_cont)
        )
    elif r == "JUO":
        juo_comp = require_juo_company(user)
        q = q.filter(
            TrainingSession.company_id.is_(None) | (TrainingSession.company_id == juo_comp)
        )
        if user.contingent_id:
            q = q.filter(
                TrainingSession.contingent_id.is_(None)
                | (TrainingSession.contingent_id == user.contingent_id)
            )
    elif r in {"CADET_LEADER", "Leader"}:
        sq = require_leader_squad(user)
        q = q.filter(TrainingSession.squad_id.is_(None) | (TrainingSession.squad_id == sq))
    elif r == "CADET":
        cp = db.query(CadetProfile).filter(CadetProfile.user_id == user.id).first()
        if cp:
            q = q.filter(
                TrainingSession.contingent_id.is_(None)
                | (TrainingSession.contingent_id == cp.contingent_id)
            )
    sessions = q.order_by(TrainingSession.session_date.desc()).all()
    items = []
    for s in sessions:
        scores = [p.assessment_score for p in s.participations if p.assessment_score is not None]
        items.append(
            {
                "id": s.id,
                "title": s.title,
                "category": s.category,
                "topic": s.topic or "",
                "session_date": s.session_date.isoformat(),
                "instructor_name": s.instructor_name or "Staff",
                "location": s.location or "Parade Ground",
                "squad_id": s.squad_id,
                "company_id": s.company_id,
                "contingent_id": s.contingent_id,
                "participant_count": len(s.participations),
                "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            }
        )
    return items


def create_training_session(
    db: Session, user: User, data: TrainingSessionCreateRequest
) -> dict[str, Any]:
    r = role_str(user)
    if r not in {"CO", "ANO", "JUO", "CADET_LEADER"} or not user.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only officers and cadet leaders can create training sessions",
        )
    cont_id = user.contingent_id
    comp_id = data.company_id
    sq_id = data.squad_id
    if sq_id:
        sq = resolve_squad_scope(db, sq_id)
        enforce_scope(
            user,
            target_unit_id=sq.unit_id,
            target_contingent_id=sq.contingent_id,
            target_company_id=sq.company_id,
            target_squad_id=sq.id,
        )
        cont_id, comp_id = sq.contingent_id, sq.company_id
    elif comp_id:
        comp = resolve_company_scope(db, comp_id)
        enforce_scope(
            user,
            target_unit_id=comp.unit_id,
            target_contingent_id=comp.contingent_id,
            target_company_id=comp.id,
        )
        cont_id = comp.contingent_id
    else:
        if r == "ANO":
            cont_id = require_ano_contingent(user)
        elif r == "JUO":
            comp_id = require_juo_company(user)
        elif r == "CADET_LEADER":
            sq_id = require_leader_squad(user)
            sq = resolve_squad_scope(db, sq_id)
            cont_id, comp_id = sq.contingent_id, sq.company_id

    sess = TrainingSession(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=cont_id,
        company_id=comp_id,
        squad_id=sq_id,
        title=data.title.strip(),
        category=data.category.strip().upper(),
        topic=data.topic,
        session_date=data.session_date,
        instructor_name=data.instructor_name,
        location=data.location,
        created_by_id=user.id,
    )
    db.add(sess)
    db.flush()
    record_audit(
        db,
        user,
        "TRAINING_SESSION_CREATED",
        "TrainingSession",
        sess.id,
        unit_id=sess.unit_id,
        contingent_id=sess.contingent_id,
        after_data={"title": sess.title, "category": sess.category},
    )
    db.commit()
    return {
        "id": sess.id,
        "title": sess.title,
        "category": sess.category,
        "session_date": sess.session_date.isoformat(),
    }


def record_training_participation(
    db: Session, user: User, session_id: str, data: TrainingParticipationRequest
) -> dict[str, Any]:
    r = role_str(user)
    if r not in {"CO", "ANO", "JUO", "CADET_LEADER"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only officers and cadet leaders can record training participation",
        )
    sess = db.query(TrainingSession).filter(TrainingSession.id == str(session_id)).first()
    if not sess:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Training session not found"
        )
    cp = _resolve_cadet_profile(db, data.cadet_id)
    enforce_cadet_target_scope(user, cp)
    if str(sess.unit_id) != str(cp.unit_id) or (
        sess.contingent_id and str(sess.contingent_id) != str(cp.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cadet is outside this training session scope",
        )
    part = (
        db.query(TrainingParticipation)
        .filter(
            TrainingParticipation.session_id == sess.id,
            TrainingParticipation.cadet_id == cp.id,
        )
        .first()
    )
    if part:
        part.attended = data.attended
        part.assessment_score = data.assessment_score
        part.remarks = data.remarks
        part.recorded_by_id = user.id
    else:
        part = TrainingParticipation(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            session_id=sess.id,
            cadet_id=cp.id,
            attended=data.attended,
            assessment_score=data.assessment_score,
            remarks=data.remarks,
            recorded_by_id=user.id,
        )
    db.add(part)
    db.flush()
    record_audit(
        db,
        user,
        "TRAINING_ASSESSED",
        "TrainingParticipation",
        part.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"attended": part.attended, "score": part.assessment_score},
    )
    db.commit()
    return {
        "id": part.id,
        "session_id": sess.id,
        "cadet_id": cp.id,
        "attended": part.attended,
        "assessment_score": part.assessment_score,
    }


def list_training_participations(db: Session, user: User) -> list[dict[str, Any]]:
    scoped_ids = [c.id for c in scoped_cadet_profiles_query(db, user).all()]
    if not scoped_ids:
        return []
    rows = (
        db.query(TrainingParticipation)
        .filter(TrainingParticipation.cadet_id.in_(scoped_ids))
        .order_by(TrainingParticipation.created_at.desc())
        .all()
    )
    return [
        {
            "id": p.id,
            "session_title": p.session.title if p.session else "Session",
            "session_date": p.session.session_date.isoformat() if p.session else "",
            "cadet_name": p.cadet.user.full_name if p.cadet and p.cadet.user else "Cadet",
            "cadet_no": p.cadet.cadet_no if p.cadet else "",
            "attended": p.attended,
            "assessment_score": p.assessment_score,
            "remarks": p.remarks or "",
        }
        for p in rows
    ]
