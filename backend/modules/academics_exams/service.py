"""Service logic for Academics, NCC Certificate Exams, and Certificates."""

from __future__ import annotations

from datetime import date
from typing import Any

from database.base import new_uuid
from database.models import (
    AcademicRecord,
    Certificate,
    ExamRegistration,
    ExamResult,
    User,
)
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from modules.academics_exams.schemas import (
    AcademicRecordRequest,
    CertificateIssueRequest,
    ExamRegisterRequest,
    ExamResultRequest,
)
from modules.expansion_common import (
    enforce_cadet_target_scope,
    enforce_contingent_or_unit_write,
    record_audit,
    require_cadet_profile,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.org.service import _resolve_cadet_profile


def _compute_standing(cgpa: float, attendance_pct: float, backlogs: int) -> str:
    if cgpa < 5.5 or backlogs >= 2 or attendance_pct < 65.0:
        return "AT_RISK"
    if cgpa < 7.0 or backlogs >= 1 or attendance_pct < 75.0:
        return "WATCH"
    return "GOOD"


def _compute_exam_grade(marks: float) -> tuple[str, bool]:
    if marks >= 75:
        return "A", True
    if marks >= 60:
        return "B", True
    if marks >= 50:
        return "C", True
    return "F", False


def get_cadet_academics(db: Session, actor: User, cadet_id: str) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_cadet_target_scope(actor, cp)
    records = (
        db.query(AcademicRecord)
        .filter(AcademicRecord.cadet_id == cp.id)
        .order_by(AcademicRecord.academic_year.asc(), AcademicRecord.semester.asc())
        .all()
    )
    items = [
        {
            "id": r.id,
            "semester": r.semester,
            "academic_year": r.academic_year,
            "cgpa": round(r.cgpa, 2),
            "attendance_pct": round(r.attendance_pct, 1),
            "backlogs": r.backlogs,
            "standing": r.standing,
            "remarks": r.remarks or "",
        }
        for r in records
    ]
    latest = items[-1] if items else None
    chart = {
        "type": "line",
        "labels": [f"{r['semester']} ({r['academic_year']})" for r in items] or ["No Records"],
        "datasets": [
            {
                "label": "CGPA",
                "data": [r["cgpa"] for r in items] or [0],
            }
        ],
    }
    return {
        "cadet": {
            "id": cp.id,
            "full_name": cp.user.full_name if cp.user else "Cadet",
            "cadet_no": cp.cadet_no,
            "rank": cp.rank.value if hasattr(cp.rank, "value") else str(cp.rank),
        },
        "records": items,
        "latest": latest,
        "chart_config": chart,
        "can_edit": role_str(actor) in {"ANO", "CO"},
    }


def upsert_academic_record(
    db: Session, actor: User, data: AcademicRecordRequest
) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, data.cadet_id)
    enforce_contingent_or_unit_write(actor, cp.unit_id, cp.contingent_id)
    standing = _compute_standing(data.cgpa, data.attendance_pct, data.backlogs)
    existing = (
        db.query(AcademicRecord)
        .filter(
            AcademicRecord.cadet_id == cp.id,
            AcademicRecord.semester == data.semester.strip(),
            AcademicRecord.academic_year == data.academic_year.strip(),
        )
        .first()
    )
    if existing:
        existing.cgpa = data.cgpa
        existing.attendance_pct = data.attendance_pct
        existing.backlogs = data.backlogs
        existing.standing = standing
        existing.remarks = data.remarks
        existing.recorded_by_id = actor.id
        rec = existing
    else:
        rec = AcademicRecord(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            cadet_id=cp.id,
            semester=data.semester.strip(),
            academic_year=data.academic_year.strip(),
            cgpa=data.cgpa,
            attendance_pct=data.attendance_pct,
            backlogs=data.backlogs,
            standing=standing,
            remarks=data.remarks,
            recorded_by_id=actor.id,
        )
    db.add(rec)
    db.flush()
    record_audit(
        db,
        actor,
        "ACADEMIC_RECORDED",
        "AcademicRecord",
        rec.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"cgpa": rec.cgpa, "standing": rec.standing},
    )
    db.commit()
    return {"id": rec.id, "cadet_id": cp.id, "cgpa": rec.cgpa, "standing": rec.standing}


