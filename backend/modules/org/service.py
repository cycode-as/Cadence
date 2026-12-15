"""Service layer for Org tree, Cadets/Roster, CSV import, Exam Resources, Audit, and Bell."""

from __future__ import annotations

import csv
import io
import secrets
from datetime import date, datetime
from typing import Any

from database.base import new_uuid, utc_now
from database.models import (
    AttendanceSheet,
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    ExamLevel,
    ExamResource,
    LeaveRequest,
    LeaveStatus,
    NoticeReceipt,
    Rank,
    RankHistory,
    Role,
    RoleAssignment,
    ScopeType,
    SheetStatus,
    Squad,
    Unit,
    User,
)
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.security import hash_password
from modules.org.schemas import (
    CadetCreateRequest,
    CadetMoveRequest,
    ExamResourceCreateRequest,
    ExamResourceUpdateRequest,
    OrgNodeCreateRequest,
    RankUpdateRequest,
    RoleUpdateRequest,
    UserCreateRequest,
)
from policy.permissions import (
    _get_assigned_scope_ids,
    enforce_scope,
    require_ano_contingent,
    require_juo_company,
    require_leader_squad,
    resolve_company_scope,
    resolve_squad_scope,
)


def _role_str(user: User) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def get_org_tree(db: Session, user: User) -> dict[str, Any]:
    """Return nested unit -> contingents -> companies -> squads tree scoped to the user."""
    role_val = _role_str(user)
    if role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
    unit = db.query(Unit).filter(Unit.id == user.unit_id).first() if user.unit_id else None
    if not unit:
        return {"unit": None, "contingents": []}

    cont_q = db.query(Contingent).filter(Contingent.unit_id == unit.id)
    if role_val == "ANO":
        cont_q = cont_q.filter(Contingent.id == user.contingent_id)
    contingents = cont_q.order_by(Contingent.name.asc()).all()

    tree_conts = []
    for cont in contingents:
        companies = (
            db.query(Company)
            .filter(Company.contingent_id == cont.id)
            .order_by(Company.name.asc())
            .all()
        )
        comp_nodes = []
        for comp in companies:
            squads = (
                db.query(Squad).filter(Squad.company_id == comp.id).order_by(Squad.name.asc()).all()
            )
            squad_nodes = []
            for sq in squads:
                cadets = (
                    db.query(CadetProfile)
                    .filter(CadetProfile.squad_id == sq.id)
                    .order_by(CadetProfile.cadet_no.asc())
                    .all()
                )
                squad_nodes.append(
                    {
                        "id": sq.id,
                        "name": sq.name,
                        "company_id": comp.id,
                        "contingent_id": cont.id,
                        "cadet_count": len(cadets),
                        "cadets": [
                            {
                                "id": cp.id,
                                "user_id": cp.user_id,
                                "cadet_no": cp.cadet_no,
                                "full_name": cp.user.full_name if cp.user else "Cadet",
                                "rank": cp.rank.value
                                if hasattr(cp.rank, "value")
                                else str(cp.rank),
                                "role": _role_str(cp.user) if cp.user else "CADET",
                            }
                            for cp in cadets
                        ],
                    }
                )
            comp_nodes.append(
                {
                    "id": comp.id,
                    "name": comp.name,
                    "contingent_id": cont.id,
                    "squads": squad_nodes,
                }
            )
        tree_conts.append(
            {
                "id": cont.id,
                "name": cont.name,
                "companies": comp_nodes,
            }
        )

    return {
        "unit": {"id": unit.id, "name": unit.name, "code": unit.code},
        "contingents": tree_conts,
    }


def create_org_node(
    db: Session,
    user: User,
    kind: str,
    payload: OrgNodeCreateRequest,
) -> dict[str, Any]:
    """Create a Contingent, Company, or Squad inside the user's authorized scope."""
    role_val = _role_str(user)
    if kind == "contingents":
        if role_val != "CO":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Commanding Officer (CO) can create contingents",
            )
        unit_id = payload.parent_id or user.unit_id
        if not unit_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unit ID required")
        enforce_scope(user, target_unit_id=unit_id)
        obj = Contingent(id=new_uuid(), unit_id=unit_id, name=payload.name.strip())
        db.add(obj)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An organizational entity with this name already exists",
            ) from exc
        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=unit_id,
                contingent_id=obj.id,
                actor_id=user.id,
                action="CONTINGENT_CREATED",
                entity_type="Contingent",
                entity_id=obj.id,
                after_data={"name": obj.name},
            )
        )
        db.commit()
        return {"id": obj.id, "name": obj.name, "unit_id": obj.unit_id}

    if kind == "companies":
        if _role_str(user) == "ANO":
            require_ano_contingent(
                user, "Forbidden: ANO account cannot create companies without a contingent."
            )
        contingent_id = payload.parent_id or user.contingent_id
        if not contingent_id:
            cont = db.query(Contingent).filter(Contingent.unit_id == user.unit_id).first()
            contingent_id = cont.id if cont else None
        cont = db.query(Contingent).filter(Contingent.id == contingent_id).first()
        if not cont:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Contingent not found"
            )
        enforce_scope(user, target_unit_id=cont.unit_id, target_contingent_id=cont.id)
        obj = Company(
            id=new_uuid(), unit_id=cont.unit_id, contingent_id=cont.id, name=payload.name.strip()
        )
        db.add(obj)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A company with this name already exists in this contingent",
            ) from exc
        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=cont.unit_id,
                contingent_id=cont.id,
                actor_id=user.id,
                action="COMPANY_CREATED",
                entity_type="Company",
                entity_id=obj.id,
                after_data={"name": obj.name, "contingent_id": cont.id},
            )
        )
        db.commit()
        return {"id": obj.id, "name": obj.name, "contingent_id": cont.id}

    if kind == "squads":
        if not payload.parent_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="parent_id (company_id) required"
            )
        comp = resolve_company_scope(db, payload.parent_id)
        enforce_scope(
            user,
            target_unit_id=comp.unit_id,
            target_contingent_id=comp.contingent_id,
            target_company_id=comp.id,
        )
        obj = Squad(
            id=new_uuid(),
            unit_id=comp.unit_id,
            contingent_id=comp.contingent_id,
            company_id=comp.id,
            name=payload.name.strip(),
        )
        db.add(obj)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A squad with this name already exists in this company",
            ) from exc
        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=comp.unit_id,
                contingent_id=comp.contingent_id,
                actor_id=user.id,
                action="SQUAD_CREATED",
                entity_type="Squad",
                entity_id=obj.id,
                after_data={"name": obj.name, "company_id": comp.id},
            )
        )
        db.commit()
        return {"id": obj.id, "name": obj.name, "company_id": comp.id}

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown org node type")


