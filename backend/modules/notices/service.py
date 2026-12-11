"""Notices management service with scope isolation and audit logging."""

import uuid

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from database.base import utc_now
from database.models import (
    AuditLog,
    Company,
    Contingent,
    Notice,
    NoticeReceipt,
    ScopeType,
    Squad,
    User,
)
from modules.notices.schemas import (
    NoticeCreateRequest,
    NoticeResponse,
    NoticeUpdateRequest,
)


def new_uuid() -> str:
    return str(uuid.uuid4())


def _get_user_squad_id(user: User) -> str | None:
    if hasattr(user, "cadet_profile") and user.cadet_profile:
        return user.cadet_profile.squad_id
    return getattr(user, "squad_id", None)


def map_notice_response(notice: Notice) -> NoticeResponse:
    """Format Notice entity into NoticeResponse schema."""
    target_squad = notice.target_scope_id if notice.target_scope_type == ScopeType.SQUAD else None
    scope_type_val = (
        notice.target_scope_type.value
        if hasattr(notice.target_scope_type, "value")
        else str(notice.target_scope_type)
    )

    return NoticeResponse(
        id=notice.id,
        unit_id=notice.unit_id,
        target_squad_id=target_squad,
        target_scope_type=scope_type_val,
        target_scope_id=notice.target_scope_id,
        title=notice.title,
        content=notice.body,
        body=notice.body,
        author_id=notice.author_id,
        author_name=notice.author.full_name if notice.author else None,
        is_published=notice.is_public,
        is_public=notice.is_public,
        created_at=notice.created_at,
        updated_at=notice.updated_at,
    )


def create_notice(
    db: Session,
    user: User,
    data: NoticeCreateRequest,
) -> NoticeResponse:
    """Create a new notice targeted to unit or squad (CO, ANO, JUO)."""
    contingent_id = None
    if user.unit_id:
        cont = db.query(Contingent).filter(Contingent.unit_id == user.unit_id).first()
        if cont:
            contingent_id = cont.id

    if data.target_squad_id:
        target_scope_type = ScopeType.SQUAD
        target_scope_id = str(data.target_squad_id)
        squad = db.query(Squad).filter(Squad.id == target_scope_id).first()
        if squad:
            contingent_id = squad.contingent_id
    elif data.target_scope_type:
        target_scope_type = (
            data.target_scope_type
            if isinstance(data.target_scope_type, ScopeType)
            else ScopeType(str(data.target_scope_type).upper())
        )
        if data.target_scope_id:
            target_scope_id = str(data.target_scope_id)
        elif target_scope_type == ScopeType.BATTALION:
            target_scope_id = user.unit_id
        elif target_scope_type == ScopeType.CONTINGENT:
            target_scope_id = user.contingent_id or contingent_id or user.unit_id
        elif target_scope_type == ScopeType.COMPANY:
            cp = getattr(user, "cadet_profile", None)
            if cp and cp.company_id:
                target_scope_id = cp.company_id
            else:
                comp = db.query(Company).filter(Company.unit_id == user.unit_id).first()
                target_scope_id = comp.id if comp else user.unit_id
        elif target_scope_type == ScopeType.SQUAD:
            cp = getattr(user, "cadet_profile", None)
            target_scope_id = cp.squad_id if cp else user.unit_id
        else:
            target_scope_id = user.unit_id
    else:
        target_scope_type = ScopeType.BATTALION
        target_scope_id = user.unit_id

    body_text = data.content or data.body or ""
    is_pub = data.is_public if data.is_public is not None else data.is_published

    notice = Notice(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=contingent_id,
        author_id=user.id,
        title=data.title,
        body=body_text,
        target_scope_type=target_scope_type,
        target_scope_id=target_scope_id,
        is_public=is_pub,
    )
    db.add(notice)
    db.flush()

    audit = AuditLog(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=contingent_id,
        actor_id=user.id,
        action="NOTICE_CREATED",
        entity_type="Notice",
        entity_id=notice.id,
        before_data=None,
        after_data={
            "title": notice.title,
            "scope": target_scope_type.value,
            "target": target_scope_id,
            "is_public": is_pub,
        },
        reason=f"Notice '{notice.title}' published by {user.full_name}",
    )
    db.add(audit)
    db.commit()

    return map_notice_response(notice)


