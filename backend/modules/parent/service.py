"""Business logic for Parent / Guardian Portal, Consent & Adult-Cadet Privacy."""

from __future__ import annotations

import secrets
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
    Certificate,
    ConsentRecord,
    DisciplineRecord,
    ExamResult,
    GuardianLink,
    LeaveRequest,
    RankHistory,
    Role,
    TrainingParticipation,
    Unit,
    User,
    VisibilitySetting,
    WelfareRequest,
)
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from core.security import hash_password
from modules.expansion_common import (
    enforce_cadet_target_scope,
    is_adult_cadet,
    record_audit,
    require_cadet_profile,
    role_str,
)
from modules.parent.schemas import (
    VISIBILITY_SECTIONS,
    ConsentRequestCreate,
    ConsentRespondRequest,
    GuardianProvisionRequest,
    VisibilityUpdateRequest,
)

LEVEL_RANK = {"HIDDEN": 0, "SUMMARY": 1, "FULL": 2}
SENSITIVE_SECTIONS = {"DISCIPLINE", "WELFARE"}


def _clamp_level(level: str, ceiling: str) -> str:
    return ceiling if LEVEL_RANK.get(level, 0) > LEVEL_RANK.get(ceiling, 2) else level


def ensure_visibility_defaults(db: Session, cp: CadetProfile) -> dict[str, VisibilitySetting]:
    rows = db.query(VisibilitySetting).filter(VisibilitySetting.cadet_id == cp.id).all()
    by_sec = {row.section: row for row in rows}
    created_any = False
    for sec in VISIBILITY_SECTIONS:
        if sec not in by_sec:
            default_level = "HIDDEN" if sec in SENSITIVE_SECTIONS else "SUMMARY"
            default_ceiling = "SUMMARY" if sec in SENSITIVE_SECTIONS else "FULL"
            row = VisibilitySetting(
                id=new_uuid(),
                unit_id=cp.unit_id,
                contingent_id=cp.contingent_id,
                cadet_id=cp.id,
                section=sec,
                level=default_level,
                ceiling=default_ceiling,
            )
            db.add(row)
            by_sec[sec] = row
            created_any = True
    if created_any:
        db.commit()
        for row in by_sec.values():
            db.refresh(row)
    return by_sec


def _link_dict(gl: GuardianLink) -> dict[str, Any]:
    cp = gl.cadet
    p_user = gl.parent_user
    return {
        "id": gl.id,
        "parent_user_id": gl.parent_user_id,
        "parent_name": p_user.full_name if p_user else "Parent",
        "parent_email": p_user.email if p_user else "",
        "cadet_id": gl.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "is_adult": is_adult_cadet(cp) if cp else False,
        "relationship_label": gl.relationship_label,
        "verified": bool(gl.verified),
    }


def _consent_dict(c: ConsentRecord) -> dict[str, Any]:
    cp = c.cadet
    return {
        "id": c.id,
        "cadet_id": c.cadet_id,
        "cadet_name": cp.user.full_name if cp and cp.user else "Cadet",
        "cadet_no": cp.cadet_no if cp else "",
        "parent_user_id": c.parent_user_id,
        "consent_type": c.consent_type,
        "title": c.title,
        "details": c.details,
        "deadline": c.deadline.isoformat() if c.deadline else None,
        "status": c.status,
        "response_notes": c.response_notes,
        "responded_at": c.responded_at.isoformat() if c.responded_at else None,
        "created_at": c.created_at.isoformat() if c.created_at else "",
    }


def require_verified_guardian_link(
    db: Session, parent_user: User, cadet_id: str
) -> GuardianLink:
    link = (
        db.query(GuardianLink)
        .filter(
            GuardianLink.parent_user_id == parent_user.id,
            GuardianLink.cadet_id == str(cadet_id),
            GuardianLink.verified.is_(True),
        )
        .first()
    )
    if not link:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No verified guardian link exists for this cadet",
        )
    return link


def list_guardian_links_admin(db: Session, actor: Any) -> list[dict[str, Any]]:
    from modules.expansion_common import scoped_cadet_profiles_query

    scoped_ids = [cp.id for cp in scoped_cadet_profiles_query(db, actor).all()]
    if not scoped_ids:
        return []
    rows = (
        db.query(GuardianLink)
        .filter(GuardianLink.cadet_id.in_(scoped_ids))
        .order_by(GuardianLink.created_at.desc())
        .all()
    )
    return [_link_dict(gl) for gl in rows]