def _cadet_dict(cp: CadetProfile) -> dict[str, Any]:
    u = cp.user
    rank_val = cp.rank.value if hasattr(cp.rank, "value") else str(cp.rank)
    role_val = _role_str(u) if u else "CADET"
    return {
        "id": cp.id,
        "user_id": cp.user_id,
        "cadet_no": cp.cadet_no,
        "full_name": u.full_name if u else "Cadet",
        "email": u.email if u else "",
        "phone": u.phone if u else None,
        "rank": rank_val,
        "role": role_val,
        "division": cp.division,
        "squad_id": cp.squad_id,
        "squad": cp.squad.name if cp.squad else "",
        "company_id": cp.company_id,
        "company": cp.company.name if cp.company else "",
        "contingent_id": cp.contingent_id,
        "unit_id": cp.unit_id,
        "enrollment_date": cp.enrollment_date.isoformat() if cp.enrollment_date else None,
        "is_active": u.is_active if u else True,
    }


def list_cadets(
    db: Session,
    user: User,
    squad_id: str | None = None,
    company_id: str | None = None,
    rank: str | None = None,
    q: str | None = None,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    """List cadets visible to the current user's authorized scope."""
    role_val = _role_str(user)
    query = db.query(CadetProfile).join(User, CadetProfile.user_id == User.id)
    if not include_inactive:
        query = query.filter(User.is_active.is_(True))
    if user.unit_id:
        query = query.filter(CadetProfile.unit_id == user.unit_id)

    if role_val == "CADET":
        query = query.filter(CadetProfile.user_id == user.id)
    elif role_val == "CADET_LEADER":
        user_squad = require_leader_squad(
            user, "Forbidden: Leader account has no assigned squad."
        )
        query = query.filter(CadetProfile.squad_id == user_squad)
    elif role_val == "JUO":
        user_company = require_juo_company(
            user, "Forbidden: JUO account has no assigned company."
        )
        query = query.filter(CadetProfile.company_id == user_company)
    elif role_val == "ANO":
        require_ano_contingent(user, "Forbidden: ANO account has no assigned contingent.")
        query = query.filter(CadetProfile.contingent_id == user.contingent_id)

    if squad_id:
        query = query.filter(CadetProfile.squad_id == squad_id)
    if company_id:
        query = query.filter(CadetProfile.company_id == company_id)
    if rank:
        query = query.filter(CadetProfile.rank == rank)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter((User.full_name.ilike(like)) | (CadetProfile.cadet_no.ilike(like)))

    profiles = query.order_by(CadetProfile.cadet_no.asc()).all()
    return [_cadet_dict(cp) for cp in profiles]


def _resolve_cadet_profile(db: Session, cadet_id_or_user_id: str) -> CadetProfile:
    cp = (
        db.query(CadetProfile)
        .filter(
            (CadetProfile.id == str(cadet_id_or_user_id))
            | (CadetProfile.user_id == str(cadet_id_or_user_id))
        )
        .first()
    )
    if not cp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cadet not found")
    return cp


def get_cadet_detail(db: Session, user: User, cadet_id: str) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        user,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
        target_cadet_id=cp.user_id,
    )
    return _cadet_dict(cp)


def create_cadet(db: Session, actor: User, payload: CadetCreateRequest) -> dict[str, Any]:
    squad = resolve_squad_scope(db, payload.squad_id)

    enforce_scope(
        actor,
        target_unit_id=squad.unit_id,
        target_contingent_id=squad.contingent_id,
        target_company_id=squad.company_id,
        target_squad_id=squad.id,
    )

    clean_email = payload.email.strip().lower()
    if db.query(User).filter(User.email == clean_email).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )
    if db.query(CadetProfile).filter(CadetProfile.cadet_no == payload.cadet_no.strip()).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cadet number already exists",
        )

    temp_pw = secrets.token_urlsafe(12)
    new_user = User(
        id=new_uuid(),
        unit_id=squad.unit_id,
        contingent_id=squad.contingent_id,
        email=clean_email,
        full_name=payload.full_name.strip(),
        phone=payload.phone,
        password_hash=hash_password(temp_pw),
        role=Role.CADET,
        is_active=True,
        must_change_password=True,
        mfa_enabled=False,
    )
    db.add(new_user)
    db.flush()

    cp = CadetProfile(
        id=new_uuid(),
        unit_id=squad.unit_id,
        contingent_id=squad.contingent_id,
        company_id=squad.company_id,
        squad_id=squad.id,
        user_id=new_user.id,
        cadet_no=payload.cadet_no.strip(),
        rank=payload.rank,
        division=payload.division,
        enrollment_date=payload.enrollment_date,
        guardian_name=payload.guardian_name,
        guardian_phone=payload.guardian_phone,
    )
    db.add(cp)
    db.flush()
    db.add(
        RoleAssignment(
            id=new_uuid(),
            unit_id=squad.unit_id,
            contingent_id=squad.contingent_id,
            user_id=new_user.id,
            role=Role.CADET,
            scope_type=ScopeType.SELF,
            scope_id=new_user.id,
            assigned_by_id=actor.id,
            is_active=True,
        )
    )

    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=squad.unit_id,
            contingent_id=squad.contingent_id,
            actor_id=actor.id,
            action="CADET_CREATED",
            entity_type="CadetProfile",
            entity_id=cp.id,
            after_data={"cadet_no": cp.cadet_no, "email": new_user.email, "squad_id": squad.id},
        )
    )
    db.commit()
    db.refresh(cp)
    return _cadet_dict(cp)