def list_exams_overview(db: Session, actor: User) -> dict[str, Any]:
    scoped_ids = [cp.id for cp in scoped_cadet_profiles_query(db, actor).all()]
    if not scoped_ids:
        return {"registrations": [], "results": []}
    regs = (
        db.query(ExamRegistration)
        .filter(ExamRegistration.cadet_id.in_(scoped_ids))
        .order_by(ExamRegistration.created_at.desc())
        .all()
    )
    results = (
        db.query(ExamResult)
        .filter(ExamResult.cadet_id.in_(scoped_ids))
        .order_by(ExamResult.created_at.desc())
        .all()
    )
    return {
        "registrations": [
            {
                "id": r.id,
                "cadet_id": r.cadet_id,
                "cadet_name": r.cadet.user.full_name if r.cadet and r.cadet.user else "Cadet",
                "cadet_no": r.cadet.cadet_no if r.cadet else "",
                "exam_level": r.exam_level.value
                if hasattr(r.exam_level, "value")
                else str(r.exam_level),
                "exam_year": r.exam_year,
                "status": r.status,
            }
            for r in regs
        ],
        "results": [
            {
                "id": res.id,
                "cadet_id": res.cadet_id,
                "cadet_name": res.cadet.user.full_name if res.cadet and res.cadet.user else "Cadet",
                "cadet_no": res.cadet.cadet_no if res.cadet else "",
                "exam_level": res.exam_level.value
                if hasattr(res.exam_level, "value")
                else str(res.exam_level),
                "exam_year": res.exam_year,
                "marks": res.marks,
                "grade": res.grade,
                "passed": res.passed,
                "remarks": res.remarks or "",
            }
            for res in results
        ],
    }


def register_for_exam(db: Session, actor: User, data: ExamRegisterRequest) -> dict[str, Any]:
    r = role_str(actor)
    if data.cadet_id and r in {"ANO", "CO"}:
        cp = _resolve_cadet_profile(db, data.cadet_id)
        enforce_contingent_or_unit_write(actor, cp.unit_id, cp.contingent_id)
    elif data.cadet_id:
        cp = _resolve_cadet_profile(db, data.cadet_id)
        if str(cp.user_id) != str(actor.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only ANO or CO can register other cadets for exams",
            )
    else:
        cp = require_cadet_profile(db, actor)

    existing = (
        db.query(ExamRegistration)
        .filter(
            ExamRegistration.cadet_id == cp.id,
            ExamRegistration.exam_level == data.exam_level,
            ExamRegistration.exam_year == data.exam_year,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cadet already registered for this certificate level and year",
        )
    reg = ExamRegistration(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        cadet_id=cp.id,
        exam_level=data.exam_level,
        exam_year=data.exam_year,
        status="ADMITTED" if r in {"ANO", "CO"} else "REGISTERED",
        registered_by_id=actor.id,
    )
    db.add(reg)
    db.flush()
    record_audit(
        db,
        actor,
        "EXAM_REGISTERED",
        "ExamRegistration",
        reg.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"exam_level": data.exam_level.value, "exam_year": data.exam_year},
    )
    db.commit()
    return {
        "id": reg.id,
        "cadet_id": cp.id,
        "exam_level": data.exam_level.value,
        "exam_year": reg.exam_year,
        "status": reg.status,
    }