def provision_guardian_link(
    db: Session, actor: Any, payload: GuardianProvisionRequest
) -> dict[str, Any]:
    if role_str(actor) not in {"CO", "ANO"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only CO or ANO may create or link guardian accounts",
        )
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_cadet_target_scope(actor, cp)

    norm_email = str(payload.parent_email).strip().lower()
    existing_user = db.query(User).filter(User.email == norm_email).first()
    temp_password: str | None = None

    if existing_user:
        if existing_user.role != Role.PARENT:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already belongs to a non-guardian CADENCE account",
            )
        if str(existing_user.unit_id) != str(cp.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Guardian account belongs to another unit",
            )
        parent_user = existing_user
    else:
        temp_password = secrets.token_urlsafe(12)
        parent_user = User(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            email=norm_email,
            password_hash=hash_password(temp_password),
            full_name=payload.parent_name.strip(),
            role=Role.PARENT,
            is_active=True,
            must_change_password=True,
        )
        db.add(parent_user)
        db.flush()

    dup_link = (
        db.query(GuardianLink)
        .filter(
            GuardianLink.parent_user_id == parent_user.id,
            GuardianLink.cadet_id == cp.id,
        )
        .first()
    )
    if dup_link:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Guardian is already linked to this cadet",
        )

    link = GuardianLink(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        parent_user_id=parent_user.id,
        cadet_id=cp.id,
        relationship_label=payload.relationship_label,
        verified=True,
        linked_by_id=actor.id,
    )
    db.add(link)
    ensure_visibility_defaults(db, cp)
    record_audit(
        db,
        actor,
        "GUARDIAN_LINKED",
        "GuardianLink",
        link.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={
            "parent_user_id": parent_user.id,
            "cadet_id": cp.id,
            "relationship": link.relationship_label,
        },
    )
    db.commit()
    db.refresh(link)
    out = _link_dict(link)
    if temp_password is not None:
        out["temporary_password"] = temp_password
    return out


def toggle_guardian_link_verified(
    db: Session, actor: Any, link_id: str, verified: bool
) -> dict[str, Any]:
    if role_str(actor) not in {"CO", "ANO"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    link = db.query(GuardianLink).filter(GuardianLink.id == str(link_id)).first()
    if not link:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Guardian link not found"
        )
    if not link.cadet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_cadet_target_scope(actor, link.cadet)
    link.verified = verified
    record_audit(
        db,
        actor,
        "GUARDIAN_LINK_UPDATED",
        "GuardianLink",
        link.id,
        unit_id=link.unit_id,
        contingent_id=link.contingent_id,
        after_data={"verified": verified},
    )
    db.commit()
    db.refresh(link)
    return _link_dict(link)


def get_visibility_matrix(
    db: Session, actor: Any, cadet_id: str
) -> dict[str, Any]:
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")

    r = role_str(actor)
    if r == "PARENT":
        require_verified_guardian_link(db, actor, cp.id)
    elif str(cp.user_id) == str(actor.id):
        pass
    elif r in {"CO", "ANO"}:
        enforce_cadet_target_scope(actor, cp)
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    by_sec = ensure_visibility_defaults(db, cp)
    adult = is_adult_cadet(cp)
    items = []
    for sec in VISIBILITY_SECTIONS:
        row = by_sec[sec]
        eff_level = _clamp_level(row.level, row.ceiling)
        items.append(
            {
                "section": sec,
                "level": row.level,
                "ceiling": row.ceiling,
                "effective_level": eff_level,
                "sensitive": sec in SENSITIVE_SECTIONS,
                "parent_locked": adult or sec in SENSITIVE_SECTIONS,
            }
        )
    return {
        "cadet_id": cp.id,
        "cadet_name": cp.user.full_name if cp.user else "Cadet",
        "is_adult": adult,
        "date_of_birth": cp.date_of_birth.isoformat() if cp.date_of_birth else None,
        "sections": items,
    }