CADET_RANK_ORDER = [
    Rank.CADET.value,
    Rank.LCPL.value,
    Rank.CPL.value,
    Rank.SGT.value,
    Rank.CQMS.value,
    Rank.CSM.value,
    Rank.JUO.value,
    Rank.SUO.value,
]


def get_cadet_rank_history(db: Session, actor: User, cadet_id: str) -> list[dict[str, Any]]:
    """Return scoped immutable RankHistory records for a cadet ordered newest-first."""
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        actor,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
        target_cadet_id=cp.user_id,
    )
    rows = (
        db.query(RankHistory)
        .filter(RankHistory.cadet_id == cp.id)
        .order_by(RankHistory.created_at.desc())
        .all()
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        from_val = (
            row.from_rank.value
            if row.from_rank and hasattr(row.from_rank, "value")
            else (str(row.from_rank) if row.from_rank else None)
        )
        to_val = row.to_rank.value if hasattr(row.to_rank, "value") else str(row.to_rank)
        action = "ASSIGNED"
        if from_val in CADET_RANK_ORDER and to_val in CADET_RANK_ORDER:
            if CADET_RANK_ORDER.index(to_val) > CADET_RANK_ORDER.index(from_val):
                action = "PROMOTED"
            elif CADET_RANK_ORDER.index(to_val) < CADET_RANK_ORDER.index(from_val):
                action = "DEMOTED"
        changed_by_name = (
            row.changed_by.full_name if getattr(row, "changed_by", None) else "Officer"
        )
        items.append(
            {
                "id": row.id,
                "from_rank": from_val,
                "to_rank": to_val,
                "action": action,
                "reason": row.reason or "Rank updated",
                "by_officer": changed_by_name,
                "date": row.created_at.isoformat() if row.created_at else "",
            }
        )
    return items


def update_cadet_rank(
    db: Session, actor: User, cadet_id: str, payload: RankUpdateRequest
) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        actor,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
    )
    prev_rank = cp.rank
    cp.rank = payload.rank
    db.add(cp)

    db.add(
        RankHistory(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            cadet_id=cp.id,
            from_rank=prev_rank,
            to_rank=payload.rank,
            changed_by_id=actor.id,
            reason=payload.reason,
        )
    )
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            actor_id=actor.id,
            action="CADET_RANK_CHANGED",
            entity_type="CadetProfile",
            entity_id=cp.id,
            before_data={
                "rank": prev_rank.value if hasattr(prev_rank, "value") else str(prev_rank)
            },
            after_data={"rank": payload.rank.value},
            reason=payload.reason,
        )
    )
    db.commit()
    db.refresh(cp)
    return _cadet_dict(cp)