def list_notices(
    db: Session,
    user: User,
) -> list[NoticeResponse]:
    """List notices visible to the user within their authorized scope."""
    query = db.query(Notice).filter(Notice.unit_id == user.unit_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)
    user_cp = getattr(user, "cadet_profile", None)
    user_company = getattr(user_cp, "company_id", None) if user_cp else None

    if user_role_val in ("Cadet", "CADET", "Leader", "CADET_LEADER"):
        conditions = [Notice.target_scope_type == ScopeType.BATTALION]
        if user.contingent_id:
            conditions.append(
                (Notice.target_scope_type == ScopeType.CONTINGENT)
                & (Notice.target_scope_id == user.contingent_id)
            )
        if user_company:
            conditions.append(
                (Notice.target_scope_type == ScopeType.COMPANY)
                & (Notice.target_scope_id == user_company)
            )
        if user_squad:
            conditions.append(
                (Notice.target_scope_type == ScopeType.SQUAD)
                & (Notice.target_scope_id == user_squad)
            )
        from sqlalchemy import or_

        query = query.filter(or_(*conditions))

    notices = query.order_by(Notice.created_at.desc()).all()
    return [map_notice_response(n) for n in notices]


def get_notice(
    db: Session,
    user: User,
    notice_id: str,
) -> NoticeResponse:
    """Retrieve details of a notice if visible to user scope."""
    notice = db.query(Notice).filter(Notice.id == str(notice_id)).first()
    if not notice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notice not found",
        )

    if user.unit_id and notice.unit_id != user.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Notice belongs to another unit",
        )

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_squad = _get_user_squad_id(user)

    if user_role_val in ("Cadet", "CADET", "Leader", "CADET_LEADER"):
        if notice.target_scope_type == ScopeType.SQUAD and notice.target_scope_id != user_squad:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Notice is targeted to another squad",
            )

    return map_notice_response(notice)


def update_notice(
    db: Session,
    user: User,
    notice_id: str,
    data: NoticeUpdateRequest,
) -> NoticeResponse:
    """Update a notice (CO, ANO, JUO)."""
    notice = db.query(Notice).filter(Notice.id == str(notice_id)).first()
    if not notice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notice not found",
        )

    if user.unit_id and notice.unit_id != user.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Cannot edit notices outside your authorized scope",
        )

    prev_state = {"title": notice.title, "is_public": notice.is_public}

    if data.title is not None:
        notice.title = data.title
    if data.content is not None or data.body is not None:
        notice.body = data.content or data.body
    if data.target_squad_id is not None:
        notice.target_scope_type = ScopeType.SQUAD
        notice.target_scope_id = str(data.target_squad_id)
    if data.is_public is not None:
        notice.is_public = data.is_public
    elif data.is_published is not None:
        notice.is_public = data.is_published

    notice.updated_at = utc_now()
    db.add(notice)

    audit = AuditLog(
        id=new_uuid(),
        unit_id=notice.unit_id,
        contingent_id=notice.contingent_id,
        actor_id=user.id,
        action="NOTICE_UPDATED",
        entity_type="Notice",
        entity_id=notice.id,
        before_data=prev_state,
        after_data={"title": notice.title, "is_public": notice.is_public},
        reason=f"Notice '{notice.title}' updated by {user.full_name}",
    )
    db.add(audit)
    db.commit()

    return map_notice_response(notice)


def delete_notice(
    db: Session,
    user: User,
    notice_id: str,
) -> None:
    """Delete or archive a notice (CO, ANO)."""
    notice = db.query(Notice).filter(Notice.id == str(notice_id)).first()
    if not notice:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notice not found",
        )

    if user.unit_id and notice.unit_id != user.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Cannot delete notices outside your unit",
        )

    audit = AuditLog(
        id=new_uuid(),
        unit_id=notice.unit_id,
        contingent_id=notice.contingent_id,
        actor_id=user.id,
        action="NOTICE_DELETED",
        entity_type="Notice",
        entity_id=notice.id,
        before_data={"title": notice.title},
        after_data=None,
        reason=f"Notice deleted by {user.full_name}",
    )
    db.add(audit)
    db.delete(notice)
    db.commit()


def mark_notice_read(db: Session, user: User, notice_id: str) -> dict[str, int | str | bool]:
    """Record a NoticeReceipt for the user and return updated unread_count."""
    notice = get_notice(db, user, notice_id)
    existing = (
        db.query(NoticeReceipt)
        .filter(NoticeReceipt.notice_id == notice.id, NoticeReceipt.user_id == user.id)
        .first()
    )
    if not existing:
        db.add(
            NoticeReceipt(
                id=new_uuid(),
                unit_id=notice.unit_id,
                contingent_id=user.contingent_id,
                notice_id=notice.id,
                user_id=user.id,
                read_at=utc_now(),
            )
        )
        db.commit()

    from modules.org.service import get_bell_counts

    bell = get_bell_counts(db, user)
    return {"notice_id": notice.id, "read": True, "unread_count": bell["unread_notices"]}