def update_visibility_setting(
    db: Session, actor: Any, cadet_id: str, payload: VisibilityUpdateRequest
) -> dict[str, Any]:
    sec = payload.section.strip().upper()
    if sec not in VISIBILITY_SECTIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported section '{sec}'",
        )
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")

    r = role_str(actor)
    adult = is_adult_cadet(cp)
    is_self = str(cp.user_id) == str(actor.id)

    if r == "PARENT":
        require_verified_guardian_link(db, actor, cp.id)
        if adult:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cadet is 18+ and exclusively controls their guardian visibility settings",
            )
        if sec in SENSITIVE_SECTIONS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Sensitive welfare/discipline sharing cannot be altered by guardians",
            )
    elif is_self:
        pass
    elif r in {"CO", "ANO"}:
        enforce_cadet_target_scope(actor, cp)
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")

    by_sec = ensure_visibility_defaults(db, cp)
    row = by_sec[sec]
    prev = {"level": row.level, "ceiling": row.ceiling}

    if payload.ceiling is not None:
        if r not in {"CO", "ANO"} and not is_self:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Guardians cannot modify visibility ceilings",
            )
        if is_self and r not in {"CO", "ANO"}:
            # Cadet cannot override officer rules beyond self ownership
            row.ceiling = payload.ceiling
        else:
            row.ceiling = payload.ceiling

    # For adult 18+ cadet, even CO/ANO cannot unilaterally expand level past what cadet set
    if adult and r in {"CO", "ANO"} and not is_self:
        row.level = _clamp_level(row.level, row.ceiling)
    else:
        row.level = _clamp_level(payload.level, row.ceiling)

    row.updated_by_id = actor.id
    record_audit(
        db,
        actor,
        "VISIBILITY_UPDATED",
        "VisibilitySetting",
        row.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        before_data=prev,
        after_data={"section": sec, "level": row.level, "ceiling": row.ceiling},
    )
    db.commit()
    return get_visibility_matrix(db, actor, cp.id)


def list_consents_for_parent(db: Session, parent_user: User) -> list[dict[str, Any]]:
    linked_ids = [
        gl.cadet_id
        for gl in db.query(GuardianLink)
        .filter(GuardianLink.parent_user_id == parent_user.id, GuardianLink.verified.is_(True))
        .all()
    ]
    if not linked_ids:
        return []
    rows = (
        db.query(ConsentRecord)
        .filter(
            ConsentRecord.parent_user_id == parent_user.id,
            ConsentRecord.cadet_id.in_(linked_ids),
        )
        .order_by(ConsentRecord.created_at.desc())
        .all()
    )
    return [_consent_dict(c) for c in rows]


def request_guardian_consent(
    db: Session, actor: Any, payload: ConsentRequestCreate
) -> list[dict[str, Any]]:
    if role_str(actor) not in {"CO", "ANO"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    cp = db.query(CadetProfile).filter(CadetProfile.id == str(payload.cadet_id)).first()
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    enforce_cadet_target_scope(actor, cp)

    links = (
        db.query(GuardianLink)
        .filter(GuardianLink.cadet_id == cp.id, GuardianLink.verified.is_(True))
        .all()
    )
    if not links:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No verified guardian linked for this cadet",
        )

    created = []
    for link in links:
        c = ConsentRecord(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            cadet_id=cp.id,
            parent_user_id=link.parent_user_id,
            consent_type=payload.consent_type,
            title=payload.title.strip(),
            details=payload.details.strip() if payload.details else None,
            deadline=payload.deadline,
            status="PENDING",
            requested_by_id=actor.id,
        )
        db.add(c)
        db.flush()
        record_audit(
            db,
            actor,
            "CONSENT_REQUESTED",
            "ConsentRecord",
            c.id,
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            after_data={"cadet_id": cp.id, "title": c.title},
        )
        created.append(c)
    db.commit()
    for c in created:
        db.refresh(c)
    return [_consent_dict(c) for c in created]