def update_cadet_role(
    db: Session, actor: User, cadet_id: str, payload: RoleUpdateRequest
) -> dict[str, Any]:
    actor_role = _role_str(actor)
    if payload.role == Role.CO or (actor_role == "ANO" and payload.role == Role.ANO):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{actor_role}' cannot assign '{payload.role.value}'",
        )
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        actor,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
    )
    target_user = cp.user
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cadet profile is missing linked user account",
        )
    if actor_role == "ANO" and _role_str(target_user) in {"CO", "ANO"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="ANO cannot change the role of CO or peer ANO accounts",
        )

    scope_type_map = {
        Role.CADET: ScopeType.SELF,
        Role.CADET_LEADER: ScopeType.SQUAD,
        Role.JUO: ScopeType.COMPANY,
        Role.ANO: ScopeType.CONTINGENT,
        Role.CO: ScopeType.BATTALION,
    }
    default_scope_id = {
        Role.CADET: target_user.id,
        Role.CADET_LEADER: cp.squad_id,
        Role.JUO: cp.company_id,
        Role.ANO: cp.contingent_id,
        Role.CO: cp.unit_id,
    }[payload.role]
    chosen_scope_id = str(payload.scope_id or default_scope_id)

    assigned_contingent_id = cp.contingent_id
    if payload.role == Role.CADET:
        if payload.scope_id and str(payload.scope_id) != str(target_user.id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="CADET role scope_id must match the target user ID",
            )
    elif payload.role == Role.CADET_LEADER:
        sq = resolve_squad_scope(db, chosen_scope_id)
        if str(sq.unit_id) != str(cp.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Target squad belongs to a different unit",
            )
        enforce_scope(
            actor,
            target_unit_id=sq.unit_id,
            target_contingent_id=sq.contingent_id,
            target_company_id=sq.company_id,
            target_squad_id=sq.id,
        )
        cp.squad_id = sq.id
        cp.company_id = sq.company_id
        cp.contingent_id = sq.contingent_id
        assigned_contingent_id = sq.contingent_id
    elif payload.role == Role.JUO:
        comp = resolve_company_scope(db, chosen_scope_id)
        if str(comp.unit_id) != str(cp.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Target company belongs to a different unit",
            )
        enforce_scope(
            actor,
            target_unit_id=comp.unit_id,
            target_contingent_id=comp.contingent_id,
            target_company_id=comp.id,
        )
        if str(cp.company_id) != str(comp.id):
            fallback_sq = db.query(Squad).filter(Squad.company_id == comp.id).first()
            if fallback_sq:
                cp.company_id = comp.id
                cp.contingent_id = comp.contingent_id
                cp.squad_id = fallback_sq.id
        assigned_contingent_id = comp.contingent_id
    elif payload.role == Role.ANO:
        cont = db.query(Contingent).filter(Contingent.id == chosen_scope_id).first()
        if not cont:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Target contingent not found"
            )
        if str(cont.unit_id) != str(cp.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Target contingent belongs to a different unit",
            )
        enforce_scope(actor, target_unit_id=cont.unit_id, target_contingent_id=cont.id)
        assigned_contingent_id = cont.id
        if str(cp.contingent_id) != str(cont.id):
            fallback_sq = db.query(Squad).filter(Squad.contingent_id == cont.id).first()
            if fallback_sq:
                cp.contingent_id = cont.id
                cp.company_id = fallback_sq.company_id
                cp.squad_id = fallback_sq.id

    prev_role = _role_str(target_user)
    target_user.role = payload.role
    target_user.contingent_id = assigned_contingent_id
    db.add(target_user)
    db.add(cp)

    db.query(RoleAssignment).filter(
        RoleAssignment.user_id == target_user.id, RoleAssignment.is_active.is_(True)
    ).update({"is_active": False})
    db.add(
        RoleAssignment(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=assigned_contingent_id,
            user_id=target_user.id,
            role=payload.role,
            scope_type=scope_type_map[payload.role],
            scope_id=chosen_scope_id,
            assigned_by_id=actor.id,
            is_active=True,
        )
    )
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=assigned_contingent_id,
            actor_id=actor.id,
            action="CADET_ROLE_CHANGED",
            entity_type="User",
            entity_id=target_user.id,
            before_data={"role": prev_role},
            after_data={"role": payload.role.value, "scope_id": chosen_scope_id},
        )
    )
    db.commit()
    db.refresh(cp)
    return _cadet_dict(cp)


def move_cadet_squad(
    db: Session, actor: User, cadet_id: str, payload: CadetMoveRequest
) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, cadet_id)
    try:
        target_squad = resolve_squad_scope(db, payload.to_squad_id)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Target squad not found"
            ) from exc
        raise

    if str(target_squad.unit_id) != str(cp.unit_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot move cadet to a squad in another unit",
        )

    enforce_scope(
        actor,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
    )
    enforce_scope(
        actor,
        target_unit_id=target_squad.unit_id,
        target_contingent_id=target_squad.contingent_id,
        target_company_id=target_squad.company_id,
        target_squad_id=target_squad.id,
    )

    old_squad_id = cp.squad_id
    cp.squad_id = target_squad.id
    cp.company_id = target_squad.company_id
    cp.contingent_id = target_squad.contingent_id
    db.add(cp)
    if cp.user:
        cp.user.contingent_id = target_squad.contingent_id
        db.add(cp.user)
        active_assignments = (
            db.query(RoleAssignment)
            .filter(
                RoleAssignment.user_id == cp.user.id,
                RoleAssignment.is_active.is_(True),
            )
            .all()
        )
        for ra in active_assignments:
            st_val = ra.scope_type.value if hasattr(ra.scope_type, "value") else str(ra.scope_type)
            ra.contingent_id = target_squad.contingent_id
            if st_val == ScopeType.SQUAD.value:
                ra.scope_id = target_squad.id
            elif st_val == ScopeType.COMPANY.value:
                ra.scope_id = target_squad.company_id
            elif st_val == ScopeType.CONTINGENT.value:
                ra.scope_id = target_squad.contingent_id
            db.add(ra)

    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=target_squad.contingent_id,
            actor_id=actor.id,
            action="CADET_SQUAD_MOVED",
            entity_type="CadetProfile",
            entity_id=cp.id,
            before_data={"squad_id": old_squad_id},
            after_data={"squad_id": target_squad.id},
        )
    )
    db.commit()
    return {
        "success": True,
        "cadet_id": cp.id,
        "from_squad_id": old_squad_id,
        "to_squad_id": target_squad.id,
    }


