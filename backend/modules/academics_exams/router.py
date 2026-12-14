"""FastAPI Router for Academics, NCC Certificate Exams, and Certificates."""

from __future__ import annotations

from datetime import date

from database.models import Role, User
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import require_roles
from modules.academics_exams.schemas import (
    AcademicRecordRequest,
    CertificateIssueRequest,
    ExamRegisterRequest,
    ExamResultRequest,
)
from modules.academics_exams.service import (
    get_cadet_academics,
    get_certificate_detail,
    issue_certificate,
    list_certificates,
    list_exams_overview,
    record_exam_result,
    register_for_exam,
    upsert_academic_record,
)
from modules.expansion_common import (
    htmx_or_json_redirect,
    parse_request_schema,
    render_page,
    require_page_auth,
    role_str,
    scoped_cadet_profiles_query,
)

router = APIRouter(tags=["Academics & Exams"])


@router.get("/academics", response_class=HTMLResponse)
def academics_index_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    cadets = scoped_cadet_profiles_query(db, user).all()
    if role_str(user) == "CADET" and cadets:
        return RedirectResponse(url=f"/cadets/{cadets[0].id}/academics", status_code=302)
    rows = [
        {
            "id": cp.id,
            "cadet_no": cp.cadet_no,
            "full_name": cp.user.full_name if cp.user else "Cadet",
            "squad": cp.squad.name if cp.squad else "",
        }
        for cp in cadets
    ]
    return render_page(
        request,
        "cadets/academics.html",
        db,
        user,
        extra={
            "roster_selector": rows,
            "cadet": None,
            "records": [],
            "latest": None,
            "chart_config": {
                "type": "line",
                "labels": ["Select Cadet"],
                "datasets": [{"label": "CGPA", "data": [0]}],
            },
            "can_edit": role_str(user) in {"ANO", "CO"},
        },
    )


@router.get("/cadets/{cadet_id}/academics", response_class=HTMLResponse)
def cadet_academics_page(request: Request, cadet_id: str, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    ctx = get_cadet_academics(db, user, cadet_id)
    ctx["roster_selector"] = []
    return render_page(request, "cadets/academics.html", db, user, extra=ctx)


@router.get("/exams", response_class=HTMLResponse)
def exams_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    r = role_str(user)
    overview = list_exams_overview(db, user)
    cadets = (
        [
            {"id": cp.id, "label": f"{cp.user.full_name} ({cp.cadet_no})"}
            for cp in scoped_cadet_profiles_query(db, user).all()
            if cp.user
        ]
        if r in {"ANO", "CO"}
        else []
    )
    return render_page(
        request,
        "exams/index.html",
        db,
        user,
        extra={
            **overview,
            "cadets": cadets,
            "can_manage": r in {"ANO", "CO"},
            "can_register": r in {"CADET", "CADET_LEADER", "JUO"},
        },
    )


@router.get("/certificates", response_class=HTMLResponse)
def certificates_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    r = role_str(user)
    certs = list_certificates(db, user)
    cadets = (
        [
            {"id": cp.id, "label": f"{cp.user.full_name} ({cp.cadet_no})"}
            for cp in scoped_cadet_profiles_query(db, user).all()
            if cp.user
        ]
        if r in {"ANO", "CO"}
        else []
    )
    return render_page(
        request,
        "certificates/index.html",
        db,
        user,
        extra={"certificates": certs, "cadets": cadets, "can_manage": r in {"ANO", "CO"}},
    )


@router.get("/certificates/{cert_id}", response_class=HTMLResponse)
def certificate_detail_page(request: Request, cert_id: str, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    cert = get_certificate_detail(db, user, cert_id)
    return render_page(request, "certificates/detail.html", db, user, extra={"cert": cert})


@router.post("/api/academics", status_code=status.HTTP_201_CREATED)
async def api_record_academics(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        AcademicRecordRequest,
        form_coerce={
            "cgpa": float,
            "attendance_pct": lambda v: float(v or 75.0),
            "backlogs": lambda v: int(v or 0),
        },
    )
    rec = upsert_academic_record(db, current_user, payload)
    return htmx_or_json_redirect(request, f"/cadets/{rec['cadet_id']}/academics", rec)


@router.post("/api/exams/register", status_code=status.HTTP_201_CREATED)
async def api_register_exam(
    request: Request,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        ExamRegisterRequest,
        form_coerce={"exam_year": lambda v: int(v or 2026)},
    )
    reg = register_for_exam(db, current_user, payload)
    return htmx_or_json_redirect(request, "/exams", reg)


@router.post("/api/exams/results", status_code=status.HTTP_201_CREATED)
async def api_record_exam_result(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        ExamResultRequest,
        form_coerce={
            "exam_year": lambda v: int(v or 2026),
            "marks": float,
            "issue_certificate": lambda v: str(v).lower() in {"1", "true", "yes", "on"},
        },
    )
    res = record_exam_result(db, current_user, payload)
    return htmx_or_json_redirect(request, "/exams", res)


@router.post("/api/certificates", status_code=status.HTTP_201_CREATED)
async def api_issue_certificate(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        CertificateIssueRequest,
        form_coerce={"issued_date": lambda v: date.fromisoformat(v) if v else None},
    )
    cert = issue_certificate(db, current_user, payload)
    return htmx_or_json_redirect(request, "/certificates", cert)