def respond_to_consent(
    db: Session, parent_user: User, consent_id: str, payload: ConsentRespondRequest
) -> dict[str, Any]:
    c = db.query(ConsentRecord).filter(ConsentRecord.id == str(consent_id)).first()
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Consent not found")
    if str(c.parent_user_id) != str(parent_user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Consent belongs to another guardian",
        )
    require_verified_guardian_link(db, parent_user, c.cadet_id)
    if c.status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Consent already responded ({c.status})",
        )

    c.status = payload.decision
    c.response_notes = payload.response_notes.strip() if payload.response_notes else None
    c.responded_at = datetime.now(timezone.utc)

    # Sync waiting minor CampApplication if linked
    linked_camp_app = (
        db.query(CampApplication)
        .filter(
            CampApplication.consent_id == c.id,
            CampApplication.status == "PENDING_CONSENT",
        )
        .first()
    )
    if linked_camp_app:
        if payload.decision == "APPROVED":
            linked_camp_app.status = "APPLIED"
        else:
            linked_camp_app.status = "REJECTED"
            linked_camp_app.decision_notes = "Guardian declined consent"

    record_audit(
        db,
        parent_user,
        f"CONSENT_{payload.decision}",
        "ConsentRecord",
        c.id,
        unit_id=c.unit_id,
        contingent_id=c.contingent_id,
        after_data={"status": c.status, "cadet_id": c.cadet_id},
    )
    db.commit()
    db.refresh(c)
    return _consent_dict(c)


def get_parent_dashboard_context(db: Session, parent_user: User) -> dict[str, Any]:
    links = (
        db.query(GuardianLink)
        .filter(
            GuardianLink.parent_user_id == parent_user.id,
            GuardianLink.verified.is_(True),
        )
        .order_by(GuardianLink.created_at.asc())
        .all()
    )
    children = []
    for gl in links:
        cp = gl.cadet
        if not cp:
            continue
        vis = ensure_visibility_defaults(db, cp)
        att_eff = _clamp_level(vis["ATTENDANCE"].level, vis["ATTENDANCE"].ceiling)
        rank_eff = _clamp_level(vis["RANK"].level, vis["RANK"].ceiling)
        att_summary = "Hidden by Cadet"
        if att_eff != "HIDDEN":
            rows = db.query(AttendanceRecord).filter(AttendanceRecord.cadet_id == cp.id).all()
            tot = len(rows)
            pres = sum(
                1
                for r in rows
                if r.status
                in (AttendanceStatus.PRESENT, AttendanceStatus.LATE, AttendanceStatus.EXCUSED)
            )
            att_summary = (
                f"{round((pres / tot) * 100, 1)}% ({pres}/{tot})" if tot else "No parades"
            )
        unit_obj = db.query(Unit).filter(Unit.id == cp.unit_id).first() if cp.unit_id else None
        children.append(
            {
                "cadet_id": cp.id,
                "full_name": cp.user.full_name if cp.user else "Cadet",
                "cadet_no": cp.cadet_no,
                "relationship_label": gl.relationship_label,
                "is_adult": is_adult_cadet(cp),
                "rank": cp.rank.value if rank_eff != "HIDDEN" and cp.rank else "Hidden",
                "attendance_summary": att_summary,
                "unit_name": unit_obj.name if unit_obj else "NCC Unit",
            }
        )
    consents = list_consents_for_parent(db, parent_user)
    pending_consents = [c for c in consents if c["status"] == "PENDING"]
    return {
        "children": children,
        "consents": consents,
        "pending_consents": pending_consents,
    }


