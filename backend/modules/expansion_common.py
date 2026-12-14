"""Shared RBAC, audit, age/privacy, request parsing, and rendering helpers for expansion modules."""

from __future__ import annotations

from datetime import date
from typing import Any, TypeVar

from database.base import new_uuid
from database.models import AuditLog, CadetProfile, User
from fastapi import HTTPException, Request, Response, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from policy.permissions import (
    _get_assigned_scope_ids,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_squad_scope,
)

SchemaT = TypeVar("SchemaT", bound=BaseModel)


def role_str(user: User) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request", "").lower() == "true"


def wants_html(request: Request) -> bool:
    accept = request.headers.get("accept", "").lower()
    return is_htmx(request) or "text/html" in accept


def require_page_auth(
    request: Request,
    db: Session,
    allowed_roles: set[str] | None = None,
) -> tuple[User | None, Response | None]:
    from frontend_routes import _require_auth_or_redirect

    return _require_auth_or_redirect(request, db, allowed_roles)


def render_page(
    request: Request,
    template_name: str,
    db: Session,
    user: User | None,
    *,
    extra: dict[str, Any] | None = None,
    status_code: int = 200,
) -> Response:
    from frontend_routes import _render_page

    return _render_page(request, template_name, db, user, extra=extra, status_code=status_code)


async def parse_request_schema(
    request: Request,
    schema_cls: type[SchemaT],
    form_coerce: dict[str, Any] | None = None,
) -> SchemaT:
    """Parse JSON or HTML/HTMX form data into ``schema_cls`` raising 422 on validation errors."""
    ct = request.headers.get("content-type", "").lower()
    try:
        if "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct:
            raw = dict(await request.form())
            raw.pop("csrf_token", None)
            cleaned: dict[str, Any] = {}
            coercers = form_coerce or {}
            for k, v in raw.items():
                if isinstance(v, str):
                    s = v.strip()
                    cleaned[k] = coercers[k](s) if k in coercers else (s if s != "" else None)
                else:
                    cleaned[k] = v
            return schema_cls.model_validate(cleaned)
        body = await request.json()
        return schema_cls.model_validate(body)
    except (ValidationError, ValueError) as exc:
        detail = exc.errors() if isinstance(exc, ValidationError) else str(exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=detail,
        ) from exc


def htmx_or_json_redirect(
    request: Request, redirect_url: str, payload: Any, status_code: int = 200
) -> Any:
    if is_htmx(request):
        return Response(status_code=200, headers={"HX-Redirect": redirect_url})
    return payload


def record_audit(
    db: Session,
    actor: User,
    action: str,
    entity_type: str,
    entity_id: str,
    *,
    unit_id: str | None = None,
    contingent_id: str | None = None,
    before_data: dict[str, Any] | None = None,
    after_data: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=str(unit_id or actor.unit_id),
            contingent_id=contingent_id,
            actor_id=actor.id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before_data=before_data,
            after_data=after_data,
            reason=reason,
        )
    )


def require_cadet_profile(db: Session, user: User) -> CadetProfile:
    """Resolve authoritative CadetProfile for current cadet/senior-cadet actor."""
    if role_str(user) in {"CO", "ANO", "PARENT"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only cadets and cadet rank-holders may perform cadet self-actions",
        )
    cp = db.query(CadetProfile).filter(CadetProfile.user_id == user.id).first()
    if not cp or not cp.squad_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cadet profile with squad assignment is required",
        )
    resolve_squad_scope(db, cp.squad_id)
    return cp


def enforce_cadet_target_scope(actor: User, cp: CadetProfile) -> None:
    """Enforce caller authorization over a target CadetProfile (denying PARENT/unassigned)."""
    r = role_str(actor)
    if r == "PARENT":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Guardian accounts must use the Parent Portal",
        )
    if r == "ANO":
        require_ano_contingent(actor)
    elif r == "JUO":
        require_juo_company(actor)
    elif r in {"CADET_LEADER", "Leader"}:
        require_leader_squad(actor)

    enforce_scope(
        actor,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
        target_cadet_id=cp.user_id,
    )


def enforce_contingent_or_unit_write(
    actor: User, target_unit_id: str, target_contingent_id: str | None
) -> None:
    """Verify CO (unit-wide) or assigned ANO (own contingent only) can manage a unit item."""
    r = role_str(actor)
    if r not in {"CO", "ANO"} or not actor.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only CO or assigned ANO may perform this action",
        )
    if str(actor.unit_id) != str(target_unit_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Resource belongs to another unit",
        )
    if r == "ANO":
        ano_cont = require_ano_contingent(actor)
        if not target_contingent_id or str(target_contingent_id) != str(ano_cont):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: ANO cannot modify unit-wide or other contingent resources",
            )


def scoped_cadet_profiles_query(db: Session, actor: User):
    """Return active CadetProfile query restricted to actor's organizational scope."""
    r = role_str(actor)
    q = (
        db.query(CadetProfile)
        .join(User, CadetProfile.user_id == User.id)
        .filter(CadetProfile.unit_id == actor.unit_id, User.is_active.is_(True))
    )
    if r == "CADET":
        return q.filter(CadetProfile.user_id == actor.id)
    if r in {"CADET_LEADER", "Leader"}:
        sq = require_leader_squad(actor)
        return q.filter(CadetProfile.squad_id == sq)
    if r == "JUO":
        comp = require_juo_company(actor)
        return q.filter(CadetProfile.company_id == comp)
    if r == "ANO":
        cont = require_ano_contingent(actor)
        return q.filter(CadetProfile.contingent_id == cont)
    if r == "CO":
        return q
    return q.filter(False)


def apply_unit_or_contingent_read_filter(query, model_cls, actor: User):
    """Filter a unit/contingent-nullable resource (Camp/Event/Service/Inventory) by caller scope."""
    r = role_str(actor)
    if not actor.unit_id or r == "PARENT":
        return query.filter(False)
    query = query.filter(model_cls.unit_id == actor.unit_id)
    if r == "CO":
        return query
    if r == "ANO":
        ano_cont = require_ano_contingent(actor)
        return query.filter(
            model_cls.contingent_id.is_(None) | (model_cls.contingent_id == ano_cont)
        )
    cp_cont = actor.contingent_id
    if not cp_cont:
        _, _ = _get_assigned_scope_ids(actor)
    if cp_cont:
        return query.filter(
            model_cls.contingent_id.is_(None) | (model_cls.contingent_id == cp_cont)
        )
    return query.filter(model_cls.contingent_id.is_(None))


def is_adult_cadet(cp: CadetProfile, today: date | None = None) -> bool:
    """Return True when cadet is 18+ years old based on stored date_of_birth."""
    dob = getattr(cp, "date_of_birth", None)
    if not dob:
        return False
    ref = today or date.today()
    try:
        eighteenth = date(dob.year + 18, dob.month, dob.day)
    except ValueError:
        eighteenth = date(dob.year + 18, 2, 28)
    return ref >= eighteenth