def import_cadets_csv(db: Session, actor: User, raw_csv: bytes) -> dict[str, Any]:
    """Parse and import cadet rows from CSV per docs/CONTRACTS.md."""
    text = raw_csv.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    imported = 0
    failed = 0
    errors: list[dict[str, Any]] = []

    if _role_str(actor) == "ANO":
        require_ano_contingent(
            actor, "Forbidden: ANO account cannot import cadets without a contingent."
        )

    contingent = (
        db.query(Contingent).filter(Contingent.id == actor.contingent_id).first()
        if actor.contingent_id
        else db.query(Contingent).filter(Contingent.unit_id == actor.unit_id).first()
    )
    if not contingent:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No contingent found")
    enforce_scope(actor, target_unit_id=contingent.unit_id, target_contingent_id=contingent.id)

    for row_num, row in enumerate(reader, start=2):
        full_name = (row.get("full_name") or "").strip()
        email = (row.get("email") or "").strip().lower()
        cadet_no = (row.get("cadet_no") or "").strip()
        rank_raw = (row.get("rank") or "CADET").strip().upper()
        company_name = (row.get("company") or "").strip()
        squad_name = (row.get("squad") or "").strip()

        if not full_name or not email or not cadet_no or not squad_name:
            failed += 1
            errors.append(
                {
                    "row": row_num,
                    "field": "full_name/email/cadet_no/squad",
                    "message": "Missing required column value",
                }
            )
            continue

        try:
            rank_enum = Rank(rank_raw)
        except ValueError:
            failed += 1
            errors.append(
                {"row": row_num, "field": "rank", "message": f"Invalid rank '{rank_raw}'"}
            )
            continue

        if db.query(User).filter(User.email == email).first():
            failed += 1
            errors.append({"row": row_num, "field": "email", "message": "Email already registered"})
            continue
        if db.query(CadetProfile).filter(CadetProfile.cadet_no == cadet_no).first():
            failed += 1
            errors.append(
                {"row": row_num, "field": "cadet_no", "message": "Cadet number already exists"}
            )
            continue

        comp = None
        if company_name:
            comp = (
                db.query(Company)
                .filter(Company.contingent_id == contingent.id, Company.name == company_name)
                .first()
            )
        if not comp:
            comp = db.query(Company).filter(Company.contingent_id == contingent.id).first()
        if not comp:
            failed += 1
            errors.append({"row": row_num, "field": "company", "message": "Company not found"})
            continue

        squad = (
            db.query(Squad).filter(Squad.company_id == comp.id, Squad.name == squad_name).first()
        )
        if not squad:
            failed += 1
            errors.append(
                {"row": row_num, "field": "squad", "message": f"Squad '{squad_name}' not found"}
            )
            continue

        enr_date: date | None = None
        raw_enr = (row.get("enrollment_date") or "").strip()
        if raw_enr:
            try:
                enr_date = date.fromisoformat(raw_enr)
            except ValueError:
                failed += 1
                errors.append(
                    {
                        "row": row_num,
                        "field": "enrollment_date",
                        "message": "Invalid ISO date (expected YYYY-MM-DD)",
                    }
                )
                continue

        new_user = User(
            id=new_uuid(),
            unit_id=contingent.unit_id,
            contingent_id=contingent.id,
            email=email,
            full_name=full_name,
            phone=(row.get("phone") or "").strip() or None,
            password_hash=hash_password(secrets.token_urlsafe(12)),
            role=Role.CADET,
            is_active=True,
            must_change_password=True,
            mfa_enabled=False,
        )
        db.add(new_user)
        db.flush()

        cp = CadetProfile(
            id=new_uuid(),
            unit_id=contingent.unit_id,
            contingent_id=contingent.id,
            company_id=comp.id,
            squad_id=squad.id,
            user_id=new_user.id,
            cadet_no=cadet_no,
            rank=rank_enum,
            division=(row.get("division") or "SD").strip() or None,
            enrollment_date=enr_date,
            guardian_name=(row.get("guardian_name") or "").strip() or None,
            guardian_phone=(row.get("guardian_phone") or "").strip() or None,
        )
        db.add(cp)
        db.add(
            RoleAssignment(
                id=new_uuid(),
                unit_id=contingent.unit_id,
                contingent_id=contingent.id,
                user_id=new_user.id,
                role=Role.CADET,
                scope_type=ScopeType.SELF,
                scope_id=new_user.id,
                assigned_by_id=actor.id,
                is_active=True,
            )
        )
        imported += 1

    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=contingent.unit_id,
            contingent_id=contingent.id,
            actor_id=actor.id,
            action="CADETS_CSV_IMPORTED",
            entity_type="CadetProfile",
            entity_id=contingent.id,
            after_data={"imported": imported, "failed": failed},
        )
    )
    db.commit()
    return {"imported": imported, "failed": failed, "errors": errors}


_PROVISIONABLE_ROLES_BY_ACTOR: dict[str, set[Role]] = {
    "CO": {Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET},
    "ANO": {Role.JUO, Role.CADET_LEADER, Role.CADET},
}

_DEFAULT_RANK_BY_ROLE: dict[Role, Rank] = {
    Role.JUO: Rank.JUO,
    Role.CADET_LEADER: Rank.SGT,
    Role.CADET: Rank.CADET,
}


def _resolve_scope_label(
    db: Session,
    role_val: str,
    user: User,
    active_ra: RoleAssignment | None,
) -> tuple[str, str, str, str | None, str | None]:
    """Return (scope_type, scope_id, scope_name, company_id, squad_id) for an account."""
    cp = getattr(user, "cadet_profile", None)
    company_id = cp.company_id if cp else None
    squad_id = cp.squad_id if cp else None

    if active_ra is not None:
        st = (
            active_ra.scope_type.value
            if hasattr(active_ra.scope_type, "value")
            else str(active_ra.scope_type)
        )
        sid = str(active_ra.scope_id)
        if st == "COMPANY" and company_id is None:
            company_id = sid
        elif st == "SQUAD" and squad_id is None:
            squad_id = sid
            sq = db.query(Squad).filter(Squad.id == sid).first()
            if sq and company_id is None:
                company_id = sq.company_id
    else:
        st = {
            "CO": "BATTALION",
            "ANO": "CONTINGENT",
            "JUO": "COMPANY",
            "CADET_LEADER": "SQUAD",
            "CADET": "SQUAD",
        }.get(role_val, "SELF")
        sid = str(
            (squad_id if role_val in {"CADET", "CADET_LEADER"} else None)
            or (company_id if role_val == "JUO" else None)
            or (user.contingent_id if role_val == "ANO" else None)
            or user.unit_id
            or user.id
        )

    scope_name = "Unit"
    if st == "BATTALION":
        unit = db.query(Unit).filter(Unit.id == sid).first()
        scope_name = unit.name if unit else "Battalion"
    elif st == "CONTINGENT":
        cont = db.query(Contingent).filter(Contingent.id == sid).first()
        scope_name = cont.name if cont else "Contingent"
    elif st == "COMPANY":
        comp = db.query(Company).filter(Company.id == sid).first()
        scope_name = comp.name if comp else "Company"
    elif st == "SQUAD":
        sq = db.query(Squad).filter(Squad.id == sid).first()
        if sq:
            comp_name = sq.company.name if sq.company else ""
            scope_name = f"{comp_name} / {sq.name}" if comp_name else sq.name
        else:
            scope_name = "Squad"

    return st, sid, scope_name, company_id, squad_id