def get_parent_child_view(
    db: Session, parent_user: User, cadet_id: str
) -> dict[str, Any]:
    link = require_verified_guardian_link(db, parent_user, cadet_id)
    cp = link.cadet
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")

    by_sec = ensure_visibility_defaults(db, cp)
    sections: dict[str, dict[str, Any]] = {}
    for sec in VISIBILITY_SECTIONS:
        eff = _clamp_level(by_sec[sec].level, by_sec[sec].ceiling)
        sections[sec] = {"level": eff, "summary": None, "records": []}

    # 1. ATTENDANCE
    att_lvl = sections["ATTENDANCE"]["level"]
    if att_lvl != "HIDDEN":
        att_rows = (
            db.query(AttendanceRecord)
            .filter(AttendanceRecord.cadet_id == cp.id)
            .order_by(AttendanceRecord.created_at.desc())
            .all()
        )
        tot = len(att_rows)
        pres = sum(
            1
            for r in att_rows
            if r.status
            in (AttendanceStatus.PRESENT, AttendanceStatus.LATE, AttendanceStatus.EXCUSED)
        )
        pct = round((pres / tot) * 100, 1) if tot else 0.0
        sections["ATTENDANCE"]["summary"] = f"{pct}% ({pres}/{tot} parades attended)"
        if att_lvl == "FULL":
            sections["ATTENDANCE"]["records"] = [
                {
                    "status": r.status.value if hasattr(r.status, "value") else str(r.status),
                    "remarks": r.remarks or "",
                    "date": r.created_at.strftime("%Y-%m-%d") if r.created_at else "",
                }
                for r in att_rows[:15]
            ]

    # 2. LEAVE
    if sections["LEAVE"]["level"] != "HIDDEN":
        leaves = (
            db.query(LeaveRequest)
            .filter(LeaveRequest.cadet_id == cp.id)
            .order_by(LeaveRequest.created_at.desc())
            .all()
        )
        sections["LEAVE"]["summary"] = f"{len(leaves)} leave request(s) filed"
        if sections["LEAVE"]["level"] == "FULL":
            sections["LEAVE"]["records"] = [
                {
                    "from_date": lv.from_date.isoformat(),
                    "to_date": lv.to_date.isoformat(),
                    "status": lv.status.value if hasattr(lv.status, "value") else str(lv.status),
                }
                for lv in leaves[:10]
            ]

    # 3. ACADEMICS
    if sections["ACADEMICS"]["level"] != "HIDDEN":
        acads = (
            db.query(AcademicRecord)
            .filter(AcademicRecord.cadet_id == cp.id)
            .order_by(AcademicRecord.academic_year.desc(), AcademicRecord.semester.desc())
            .all()
        )
        ex_res = db.query(ExamResult).filter(ExamResult.cadet_id == cp.id).all()
        latest_cgpa = acads[0].cgpa if acads else None
        sections["ACADEMICS"]["summary"] = (
            f"Latest CGPA: {latest_cgpa:.2f} | Exam results: {len(ex_res)}"
            if latest_cgpa is not None
            else f"{len(ex_res)} exam result(s)"
        )
        if sections["ACADEMICS"]["level"] == "FULL":
            sections["ACADEMICS"]["records"] = [
                {
                    "semester": f"Sem {a.semester} ({a.academic_year})",
                    "standing": a.standing,
                    "cgpa": a.cgpa,
                }
                for a in acads
            ]

    # 4. TRAINING
    if sections["TRAINING"]["level"] != "HIDDEN":
        tps = (
            db.query(TrainingParticipation)
            .filter(TrainingParticipation.cadet_id == cp.id)
            .order_by(TrainingParticipation.created_at.desc())
            .all()
        )
        att_tp = sum(1 for t in tps if t.attended)
        sections["TRAINING"]["summary"] = f"{att_tp}/{len(tps)} session(s) attended"
        if sections["TRAINING"]["level"] == "FULL":
            sections["TRAINING"]["records"] = [
                {
                    "title": t.session.title if t.session else "Training",
                    "attended": t.attended,
                    "score": t.assessment_score,
                }
                for t in tps[:10]
            ]

    # 5. CAMPS
    if sections["CAMPS"]["level"] != "HIDDEN":
        camps = (
            db.query(CampApplication)
            .filter(CampApplication.cadet_id == cp.id)
            .order_by(CampApplication.created_at.desc())
            .all()
        )
        sections["CAMPS"]["summary"] = f"{len(camps)} camp application(s)"
        if sections["CAMPS"]["level"] == "FULL":
            sections["CAMPS"]["records"] = [
                {
                    "camp": ca.camp.title if ca.camp else "Camp",
                    "status": ca.status,
                }
                for ca in camps[:10]
            ]

    # 6. ACHIEVEMENTS
    if sections["ACHIEVEMENTS"]["level"] != "HIDDEN":
        achs = (
            db.query(Achievement)
            .filter(Achievement.cadet_id == cp.id)
            .order_by(Achievement.awarded_date.desc())
            .all()
        )
        certs = db.query(Certificate).filter(Certificate.cadet_id == cp.id).all()
        sections["ACHIEVEMENTS"]["summary"] = (
            f"{len(achs)} achievement(s), {len(certs)} certificate(s)"
        )
        if sections["ACHIEVEMENTS"]["level"] == "FULL":
            sections["ACHIEVEMENTS"]["records"] = [
                {"title": a.title, "level": a.level, "date": a.awarded_date.isoformat()}
                for a in achs[:10]
            ]

    # 7. RANK
    if sections["RANK"]["level"] != "HIDDEN":
        rhist = (
            db.query(RankHistory)
            .filter(RankHistory.cadet_id == cp.id)
            .order_by(RankHistory.created_at.desc())
            .all()
        )
        cur = cp.rank.value if cp.rank else "CADET"
        sections["RANK"]["summary"] = f"Current rank: {cur}"
        if sections["RANK"]["level"] == "FULL":
            sections["RANK"]["records"] = [
                {
                    "from_rank": rh.from_rank.value if rh.from_rank else "NONE",
                    "to_rank": rh.to_rank.value if rh.to_rank else "CADET",
                    "reason": rh.reason or "Updated",
                }
                for rh in rhist[:10]
            ]

    # 8. DISCIPLINE (sensitive)
    if sections["DISCIPLINE"]["level"] != "HIDDEN":
        discs = (
            db.query(DisciplineRecord)
            .filter(DisciplineRecord.cadet_id == cp.id)
            .order_by(DisciplineRecord.incident_date.desc())
            .all()
        )
        sections["DISCIPLINE"]["summary"] = f"{len(discs)} conduct entry(ies)"
        if sections["DISCIPLINE"]["level"] == "FULL":
            sections["DISCIPLINE"]["records"] = [
                {
                    "type": d.record_type,
                    "date": d.incident_date.isoformat(),
                    "resolved": d.resolved,
                }
                for d in discs[:10]
            ]

    # 9. WELFARE (sensitive)
    if sections["WELFARE"]["level"] != "HIDDEN":
        wels = (
            db.query(WelfareRequest)
            .filter(WelfareRequest.cadet_id == cp.id)
            .order_by(WelfareRequest.created_at.desc())
            .all()
        )
        sections["WELFARE"]["summary"] = f"{len(wels)} support ticket(s)"
        if sections["WELFARE"]["level"] == "FULL":
            sections["WELFARE"]["records"] = [
                {"kind": w.kind, "status": w.status} for w in wels[:10]
            ]

    return {
        "cadet": {
            "id": cp.id,
            "full_name": cp.user.full_name if cp.user else "Cadet",
            "cadet_no": cp.cadet_no,
            "is_adult": is_adult_cadet(cp),
            "relationship_label": link.relationship_label,
        },
        "sections": sections,
    }


