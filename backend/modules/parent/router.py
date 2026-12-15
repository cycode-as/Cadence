"""FastAPI Router for Parent / Guardian Portal, Consent, & Cadet Privacy Controls."""

from __future__ import annotations

from database.models import Role, User
from fastapi import APIRouter, Depends, HTTPException, Request, status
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
from modules.parent.schemas import (
    ConsentRequestCreate,
    ConsentRespondRequest,
    GuardianProvisionRequest,
    VisibilityUpdateRequest,
)
from modules.parent.service import (
    get_cadet_privacy_context,
    get_parent_child_view,
    get_parent_dashboard_context,
    get_parent_notifications,
    get_visibility_matrix,
    list_consents_for_parent,
    list_guardian_links_admin,
    provision_guardian_link,
    request_guardian_consent,
    respond_to_consent,
    toggle_guardian_link_verified,
    update_visibility_setting,
)

router = APIRouter(tags=["Parent Portal & Privacy"])


@router.get("/parent", response_class=HTMLResponse)
def parent_dashboard_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"PARENT"})
    if err:
        return err
    ctx = get_parent_dashboard_context(db, user)
    return render_page(request, "parent/dashboard.html", db, user, extra=ctx)


@router.get("/parent/child/{cadet_id}", response_class=HTMLResponse)
def parent_child_page(cadet_id: str, request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"PARENT"})
    if err:
        return err
    ctx = get_parent_child_view(db, user, cadet_id)
    return render_page(request, "parent/child.html", db, user, extra=ctx)


@router.get("/parent/child/{cadet_id}/sharing", response_class=HTMLResponse)
def parent_sharing_page(cadet_id: str, request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"PARENT", "CO", "ANO"})
    if err:
        return err
    ctx = get_visibility_matrix(db, user, cadet_id)
    return render_page(
        request,
        "parent/sharing.html",
        db,
        user,
        extra={
            "matrix": ctx,
            "is_parent": role_str(user) == "PARENT",
        },
    )


@router.get("/parent/consents", response_class=HTMLResponse)
def parent_consents_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"PARENT"})
    if err:
        return err
    return render_page(
        request,
        "parent/consents.html",
        db,
        user,
        extra={"consents": list_consents_for_parent(db, user)},
    )


@router.get("/parent/notifications", response_class=HTMLResponse)
def parent_notifications_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"PARENT"})
    if err:
        return err
    return render_page(
        request,
        "parent/notifications.html",
        db,
        user,
        extra={"notifications": get_parent_notifications(db, user)},
    )


@router.get("/me/privacy", response_class=HTMLResponse)
def cadet_privacy_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"CADET", "CADET_LEADER", "JUO"})
    if err:
        return err
    ctx = get_cadet_privacy_context(db, user)
    return render_page(request, "cadets/privacy.html", db, user, extra={"matrix": ctx})


@router.get("/admin/guardians", response_class=HTMLResponse)
def admin_guardians_page(request: Request, db: Session = Depends(get_db)):
    user, err = require_page_auth(request, db, {"CO", "ANO"})
    if err:
        return err
    cadets = scoped_cadet_profiles_query(db, user).all()
    links = list_guardian_links_admin(db, user)
    return render_page(
        request,
        "admin/guardians.html",
        db,
        user,
        extra={"cadets": cadets, "links": links},
    )


# ---------------------------------------------------------------------------
# API / HTMX Endpoints
# ---------------------------------------------------------------------------


@router.get("/api/admin/guardians")
def api_list_guardians(
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    return list_guardian_links_admin(db, current_user)


@router.post("/api/admin/guardians", status_code=status.HTTP_201_CREATED)
async def api_create_guardian(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, GuardianProvisionRequest)
    created = provision_guardian_link(db, current_user, payload)
    if request.headers.get("HX-Request") == "true":
        return HTMLResponse(
            content=(
                '<div class="alert alert-success text-sm mb-3">'
                f"Guardian linked: <strong>{created['parent_email']}</strong>"
                + (
                    f" &middot; Temporary Password: <code>{created['temporary_password']}</code>"
                    if created.get("temporary_password")
                    else " (existing guardian account linked)"
                )
                + "</div>"
            ),
            status_code=status.HTTP_201_CREATED,
        )
    return created


@router.post("/api/admin/guardians/{link_id}/verify")
def api_verify_guardian(
    link_id: str,
    verified: bool = True,
    request: Request = None,  # type: ignore[assignment]
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    updated = toggle_guardian_link_verified(db, current_user, link_id, verified)
    return htmx_or_json_redirect(request, "/admin/guardians", updated)


@router.get("/api/visibility/{cadet_id}")
def api_get_visibility(
    cadet_id: str,
    current_user: User = Depends(
        require_roles(
            Role.PARENT, Role.CADET, Role.CADET_LEADER, Role.JUO, Role.ANO, Role.CO
        )
    ),
    db: Session = Depends(get_db),
):
    return get_visibility_matrix(db, current_user, cadet_id)


@router.post("/api/visibility/{cadet_id}")
async def api_update_visibility(
    cadet_id: str,
    request: Request,
    current_user: User = Depends(
        require_roles(
            Role.PARENT, Role.CADET, Role.CADET_LEADER, Role.JUO, Role.ANO, Role.CO
        )
    ),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, VisibilityUpdateRequest)
    updated = update_visibility_setting(db, current_user, cadet_id, payload)
    redirect_to = (
        f"/parent/child/{cadet_id}/sharing"
        if role_str(current_user) in {"PARENT", "ANO", "CO"}
        else "/me/privacy"
    )
    return htmx_or_json_redirect(request, redirect_to, updated)


@router.get("/api/parent/child/{cadet_id}")
def api_parent_child(
    cadet_id: str,
    current_user: User = Depends(require_roles(Role.PARENT)),
    db: Session = Depends(get_db),
):
    return get_parent_child_view(db, current_user, cadet_id)


@router.get("/api/parent/consents")
def api_parent_consents(
    current_user: User = Depends(require_roles(Role.PARENT)),
    db: Session = Depends(get_db),
):
    return list_consents_for_parent(db, current_user)


@router.post("/api/parent/consents/request", status_code=status.HTTP_201_CREATED)
async def api_request_consent(
    request: Request,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
):
    payload = await parse_request_schema(request, ConsentRequestCreate)
    created = request_guardian_consent(db, current_user, payload)
    return htmx_or_json_redirect(
        request, "/admin/guardians", {"consents": created}, status_code=201
    )


@router.post("/api/parent/consents/{consent_id}/respond")
async def api_respond_consent(
    consent_id: str,
    request: Request,
    current_user: User = Depends(require_roles(Role.PARENT)),
    db: Session = Depends(get_db),
):
    if role_str(current_user) != "PARENT":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    payload = await parse_request_schema(request, ConsentRespondRequest)
    updated = respond_to_consent(db, current_user, consent_id, payload)
    return htmx_or_json_redirect(request, "/parent/consents", updated)