def _user_account_dict(db: Session, user: User) -> dict[str, Any]:
    role_val = _role_str(user)
    active_ra = (
        db.query(RoleAssignment)
        .filter(RoleAssignment.user_id == user.id, RoleAssignment.is_active.is_(True))
        .order_by(RoleAssignment.created_at.desc())
        .first()
    )
    st, sid, scope_name, company_id, squad_id = _resolve_scope_label(db, role_val, user, active_ra)
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "phone": user.phone,
        "role": role_val,
        "scope_type": st,
        "scope_id": sid,
        "scope_name": scope_name,
        "unit_id": user.unit_id,
        "contingent_id": user.contingent_id,
        "company_id": company_id,
        "squad_id": squad_id,
        "is_active": bool(user.is_active),
        "must_change_password": bool(user.must_change_password),
        "mfa_enabled": bool(user.mfa_enabled),
        "created_at": user.created_at,
    }


def _require_ano_contingent(actor: User, detail: str) -> str:
    """Require an ANO actor to have a valid contingent_id, raising 403 otherwise."""
    if not actor.contingent_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
    return str(actor.contingent_id)


def _resolve_target_scope_for_provisioning(
    db: Session,
    actor: User,
    actor_role: str,
    payload: UserCreateRequest,
) -> tuple[str, str | None, ScopeType, str, Company | None, Squad | None]:
    """Validate and resolve (unit_id, contingent_id, scope_type, scope_id, company, squad)."""
    target_role = payload.role

    if target_role == Role.ANO:
        if not payload.contingent_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="contingent_id is required when creating an ANO account.",
            )
        if payload.company_id or payload.squad_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="ANO accounts must be scoped strictly to a contingent.",
            )
        cont = db.query(Contingent).filter(Contingent.id == payload.contingent_id).first()
        if not cont:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Contingent not found"
            )
        if str(cont.unit_id) != str(actor.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot create an account for a contingent outside your unit.",
            )
        return cont.unit_id, cont.id, ScopeType.CONTINGENT, cont.id, None, None

    if target_role == Role.JUO:
        if not payload.company_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="company_id is required when creating a JUO account.",
            )
        if payload.squad_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="JUO accounts must be scoped to a company, not a squad.",
            )
        comp = resolve_company_scope(db, payload.company_id)
        if str(comp.unit_id) != str(actor.unit_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot create an account for a company outside your unit.",
            )
        if payload.contingent_id and str(payload.contingent_id) != str(comp.contingent_id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Selected company does not belong to the specified contingent.",
            )
        if actor_role == "ANO":
            ano_cont_id = _require_ano_contingent(
                actor,
                "ANO account must be assigned to a contingent before provisioning accounts.",
            )
            if str(comp.contingent_id) != ano_cont_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="ANO can only create accounts within their assigned contingent.",
                )
        return comp.unit_id, comp.contingent_id, ScopeType.COMPANY, comp.id, comp, None

    # CADET_LEADER or CADET -> assigned squad
    if target_role == Role.PARENT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Use Guardian Management (/admin/guardians) to provision PARENT accounts.",
        )
    if not payload.squad_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"squad_id is required when creating a {target_role.value} account.",
        )
    sq = resolve_squad_scope(db, payload.squad_id)
    if str(sq.unit_id) != str(actor.unit_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot create an account for a squad outside your unit.",
        )
    if payload.company_id and str(payload.company_id) != str(sq.company_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Selected squad does not belong to the specified company.",
        )
    if payload.contingent_id and str(payload.contingent_id) != str(sq.contingent_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Selected squad does not belong to the specified contingent.",
        )
    if actor_role == "ANO":
        ano_cont_id = _require_ano_contingent(
            actor,
            "ANO account must be assigned to a contingent before provisioning accounts.",
        )
        if str(sq.contingent_id) != ano_cont_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ANO can only create accounts within their assigned contingent.",
            )
    return sq.unit_id, sq.contingent_id, ScopeType.SQUAD, sq.id, None, sq