def record_exam_result(db: Session, actor: User, data: ExamResultRequest) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, data.cadet_id)
    enforce_contingent_or_unit_write(actor, cp.unit_id, cp.contingent_id)
    grade, passed = _compute_exam_grade(data.marks)
    reg = (
        db.query(ExamRegistration)
        .filter(
            ExamRegistration.cadet_id == cp.id,
            ExamRegistration.exam_level == data.exam_level,
            ExamRegistration.exam_year == data.exam_year,
        )
        .first()
    )
    existing = (
        db.query(ExamResult)
        .filter(
            ExamResult.cadet_id == cp.id,
            ExamResult.exam_level == data.exam_level,
            ExamResult.exam_year == data.exam_year,
        )
        .first()
    )
    if existing:
        existing.marks = data.marks
        existing.grade = grade
        existing.passed = passed
        existing.remarks = data.remarks
        existing.recorded_by_id = actor.id
        res = existing
    else:
        res = ExamResult(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            registration_id=reg.id if reg else None,
            cadet_id=cp.id,
            exam_level=data.exam_level,
            exam_year=data.exam_year,
            marks=data.marks,
            grade=grade,
            passed=passed,
            remarks=data.remarks,
            recorded_by_id=actor.id,
        )
    db.add(res)
    db.flush()

    cert_no = None
    cert_id = None
    if passed and data.issue_certificate:
        lvl = data.exam_level.value
        candidate_no = f"NCC-{lvl}-{data.exam_year}-{cp.id[:8].upper()}"
        cert = (
            db.query(Certificate).filter(Certificate.certificate_no == candidate_no).first()
        )
        if not cert:
            cert = Certificate(
                id=new_uuid(),
                unit_id=cp.unit_id,
                contingent_id=cp.contingent_id,
                cadet_id=cp.id,
                cert_type="EXAM_CERT",
                title=f"NCC '{lvl}' Certificate ({data.exam_year})",
                certificate_no=candidate_no,
                issued_date=date.today(),
                issuer="Directorate / Unit HQ",
                level=lvl,
                issued_by_id=actor.id,
            )
            db.add(cert)
            db.flush()
        cert_no = candidate_no
        cert_id = cert.id

    record_audit(
        db,
        actor,
        "EXAM_RESULT_RECORDED",
        "ExamResult",
        res.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"marks": res.marks, "grade": res.grade, "passed": res.passed},
    )
    db.commit()
    return {
        "id": res.id,
        "cadet_id": cp.id,
        "exam_level": data.exam_level.value,
        "marks": res.marks,
        "grade": res.grade,
        "passed": res.passed,
        "certificate_no": cert_no,
        "certificate_id": cert_id,
    }


def list_certificates(db: Session, actor: User) -> list[dict[str, Any]]:
    scoped_ids = [cp.id for cp in scoped_cadet_profiles_query(db, actor).all()]
    if not scoped_ids:
        return []
    certs = (
        db.query(Certificate)
        .filter(Certificate.cadet_id.in_(scoped_ids))
        .order_by(Certificate.issued_date.desc())
        .all()
    )
    return [
        {
            "id": c.id,
            "cadet_id": c.cadet_id,
            "cadet_name": c.cadet.user.full_name if c.cadet and c.cadet.user else "Cadet",
            "cadet_no": c.cadet.cadet_no if c.cadet else "",
            "cert_type": c.cert_type,
            "title": c.title,
            "certificate_no": c.certificate_no,
            "issued_date": c.issued_date.isoformat(),
            "issuer": c.issuer,
            "level": c.level or "",
        }
        for c in certs
    ]


def get_certificate_detail(db: Session, actor: User, cert_id: str) -> dict[str, Any]:
    cert = db.query(Certificate).filter(Certificate.id == str(cert_id)).first()
    if not cert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Certificate not found")
    enforce_cadet_target_scope(actor, cert.cadet)
    return {
        "id": cert.id,
        "cadet_id": cert.cadet_id,
        "cadet_name": cert.cadet.user.full_name if cert.cadet and cert.cadet.user else "Cadet",
        "cadet_no": cert.cadet.cadet_no if cert.cadet else "",
        "cadet_rank": (
            cert.cadet.rank.value if cert.cadet and hasattr(cert.cadet.rank, "value") else "CADET"
        ),
        "cert_type": cert.cert_type,
        "title": cert.title,
        "certificate_no": cert.certificate_no,
        "issued_date": cert.issued_date.isoformat(),
        "issuer": cert.issuer,
        "level": cert.level or "",
    }


def issue_certificate(db: Session, actor: User, data: CertificateIssueRequest) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, data.cadet_id)
    enforce_contingent_or_unit_write(actor, cp.unit_id, cp.contingent_id)
    cert_no = f"CERT-{new_uuid()[:8].upper()}"
    cert = Certificate(
        id=new_uuid(),
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        cadet_id=cp.id,
        cert_type=data.cert_type.strip().upper(),
        title=data.title.strip(),
        certificate_no=cert_no,
        issued_date=data.issued_date or date.today(),
        issuer=data.issuer.strip(),
        level=data.level,
        issued_by_id=actor.id,
    )
    db.add(cert)
    db.flush()
    record_audit(
        db,
        actor,
        "CERTIFICATE_ISSUED",
        "Certificate",
        cert.id,
        unit_id=cp.unit_id,
        contingent_id=cp.contingent_id,
        after_data={"certificate_no": cert_no, "title": cert.title},
    )
    db.commit()
    return {"id": cert.id, "certificate_no": cert.certificate_no, "title": cert.title}
