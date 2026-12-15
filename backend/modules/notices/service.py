"""Notices management service with scope isolation and audit logging."""

import uuid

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
from fastapi import HTTPException, status
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modules.notices.schemas import (
    NoticeCreateRequest,
    NoticeResponse,
    NoticeUpdateRequest,
)
from policy.permissions import (
    _get_assigned_scope_ids,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    resolve_company_scope,
    resolve_squad_scope,
)


def new_uuid() -> str:
    return str(uuid.uuid4())


def _get_user_squad_id(user: User) -> str | None:
    _, squad_id = _get_assigned_scope_ids(user)
    return squad_id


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
    user_role = user.role.value if hasattr(user.role, "value") else str(user.role)
    if user_role == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")

    contingent_id = user.contingent_id
    if not contingent_id and user.unit_id:
        cont = db.query(Contingent).filter(Contingent.unit_id == user.unit_id).first()
        if cont:
            contingent_id = cont.id

    if data.target_squad_id:
        target_scope_type = ScopeType.SQUAD
        squad = resolve_squad_scope(db, str(data.target_squad_id))
        enforce_scope(
            user,
            target_unit_id=squad.unit_id,
            target_contingent_id=squad.contingent_id,
            target_company_id=squad.company_id,
            target_squad_id=squad.id,
        )
        target_scope_id = squad.id
        contingent_id = squad.contingent_id
    elif data.target_scope_type:
        target_scope_type = (
            data.target_scope_type
            if isinstance(data.target_scope_type, ScopeType)
            else ScopeType(str(data.target_scope_type).upper())
        )
        if target_scope_type == ScopeType.BATTALION:
            if user_role == "JUO":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: JUO cannot publish battalion-wide notices",
                )
            if (
                data.target_scope_id
                and user.unit_id
                and str(data.target_scope_id) != str(user.unit_id)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Cannot target another unit",
                )
            target_scope_id = str(data.target_scope_id or user.unit_id)
        elif target_scope_type == ScopeType.CONTINGENT:
            if user_role == "JUO":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: JUO cannot publish contingent-wide notices",
                )
            if data.target_scope_id:
                cont = (
                    db.query(Contingent)
                    .filter(Contingent.id == str(data.target_scope_id))
                    .first()
                )
                if not cont:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="Contingent not found"
                    )
                enforce_scope(user, target_unit_id=cont.unit_id, target_contingent_id=cont.id)
                target_scope_id = cont.id
                contingent_id = cont.id
            else:
                target_scope_id = user.contingent_id or contingent_id or user.unit_id
        elif target_scope_type == ScopeType.COMPANY:
            if data.target_scope_id:
                comp = resolve_company_scope(db, str(data.target_scope_id))
                enforce_scope(
                    user,
                    target_unit_id=comp.unit_id,
                    target_contingent_id=comp.contingent_id,
                    target_company_id=comp.id,
                )
                target_scope_id = comp.id
                contingent_id = comp.contingent_id
            else:
                assigned_comp, _ = _get_assigned_scope_ids(user)
                if assigned_comp:
                    target_scope_id = assigned_comp
                    comp_obj = db.query(Company).filter(Company.id == assigned_comp).first()
                    if comp_obj and comp_obj.contingent_id:
                        contingent_id = comp_obj.contingent_id
                elif user_role == "JUO":
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Forbidden: JUO account has no assigned company.",
                    )
                else:
                    comp_q = db.query(Company).filter(Company.unit_id == user.unit_id)
                    if user_role == "ANO":
                        comp_q = comp_q.filter(Company.contingent_id == user.contingent_id)
                    comp = comp_q.first()
                    target_scope_id = comp.id if comp else user.unit_id
        elif target_scope_type == ScopeType.SQUAD:
            if data.target_scope_id:
                squad = resolve_squad_scope(db, str(data.target_scope_id))
                enforce_scope(
                    user,
                    target_unit_id=squad.unit_id,
                    target_contingent_id=squad.contingent_id,
                    target_company_id=squad.company_id,
                    target_squad_id=squad.id,
                )
                target_scope_id = squad.id
                contingent_id = squad.contingent_id
            else:
                _, assigned_squad = _get_assigned_scope_ids(user)
                target_scope_id = assigned_squad if assigned_squad else user.unit_id
        else:
            target_scope_id = str(data.target_scope_id or user.unit_id)
    else:
        if user_role == "JUO":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: JUO must specify a company or squad notice scope",
            )
        target_scope_type = ScopeType.BATTALION
        target_scope_id = user.unit_id

    body_text = data.content or data.body or ""
    is_pub = bool(data.is_public)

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