def provision_user(db: Session, actor: User, payload: UserCreateRequest) -> dict[str, Any]:
    """Provision an ANO, JUO, CADET_LEADER, or CADET account within authorized org scope."""
    actor_role = _role_str(actor)
    allowed_roles = _PROVISIONABLE_ROLES_BY_ACTOR.get(actor_role, set())
    if payload.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Role '{actor_role}' is not authorized to create '{payload.role.value}' accounts."
            ),
        )
    if not actor.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Actor account is not assigned to a unit.",
        )
    if actor_role == "ANO":
        _require_ano_contingent(
            actor,
            "ANO account must be assigned to a contingent before provisioning accounts.",
        )

    unit_id, contingent_id, scope_type, scope_id, _comp, sq = (
        _resolve_target_scope_for_provisioning(db, actor, actor_role, payload)
    )

    clean_email = payload.email.strip().lower()
    if db.query(User).filter(func.lower(User.email) == clean_email).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
        )

    clean_cadet_no: str | None = None
    if payload.role in {Role.CADET_LEADER, Role.CADET}:
        if payload.cadet_no:
            clean_cadet_no = payload.cadet_no.strip()
        else:
            prefix = "LDR" if payload.role == Role.CADET_LEADER else "CDT"
            clean_cadet_no = f"{prefix}-{new_uuid()[:8].upper()}"
        if db.query(CadetProfile).filter(CadetProfile.cadet_no == clean_cadet_no).first():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cadet number already exists.",
            )

    temp_password = secrets.token_urlsafe(14)

    try:
        new_user = User(
            id=new_uuid(),
            unit_id=unit_id,
            contingent_id=contingent_id,
            email=clean_email,
            full_name=payload.full_name.strip(),
            phone=payload.phone,
            password_hash=hash_password(temp_password),
            role=payload.role,
            is_active=True,
            must_change_password=True,
            totp_secret=None,
            mfa_enabled=False,
        )
        db.add(new_user)
        db.flush()

        db.add(
            RoleAssignment(
                id=new_uuid(),
                unit_id=unit_id,
                contingent_id=contingent_id,
                user_id=new_user.id,
                role=payload.role,
                scope_type=scope_type,
                scope_id=scope_id,
                assigned_by_id=actor.id,
                is_active=True,
            )
        )

        if payload.role in {Role.CADET_LEADER, Role.CADET} and sq is not None and clean_cadet_no:
            db.add(
                CadetProfile(
                    id=new_uuid(),
                    unit_id=sq.unit_id,
                    contingent_id=sq.contingent_id,
                    company_id=sq.company_id,
                    squad_id=sq.id,
                    user_id=new_user.id,
                    cadet_no=clean_cadet_no,
                    rank=payload.rank or _DEFAULT_RANK_BY_ROLE[payload.role],
                    division=payload.division or "SD",
                )
            )

        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=unit_id,
                contingent_id=contingent_id,
                actor_id=actor.id,
                action="USER_ACCOUNT_CREATED",
                entity_type="User",
                entity_id=new_user.id,
                after_data={
                    "email": clean_email,
                    "role": payload.role.value,
                    "scope_type": scope_type.value,
                    "scope_id": scope_id,
                    "must_change_password": True,
                },
                reason=f"Provisioned {payload.role.value} account",
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account conflicts with an existing email or cadet number.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    db.refresh(new_user)
    return {
        "user": _user_account_dict(db, new_user),
        "temporary_password": temp_password,
    }


def list_user_accounts(db: Session, actor: User) -> list[dict[str, Any]]:
    """List user accounts visible within CO's unit or ANO's contingent."""
    actor_role = _role_str(actor)
    if actor_role not in {"CO", "ANO"} or not actor.unit_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only CO or ANO can view unit user accounts.",
        )
    query = db.query(User).filter(User.unit_id == actor.unit_id)
    if actor_role == "ANO":
        ano_cont_id = _require_ano_contingent(
            actor,
            "ANO account must be assigned to a contingent to list accounts.",
        )
        query = query.filter(
            User.role.in_([Role.ANO, Role.JUO, Role.CADET_LEADER, Role.CADET]),
            User.contingent_id == ano_cont_id,
        )
    users = query.order_by(User.created_at.desc()).all()
    return [_user_account_dict(db, u) for u in users]


def list_exam_resources(
    db: Session,
    level: str | None = None,
    unit_id: str | None = None,
) -> list[dict[str, Any]]:
    query = db.query(ExamResource)
    if unit_id:
        query = query.filter(ExamResource.unit_id == unit_id)
    if level:
        try:
            lvl = ExamLevel(level.upper())
            query = query.filter(ExamResource.level == lvl)
        except ValueError:
            pass
    items = query.order_by(ExamResource.level.asc(), ExamResource.title.asc()).all()
    return [
        {
            "id": er.id,
            "title": er.title,
            "description": er.description,
            "level": er.level.value if hasattr(er.level, "value") else str(er.level),
            "url": er.url,
            "created_at": er.created_at,
        }
        for er in items
    ]


def create_exam_resource(
    db: Session, actor: User, payload: ExamResourceCreateRequest
) -> dict[str, Any]:
    if _role_str(actor) == "ANO":
        require_ano_contingent(
            actor, "Forbidden: ANO account cannot add exam resources without a contingent."
        )
    er = ExamResource(
        id=new_uuid(),
        unit_id=actor.unit_id,
        contingent_id=actor.contingent_id,
        title=payload.title.strip(),
        description=payload.description,
        level=payload.level,
        url=payload.url.strip(),
        created_by_id=actor.id,
    )
    db.add(er)
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=actor.unit_id,
            contingent_id=actor.contingent_id,
            actor_id=actor.id,
            action="EXAM_RESOURCE_CREATED",
            entity_type="ExamResource",
            entity_id=er.id,
            after_data={"title": er.title, "level": er.level.value},
        )
    )
    db.commit()
    db.refresh(er)
    return {
        "id": er.id,
        "title": er.title,
        "description": er.description,
        "level": er.level.value,
        "url": er.url,
        "created_at": er.created_at,
    }


def update_exam_resource(
    db: Session, actor: User, resource_id: str, payload: ExamResourceUpdateRequest
) -> dict[str, Any]:
    er = db.query(ExamResource).filter(ExamResource.id == resource_id).first()
    if not er:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exam resource not found")
    if _role_str(actor) == "ANO":
        require_ano_contingent(actor, "Forbidden: ANO account has no assigned contingent.")
        if er.contingent_id is None and str(er.created_by_id) != str(actor.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: ANO cannot modify battalion-wide exam resources",
            )
    enforce_scope(actor, target_unit_id=er.unit_id, target_contingent_id=er.contingent_id)
    if payload.title is not None:
        er.title = payload.title.strip()
    if payload.description is not None:
        er.description = payload.description
    if payload.level is not None:
        er.level = payload.level
    if payload.url is not None:
        er.url = payload.url.strip()
    er.updated_at = utc_now()
    db.add(er)
    db.commit()
    db.refresh(er)
    return {
        "id": er.id,
        "title": er.title,
        "description": er.description,
        "level": er.level.value if hasattr(er.level, "value") else str(er.level),
        "url": er.url,
        "created_at": er.created_at,
    }


