"""Service layer for Org tree, Cadets/Roster, CSV import, Exam Resources, Audit, and Bell."""

from __future__ import annotations

import csv
import io
import secrets
from datetime import date, datetime
from typing import Any

from core.security import hash_password
from fastapi import HTTPException, status
from policy.permissions import enforce_scope
from sqlalchemy.orm import Session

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
    Notice,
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
from modules.org.schemas import (
    CadetCreateRequest,
    CadetMoveRequest,
    ExamResourceCreateRequest,
    ExamResourceUpdateRequest,
    OrgNodeCreateRequest,
    RankUpdateRequest,
    RoleUpdateRequest,
)


def _role_str(user: User) -> str:
    return user.role.value if hasattr(user.role, "value") else str(user.role)


def get_org_tree(db: Session, user: User) -> dict[str, Any]:
    """Return nested unit -> contingents -> companies -> squads tree scoped to the user."""
    role_val = _role_str(user)
    unit = db.query(Unit).filter(Unit.id == user.unit_id).first() if user.unit_id else None
    if not unit:
        return {"unit": None, "contingents": []}

    cont_q = db.query(Contingent).filter(Contingent.unit_id == unit.id)
    if role_val == "ANO" and user.contingent_id:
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
        db.flush()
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
        db.flush()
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
        comp = db.query(Company).filter(Company.id == payload.parent_id).first()
        if not comp:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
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
        db.flush()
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
) -> list[dict[str, Any]]:
    """List cadets visible to the current user's authorized scope."""
    role_val = _role_str(user)
    query = db.query(CadetProfile).join(User, CadetProfile.user_id == User.id)
    if user.unit_id:
        query = query.filter(CadetProfile.unit_id == user.unit_id)

    user_cp = getattr(user, "cadet_profile", None)
    if role_val == "CADET":
        query = query.filter(CadetProfile.user_id == user.id)
    elif role_val == "CADET_LEADER" and user_cp:
        query = query.filter(CadetProfile.squad_id == user_cp.squad_id)
    elif role_val == "JUO" and user_cp:
        query = query.filter(CadetProfile.company_id == user_cp.company_id)
    elif role_val == "ANO" and user.contingent_id:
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
    squad = db.query(Squad).filter(Squad.id == payload.squad_id).first()
    if not squad:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Squad not found")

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
    cp = _resolve_cadet_profile(db, cadet_id)
    enforce_scope(
        actor,
        target_unit_id=cp.unit_id,
        target_contingent_id=cp.contingent_id,
        target_company_id=cp.company_id,
        target_squad_id=cp.squad_id,
    )
    target_user = cp.user
    prev_role = _role_str(target_user)
    target_user.role = payload.role
    db.add(target_user)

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

    db.query(RoleAssignment).filter(
        RoleAssignment.user_id == target_user.id, RoleAssignment.is_active.is_(True)
    ).update({"is_active": False})
    db.add(
        RoleAssignment(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            user_id=target_user.id,
            role=payload.role,
            scope_type=scope_type_map[payload.role],
            scope_id=payload.scope_id or default_scope_id,
            assigned_by_id=actor.id,
            is_active=True,
        )
    )
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=cp.unit_id,
            contingent_id=cp.contingent_id,
            actor_id=actor.id,
            action="CADET_ROLE_CHANGED",
            entity_type="User",
            entity_id=target_user.id,
            before_data={"role": prev_role},
            after_data={"role": payload.role.value},
        )
    )
    db.commit()
    db.refresh(cp)
    return _cadet_dict(cp)


def move_cadet_squad(
    db: Session, actor: User, cadet_id: str, payload: CadetMoveRequest
) -> dict[str, Any]:
    cp = _resolve_cadet_profile(db, cadet_id)
    target_squad = db.query(Squad).filter(Squad.id == payload.to_squad_id).first()
    if not target_squad:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target squad not found")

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

    contingent = (
        db.query(Contingent).filter(Contingent.id == actor.contingent_id).first()
        if actor.contingent_id
        else db.query(Contingent).filter(Contingent.unit_id == actor.unit_id).first()
    )
    if not contingent:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No contingent found")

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


def list_exam_resources(db: Session, level: str | None = None) -> list[dict[str, Any]]:
    query = db.query(ExamResource)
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
    if role_val == "ANO" and user.contingent_id:
        query = query.filter(AuditLog.contingent_id == user.contingent_id)

    if cursor:
        try:
            cursor_dt = datetime.fromisoformat(cursor)
            query = query.filter(AuditLog.created_at < cursor_dt)
        except ValueError:
            pass

    rows = query.order_by(AuditLog.created_at.desc()).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = rows[-1].created_at.isoformat() if has_more and rows else None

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
    role_val = _role_str(user)
    user_cp = getattr(user, "cadet_profile", None)
    user_squad_id = user_cp.squad_id if user_cp else None
    user_company_id = user_cp.company_id if user_cp else None

    notices_q = db.query(Notice)
    if user.unit_id:
        notices_q = notices_q.filter(Notice.unit_id == user.unit_id)
    all_notices = notices_q.all()
    visible_notice_ids = []
    for n in all_notices:
        st = (
            n.target_scope_type.value
            if hasattr(n.target_scope_type, "value")
            else str(n.target_scope_type)
        )
        if st == "BATTALION" or n.is_public:
            visible_notice_ids.append(n.id)
        elif st == "CONTINGENT" and (
            not user.contingent_id or n.target_scope_id == user.contingent_id
        ):
            visible_notice_ids.append(n.id)
        elif st == "COMPANY" and (
            role_val in ("ANO", "CO") or n.target_scope_id == user_company_id
        ):
            visible_notice_ids.append(n.id)
        elif st == "SQUAD" and (
            role_val in ("JUO", "ANO", "CO") or n.target_scope_id == user_squad_id
        ):
            visible_notice_ids.append(n.id)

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
    elif role_val == "JUO":
        sheet_q = db.query(AttendanceSheet).filter(AttendanceSheet.status == SheetStatus.SUBMITTED)
        leave_q = db.query(LeaveRequest).filter(LeaveRequest.status == LeaveStatus.PENDING_JUO)
        if user_company_id:
            sheet_q = sheet_q.filter(AttendanceSheet.company_id == user_company_id)
            leave_q = leave_q.filter(LeaveRequest.company_id == user_company_id)
        pending_actions += sheet_q.count() + leave_q.count()
    elif role_val == "ANO":
        sheet_q = db.query(AttendanceSheet).filter(
            AttendanceSheet.status == SheetStatus.JUO_REVIEWED
        )
        leave_q = db.query(LeaveRequest).filter(LeaveRequest.status == LeaveStatus.PENDING_ANO)
        if user.contingent_id:
            sheet_q = sheet_q.filter(AttendanceSheet.contingent_id == user.contingent_id)
            leave_q = leave_q.filter(LeaveRequest.contingent_id == user.contingent_id)
        pending_actions += sheet_q.count() + leave_q.count()
    elif role_val == "CO":
        leave_q = db.query(LeaveRequest).filter(
            LeaveRequest.unit_id == user.unit_id,
            LeaveRequest.status == LeaveStatus.PENDING_CO,
        )
        pending_actions += leave_q.count()

    return {"unread_notices": unread_notices, "pending_actions": pending_actions}