def visible_notices_query(
    db: Session,
    user: User,
    *,
    fail_closed_on_missing_scope: bool = True,
):
    """Build SQLAlchemy query for notices visible to ``user`` within their authorized scope."""
    query = db.query(Notice).filter(Notice.unit_id == user.unit_id)

    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_company, user_squad = _get_assigned_scope_ids(user)
    user_cp = getattr(user, "cadet_profile", None)
    user_contingent = user.contingent_id or (
        getattr(user_cp, "contingent_id", None) if user_cp else None
    )

    if user_role_val in ("Cadet", "CADET", "Leader", "CADET_LEADER"):
        conditions = [Notice.target_scope_type == ScopeType.BATTALION]
        if user_contingent:
            conditions.append(
                (Notice.target_scope_type == ScopeType.CONTINGENT)
                & (Notice.target_scope_id == user_contingent)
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
        if user_role_val in ("Leader", "CADET_LEADER"):
            conditions.append(Notice.author_id == user.id)
        return query.filter(or_(*conditions))

    if user_role_val == "JUO":
        if fail_closed_on_missing_scope:
            juo_company = require_juo_company(
                user, "Forbidden: JUO account has no assigned company."
            )
        elif not user_company:
            return query.filter(Notice.author_id == user.id)
        else:
            juo_company = user_company
        comp_obj = db.query(Company).filter(Company.id == juo_company).first()
        juo_contingent = (comp_obj.contingent_id if comp_obj else None) or user_contingent
        comp_squad_ids = [
            s[0] for s in db.query(Squad.id).filter(Squad.company_id == juo_company).all()
        ]
        conditions = [
            Notice.target_scope_type == ScopeType.BATTALION,
            Notice.author_id == user.id,
            (Notice.target_scope_type == ScopeType.COMPANY)
            & (Notice.target_scope_id == juo_company),
        ]
        if juo_contingent:
            conditions.append(
                (Notice.target_scope_type == ScopeType.CONTINGENT)
                & (Notice.target_scope_id == juo_contingent)
            )
        if comp_squad_ids:
            conditions.append(
                (Notice.target_scope_type == ScopeType.SQUAD)
                & (Notice.target_scope_id.in_(comp_squad_ids))
            )
        return query.filter(or_(*conditions))

    if user_role_val == "ANO":
        if fail_closed_on_missing_scope:
            require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        elif not user.contingent_id:
            return query.filter(False)
        return query.filter(
            or_(
                Notice.target_scope_type == ScopeType.BATTALION,
                Notice.contingent_id == user.contingent_id,
                Notice.author_id == user.id,
            )
        )

    if user_role_val == "PARENT":
        return query.filter(False)

    return query


def list_notices(
    db: Session,
    user: User,
) -> list[NoticeResponse]:
    """List notices visible to the user within their authorized scope."""
    notices = (
        visible_notices_query(db, user, fail_closed_on_missing_scope=True)
        .order_by(Notice.created_at.desc())
        .all()
    )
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
    user_company, user_squad = _get_assigned_scope_ids(user)
    user_cp = getattr(user, "cadet_profile", None)
    user_contingent = user.contingent_id or (
        getattr(user_cp, "contingent_id", None) if user_cp else None
    )

    if user_role_val in ("Cadet", "CADET", "Leader", "CADET_LEADER"):
        if notice.author_id != user.id:
            if notice.target_scope_type == ScopeType.SQUAD and (
                not user_squad or str(notice.target_scope_id) != str(user_squad)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Notice is targeted to another squad",
                )
            if notice.target_scope_type == ScopeType.COMPANY and (
                not user_company or str(notice.target_scope_id) != str(user_company)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Notice is targeted to another company",
                )
            if notice.target_scope_type == ScopeType.CONTINGENT and (
                not user_contingent or str(notice.target_scope_id) != str(user_contingent)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Notice is targeted to another contingent",
                )
    elif user_role_val == "JUO":
        juo_company = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        if notice.author_id != user.id and notice.target_scope_type != ScopeType.BATTALION:
            if notice.target_scope_type == ScopeType.COMPANY and (
                str(notice.target_scope_id) != str(juo_company)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Notice belongs to another company",
                )
            if notice.target_scope_type == ScopeType.SQUAD:
                sq = resolve_squad_scope(db, str(notice.target_scope_id))
                if str(sq.company_id) != str(juo_company):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Forbidden: Notice belongs to another company",
                    )
            if notice.target_scope_type == ScopeType.CONTINGENT:
                comp_obj = db.query(Company).filter(Company.id == juo_company).first()
                juo_contingent = (comp_obj.contingent_id if comp_obj else None) or user_contingent
                if not juo_contingent or str(notice.target_scope_id) != str(juo_contingent):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Forbidden: Notice belongs to another contingent",
                    )
    elif user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        if (
            notice.target_scope_type != ScopeType.BATTALION
            and notice.contingent_id
            and str(notice.contingent_id) != str(user.contingent_id)
            and notice.author_id != user.id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Notice belongs to another contingent",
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
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        if (
            notice.target_scope_type == ScopeType.BATTALION
            and notice.author_id != user.id
        ) or (
            notice.target_scope_type != ScopeType.BATTALION
            and (
                not notice.contingent_id
                or str(notice.contingent_id) != str(user.contingent_id)
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Cannot edit notices outside your assigned contingent",
            )
    elif user_role_val == "JUO":
        juo_company = require_juo_company(user, "Forbidden: JUO account has no assigned company.")
        if notice.author_id != user.id:
            if notice.target_scope_type == ScopeType.SQUAD:
                sq = resolve_squad_scope(db, str(notice.target_scope_id))
                if str(sq.company_id) != str(juo_company):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Forbidden: Cannot edit notices outside your assigned company",
                    )
            elif notice.target_scope_type == ScopeType.COMPANY:
                if str(notice.target_scope_id) != str(juo_company):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Forbidden: Cannot edit notices outside your assigned company",
                    )
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Forbidden: Cannot edit notices outside your assigned company",
                )

    prev_state = {"title": notice.title, "is_public": notice.is_public}

    if data.title is not None:
        notice.title = data.title
    if data.content is not None or data.body is not None:
        new_body = data.content if data.content is not None else data.body
        if not new_body or len(str(new_body).strip()) < 5:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Notice content must be at least 5 characters",
            )
        notice.body = str(new_body)
    if data.target_squad_id is not None:
        squad = resolve_squad_scope(db, str(data.target_squad_id))
        enforce_scope(
            user,
            target_unit_id=squad.unit_id,
            target_contingent_id=squad.contingent_id,
            target_company_id=squad.company_id,
            target_squad_id=squad.id,
        )
        notice.target_scope_type = ScopeType.SQUAD
        notice.target_scope_id = squad.id
        notice.contingent_id = squad.contingent_id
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
    user_role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    if user_role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        if (
            notice.target_scope_type == ScopeType.BATTALION
            and notice.author_id != user.id
        ) or (
            notice.target_scope_type != ScopeType.BATTALION
            and (
                not notice.contingent_id
                or str(notice.contingent_id) != str(user.contingent_id)
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: Cannot delete notices outside your assigned contingent",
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
        try:
            db.commit()
        except IntegrityError:
            db.rollback()

    from modules.org.service import get_bell_counts

    bell = get_bell_counts(db, user)
    return {"notice_id": notice.id, "read": True, "unread_count": bell["unread_notices"]}