def delete_exam_resource(db: Session, actor: User, resource_id: str) -> None:
    er = db.query(ExamResource).filter(ExamResource.id == resource_id).first()
    if not er:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exam resource not found")
    if _role_str(actor) == "ANO":
        require_ano_contingent(actor, "Forbidden: ANO account has no assigned contingent.")
        if er.contingent_id is None and str(er.created_by_id) != str(actor.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: ANO cannot delete battalion-wide exam resources",
            )
    enforce_scope(actor, target_unit_id=er.unit_id, target_contingent_id=er.contingent_id)
    db.delete(er)
    db.commit()


def list_audit_logs(
    db: Session,
    user: User,
    cursor: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """List audit trail scoped to ANO's contingent or CO's entire unit."""
    role_val = _role_str(user)
    query = db.query(AuditLog)
    if user.unit_id:
        query = query.filter(AuditLog.unit_id == user.unit_id)
    if role_val == "ANO":
        require_ano_contingent(
            user, "Forbidden: ANO account cannot view audit logs without a contingent."
        )
        query = query.filter(AuditLog.contingent_id == user.contingent_id)

    if cursor:
        try:
            if "|" in cursor:
                ts_part, id_part = cursor.split("|", 1)
                cursor_dt = datetime.fromisoformat(ts_part)
                query = query.filter(
                    (AuditLog.created_at < cursor_dt)
                    | ((AuditLog.created_at == cursor_dt) & (AuditLog.id < id_part))
                )
            else:
                cursor_dt = datetime.fromisoformat(cursor)
                query = query.filter(AuditLog.created_at < cursor_dt)
        except ValueError:
            pass

    rows = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        f"{rows[-1].created_at.isoformat()}|{rows[-1].id}" if has_more and rows else None
    )

    items = []
    for row in rows:
        actor_name = row.actor.full_name if row.actor else "System"
        items.append(
            {
                "id": row.id,
                "timestamp": row.created_at.isoformat() if row.created_at else "",
                "actor": actor_name,
                "action": row.action,
                "entity": f"{row.entity_type}:{row.entity_id[:8]}",
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "details": row.reason or str(row.after_data or ""),
                "reason": row.reason,
                "before_data": row.before_data,
                "after_data": row.after_data,
            }
        )
    return {"items": items, "next_cursor": next_cursor}


def get_bell_counts(db: Session, user: User) -> dict[str, int]:
    """Compute real unread_notices and pending_actions for the authenticated user."""
    from modules.notices.service import visible_notices_query

    role_val = _role_str(user)
    user_company_id, user_squad_id = _get_assigned_scope_ids(user)

    visible_notice_ids = [
        n.id
        for n in visible_notices_query(db, user, fail_closed_on_missing_scope=False).all()
    ]

    read_ids = {
        r.notice_id for r in db.query(NoticeReceipt).filter(NoticeReceipt.user_id == user.id).all()
    }
    unread_notices = len([nid for nid in visible_notice_ids if nid not in read_ids])

    pending_actions = 0
    if role_val == "CADET_LEADER" and user_squad_id:
        pending_actions += (
            db.query(AttendanceSheet)
            .filter(
                AttendanceSheet.squad_id == user_squad_id,
                AttendanceSheet.status == SheetStatus.DRAFT,
            )
            .count()
        )
        pending_actions += (
            db.query(LeaveRequest)
            .filter(
                LeaveRequest.squad_id == user_squad_id,
                LeaveRequest.status == LeaveStatus.PENDING_LEADER,
            )
            .count()
        )
    elif role_val == "JUO" and user_company_id:
        sheet_q = db.query(AttendanceSheet).filter(
            AttendanceSheet.company_id == user_company_id,
            AttendanceSheet.status == SheetStatus.SUBMITTED,
        )
        leave_q = db.query(LeaveRequest).filter(
            LeaveRequest.company_id == user_company_id,
            LeaveRequest.status == LeaveStatus.PENDING_JUO,
        )
        pending_actions += sheet_q.count() + leave_q.count()
    elif role_val == "ANO" and user.contingent_id:
        sheet_q = db.query(AttendanceSheet).filter(
            AttendanceSheet.contingent_id == user.contingent_id,
            AttendanceSheet.status == SheetStatus.JUO_REVIEWED,
        )
        leave_q = db.query(LeaveRequest).filter(
            LeaveRequest.contingent_id == user.contingent_id,
            LeaveRequest.status == LeaveStatus.PENDING_ANO,
        )
        pending_actions += sheet_q.count() + leave_q.count()
    elif role_val == "CO":
        leave_q = db.query(LeaveRequest).filter(
            LeaveRequest.unit_id == user.unit_id,
            LeaveRequest.status == LeaveStatus.PENDING_CO,
        )
        pending_actions += leave_q.count()
    elif role_val == "PARENT":
        from database.models import ConsentRecord, GuardianLink

        linked_cadet_ids = [
            gl.cadet_id
            for gl in db.query(GuardianLink)
            .filter(GuardianLink.parent_user_id == user.id, GuardianLink.verified.is_(True))
            .all()
        ]
        if linked_cadet_ids:
            pending_actions += (
                db.query(ConsentRecord)
                .filter(
                    ConsentRecord.parent_user_id == user.id,
                    ConsentRecord.cadet_id.in_(linked_cadet_ids),
                    ConsentRecord.status == "PENDING",
                )
                .count()
            )

    return {"unread_notices": unread_notices, "pending_actions": pending_actions}
