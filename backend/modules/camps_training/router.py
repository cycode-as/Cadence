"""FastAPI Router for Camps & Training (HTML pages + API/HTMX write routes)."""

from __future__ import annotations

from datetime import date

from database.models import Role, User
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import get_current_user, require_roles
from modules.camps_training.schemas import (
    CampApplyRequest,
    CampCreateRequest,
    CampDecisionRequest,
    CampNominateRequest,
    TrainingParticipationRequest,
    TrainingSessionCreateRequest,
)
from modules.camps_training.service import (
    apply_for_camp,
    create_camp,
    create_training_session,
    decide_camp_application,
    get_camp_detail,
    list_camps,
    list_training_participations,
    list_training_sessions,
    nominate_cadet_for_camp,
    record_training_participation,
)
from modules.expansion_common import (
    htmx_or_json_redirect,
    parse_request_schema,
    render_page,
    require_page_auth,
    role_str,
    scoped_cadet_profiles_query,
)

router = APIRouter(tags=["Camps & Training"])


@router.get("/camps", response_class=HTMLResponse)
def camps_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    camps = list_camps(db, user)
    return render_page(
        request,
        "camps/index.html",
        db,
        user,
        extra={"camps": camps, "can_manage": role_str(user) in {"CO", "ANO"}},
    )


@router.get("/camps/{camp_id}", response_class=HTMLResponse)
def camp_detail_page(request: Request, camp_id: str, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    camp = get_camp_detail(db, user, camp_id)
    r = role_str(user)
    cadets = []
    if r in {"CO", "ANO"}:
        cadets = [
            {"id": cp.id, "label": f"{cp.user.full_name} ({cp.cadet_no})"}
            for cp in scoped_cadet_profiles_query(db, user).all()
            if cp.user
        ]
    return render_page(
        request,
        "camps/detail.html",
        db,
        user,
        extra={
            "camp": camp,
            "cadets": cadets,
            "can_manage": r in {"CO", "ANO"},
            "can_apply": r in {"CADET", "CADET_LEADER", "JUO"},
        },
    )


@router.get("/training", response_class=HTMLResponse)
def training_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    r = role_str(user)
    sessions = list_training_sessions(db, user)
    participations = list_training_participations(db, user)
    cadets = []
    if r in {"CO", "ANO", "JUO", "CADET_LEADER"}:
        cadets = [
            {"id": cp.id, "label": f"{cp.user.full_name} ({cp.cadet_no})"}
            for cp in scoped_cadet_profiles_query(db, user).all()
            if cp.user
        ]
    return render_page(
        request,
        "training/index.html",
        db,
        user,
        extra={
            "sessions": sessions,
            "participations": participations,
            "cadets": cadets,
            "can_manage": r in {"CO", "ANO", "JUO", "CADET_LEADER"},
        },
    )


@router.get("/api/camps")
def api_list_camps(
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_camps(db, current_user)


@router.post("/api/camps", status_code=status.HTTP_201_CREATED)
async def api_create_camp(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        CampCreateRequest,
        form_coerce={
            "capacity": lambda v: int(v or 50),
            "latitude": lambda v: float(v) if v else None,
            "longitude": lambda v: float(v) if v else None,
        },
    )
    created = create_camp(db, current_user, payload)
    return htmx_or_json_redirect(request, f"/camps/{created['id']}", created)


@router.post("/api/camps/{camp_id}/apply", status_code=status.HTTP_201_CREATED)
async def api_apply_camp(
    camp_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CADET, Role.CADET_LEADER, Role.JUO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, CampApplyRequest)
    app = apply_for_camp(db, current_user, camp_id, notes=payload.notes)
    return htmx_or_json_redirect(request, f"/camps/{camp_id}", app)


@router.post("/api/camps/{camp_id}/nominate", status_code=status.HTTP_201_CREATED)
async def api_nominate_camp(
    camp_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, CampNominateRequest)
    app = nominate_cadet_for_camp(db, current_user, camp_id, payload)
    return htmx_or_json_redirect(request, f"/camps/{camp_id}", app)


@router.post("/api/camps/applications/{app_id}/decide")
async def api_decide_camp(
    app_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, CampDecisionRequest)
    app = decide_camp_application(db, current_user, app_id, payload)
    return htmx_or_json_redirect(request, f"/camps/{app['camp_id']}", app)


@router.get("/api/training/sessions")
def api_list_training(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if role_str(current_user) == "PARENT":
        raise HTTPException(status_code=403, detail="Use Parent Portal")
    return list_training_sessions(db, current_user)


@router.post("/api/training/sessions", status_code=status.HTTP_201_CREATED)
async def api_create_training(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        TrainingSessionCreateRequest,
        form_coerce={"session_date": lambda v: date.fromisoformat(v)},
    )
    created = create_training_session(db, current_user, payload)
    return htmx_or_json_redirect(request, "/training", created)


@router.post(
    "/api/training/sessions/{session_id}/participation",
    status_code=status.HTTP_201_CREATED,
)
async def api_record_training_participation(
    session_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request,
        TrainingParticipationRequest,
        form_coerce={
            "attended": lambda v: str(v).lower() in {"1", "true", "yes", "on"},
            "assessment_score": lambda v: float(v) if v else None,
        },
    )
    rec = record_training_participation(db, current_user, session_id, payload)
    return htmx_or_json_redirect(request, "/training", rec)
