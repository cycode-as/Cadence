"""FastAPI Router for Events & Community Service."""

from __future__ import annotations

from database.models import Role, User
from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from core.database import get_db
from core.dependencies import require_roles
from modules.events_service.schemas import (
    EventAttendanceRequest,
    EventCreateRequest,
    ServiceActivityCreateRequest,
    ServiceLogRequest,
)
from modules.events_service.service import (
    create_event,
    create_service_activity,
    get_event_detail,
    get_service_detail,
    list_events,
    list_service_activities,
    log_service_hours,
    mark_event_attendance,
    register_for_event,
    verify_service_participation,
)
from modules.expansion_common import (
    htmx_or_json_redirect,
    parse_request_schema,
    render_page,
    require_page_auth,
    role_str,
    scoped_cadet_profiles_query,
)

router = APIRouter(tags=["Events & Community Service"])


@router.get("/events", response_class=HTMLResponse)
def events_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    return render_page(
        request,
        "events/index.html",
        db,
        user,
        extra={
            "events": list_events(db, user),
            "can_create": role_str(user) in {"CO", "ANO"},
        },
    )


@router.get("/events/{event_id}", response_class=HTMLResponse)
def event_detail_page(event_id: str, request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    ev = get_event_detail(db, user, event_id)
    cadets = scoped_cadet_profiles_query(db, user).all()
    return render_page(
        request,
        "events/detail.html",
        db,
        user,
        extra={
            "event": ev,
            "cadets": cadets,
            "can_register": role_str(user) in {"CADET", "CADET_LEADER", "JUO"},
            "can_mark": role_str(user) in {"CO", "ANO", "JUO", "CADET_LEADER"},
        },
    )


@router.get("/service", response_class=HTMLResponse)
def service_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    activities = list_service_activities(db, user)
    total_verified = round(sum(a["verified_hours"] for a in activities), 1)
    return render_page(
        request,
        "service/index.html",
        db,
        user,
        extra={
            "activities": activities,
            "total_verified_hours": total_verified,
            "can_create": role_str(user) in {"CO", "ANO"},
        },
    )


@router.get("/service/{activity_id}", response_class=HTMLResponse)
def service_detail_page(activity_id: str, request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(
        request, db, {"CADET", "CADET_LEADER", "JUO", "ANO", "CO"}
    )
    if err:
        return err
    act = get_service_detail(db, user, activity_id)
    cadets = scoped_cadet_profiles_query(db, user).all()
    return render_page(
        request,
        "service/detail.html",
        db,
        user,
        extra={
            "activity": act,
            "cadets": cadets,
            "is_officer": role_str(user) in {"CO", "ANO", "JUO", "CADET_LEADER"},
            "can_verify": role_str(user) in {"CO", "ANO", "JUO"},
            "can_self_log": role_str(user) in {"CADET", "CADET_LEADER", "JUO"},
        },
    )


@router.get("/api/events")
def api_list_events(
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_events(db, current_user)


@router.post("/api/events", status_code=status.HTTP_201_CREATED)
async def api_create_event(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, EventCreateRequest)
    created = create_event(db, current_user, payload)
    return htmx_or_json_redirect(request, "/events", created, status_code=201)


@router.post("/api/events/{event_id}/register", status_code=status.HTTP_201_CREATED)
def api_register_event(
    event_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CADET, Role.CADET_LEADER, Role.JUO)),
    db: Session = Depends(get_db),
):
    reg = register_for_event(db, current_user, event_id)
    return htmx_or_json_redirect(request, f"/events/{event_id}", reg, status_code=201)


@router.post("/api/events/{event_id}/attendance")
async def api_event_attendance(
    event_id: str,
    request: Request,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER)
    ),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, EventAttendanceRequest)
    rec = mark_event_attendance(db, current_user, event_id, payload)
    return htmx_or_json_redirect(request, f"/events/{event_id}", rec)


@router.get("/api/service")
def api_list_service(
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    return list_service_activities(db, current_user)


@router.post("/api/service", status_code=status.HTTP_201_CREATED)
async def api_create_service(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, ServiceActivityCreateRequest)
    created = create_service_activity(db, current_user, payload)
    return htmx_or_json_redirect(request, "/service", created, status_code=201)


@router.post("/api/service/{activity_id}/log", status_code=status.HTTP_201_CREATED)
async def api_log_service(
    activity_id: str,
    request: Request,
    current_user: User = Depends(
        require_roles(Role.CO, Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET)
    ),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(
        request, ServiceLogRequest, form_coerce={"hours": float}
    )
    rec = log_service_hours(db, current_user, activity_id, payload)
    return htmx_or_json_redirect(request, f"/service/{activity_id}", rec, status_code=201)


@router.post("/api/service/participations/{part_id}/verify")
def api_verify_service(
    part_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO, Role.JUO)),
    db: Session = Depends(get_db),
):
    rec = verify_service_participation(db, current_user, part_id)
    return htmx_or_json_redirect(request, f"/service/{rec['activity_id']}", rec)
