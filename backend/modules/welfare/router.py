"""FastAPI Router for Confidential Welfare, Grievances & Discipline Records."""

from __future__ import annotations

from database.models import Role, User
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import require_roles
from modules.expansion_common import (
    htmx_or_json_redirect,
    parse_request_schema,
    render_page,
    require_page_auth,
    role_str,
    scoped_cadet_profiles_query,
)
from modules.welfare.schemas import (
    DisciplineCreateRequest,
    DisciplineResolveRequest,
    WelfareAssignRequest,
    WelfareCreateRequest,
    WelfareResolveRequest,
)
from modules.welfare.service import (
    assign_welfare_request,
    create_discipline_record,
    create_welfare_request,
    list_discipline_records,
    list_welfare_requests,
    resolve_discipline_record,
    resolve_welfare_request,
)

router = APIRouter(tags=["Welfare & Discipline"])


@router.get("/welfare", response_class=HTMLResponse)
def welfare_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    requests_list = list_welfare_requests(db, user)
    r = role_str(user)
    officers: list[User] = []
    cadets = []
    if r in {"CO", "ANO"}:
        q = db.query(User).filter(
            User.unit_id == user.unit_id,
            User.is_active.is_(True),
            User.role.in_((Role.CO, Role.ANO, Role.JUO)),
        )
        if r == "ANO" and user.contingent_id:
            q = q.filter(
                (User.contingent_id == user.contingent_id) | (User.contingent_id.is_(None))
            )
        officers = q.order_by(User.full_name.asc()).all()
        cadets = scoped_cadet_profiles_query(db, user).all()
    return render_page(
        request,
        "welfare/index.html",
        db,
        user,
        extra={
            "welfare_requests": requests_list,
            "officers": officers,
            "cadets": cadets,
            "can_assign": r in {"CO", "ANO"},
            "can_submit": r in {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"},
        },
    )


@router.get("/discipline", response_class=HTMLResponse)
def discipline_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"CADET", "ANO", "CO"})
    if err:
        return err
    records = list_discipline_records(db, user)
    cadets = (
        scoped_cadet_profiles_query(db, user).all() if role_str(user) in {"CO", "ANO"} else []
    )
    return render_page(
        request,
        "discipline/index.html",
        db,
        user,
        extra={
            "records": records,
            "cadets": cadets,
            "can_manage": role_str(user) in {"CO", "ANO"},
        },
    )


@router.get("/api/welfare")
def api_list_welfare(
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_welfare_requests(db, current_user)


@router.post("/api/welfare", status_code=status.HTTP_201_CREATED)
async def api_create_welfare(
    request: Request,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, WelfareCreateRequest)
    created = create_welfare_request(db, current_user, payload)
    return htmx_or_json_redirect(request, "/welfare", created, status_code=201)


@router.post("/api/welfare/{req_id}/assign")
async def api_assign_welfare(
    req_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, WelfareAssignRequest)
    updated = assign_welfare_request(db, current_user, req_id, payload)
    return htmx_or_json_redirect(request, "/welfare", updated)


@router.post("/api/welfare/{req_id}/resolve")
async def api_resolve_welfare(
    req_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, WelfareResolveRequest)
    updated = resolve_welfare_request(db, current_user, req_id, payload)
    return htmx_or_json_redirect(request, "/welfare", updated)


@router.get("/api/discipline")
def api_list_discipline(
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.CADET)),
    db: Session = Depends(get_db),
):
    return list_discipline_records(db, current_user)


@router.post("/api/discipline", status_code=status.HTTP_201_CREATED)
async def api_create_discipline(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, DisciplineCreateRequest)
    created = create_discipline_record(db, current_user, payload)
    return htmx_or_json_redirect(request, "/discipline", created, status_code=201)


@router.post("/api/discipline/{rec_id}/resolve")
async def api_resolve_discipline(
    rec_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, DisciplineResolveRequest)
    updated = resolve_discipline_record(db, current_user, rec_id, payload)
    return htmx_or_json_redirect(request, "/discipline", updated)