def get_parent_notifications(db: Session, parent_user: User) -> list[dict[str, Any]]:
    links = (
        db.query(GuardianLink)
        .filter(GuardianLink.parent_user_id == parent_user.id, GuardianLink.verified.is_(True))
        .all()
    )
    items: list[dict[str, Any]] = []
    for gl in links:
        cp = gl.cadet
        if not cp:
            continue
        vis = ensure_visibility_defaults(db, cp)
        consents = (
            db.query(ConsentRecord)
            .filter(
                ConsentRecord.parent_user_id == parent_user.id,
                ConsentRecord.cadet_id == cp.id,
            )
            .order_by(ConsentRecord.created_at.desc())
            .limit(10)
            .all()
        )
        for c in consents:
            items.append(
                {
                    "kind": "CONSENT",
                    "title": c.title,
                    "cadet_name": cp.user.full_name if cp.user else cp.cadet_no,
                    "status": c.status,
                    "timestamp": c.created_at.isoformat() if c.created_at else "",
                }
            )
        if _clamp_level(vis["ACHIEVEMENTS"].level, vis["ACHIEVEMENTS"].ceiling) != "HIDDEN":
            for a in (
                db.query(Achievement)
                .filter(Achievement.cadet_id == cp.id)
                .order_by(Achievement.created_at.desc())
                .limit(5)
                .all()
            ):
                items.append(
                    {
                        "kind": "ACHIEVEMENT",
                        "title": a.title,
                        "cadet_name": cp.user.full_name if cp.user else cp.cadet_no,
                        "status": a.level,
                        "timestamp": a.awarded_date.isoformat(),
                    }
                )
    items.sort(key=lambda x: x["timestamp"], reverse=True)
    return items


def get_cadet_privacy_context(db: Session, user: User) -> dict[str, Any]:
    cp = require_cadet_profile(db, user)
    matrix = get_visibility_matrix(db, user, cp.id)
    links = (
        db.query(GuardianLink)
        .filter(GuardianLink.cadet_id == cp.id)
        .order_by(GuardianLink.created_at.desc())
        .all()
    )
    matrix["guardians"] = [_link_dict(gl) for gl in links]
    return matrix
