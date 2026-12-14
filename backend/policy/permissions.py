"""Role-Based and Scope-Based Access Control policies for Cadence."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from database.models import Company, Contingent, Squad, User
from fastapi import Depends, HTTPException, status

from core.dependencies import get_current_user

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


class AuthorizationError(HTTPException):
    """Exception raised when an action is unauthorized."""

    def __init__(self, detail: str = "Permission denied"):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _match_id(a: Any, b: Any) -> bool:
    """Compare two identifiers supporting both UUID string and integer types."""
    if a is None or b is None:
        return False
    return str(a) == str(b)


def _get_assigned_scope_ids(user: User) -> tuple[str | None, str | None]:
    """Return (company_id, squad_id) from active RoleAssignment or CadetProfile."""
    user_role = user.role.value if hasattr(user.role, "value") else str(user.role)
    ra_company_id = None
    ra_squad_id = None
    for ra in getattr(user, "role_assignments", None) or []:
        if not getattr(ra, "is_active", False):
            continue
        st = ra.scope_type.value if hasattr(ra.scope_type, "value") else str(ra.scope_type)
        if st == "COMPANY" and ra_company_id is None:
            ra_company_id = ra.scope_id
        elif st == "SQUAD" and ra_squad_id is None:
            ra_squad_id = ra.scope_id

    cadet_prof = getattr(user, "cadet_profile", None)
    cp_company_id = getattr(cadet_prof, "company_id", None) or getattr(user, "company_id", None)
    cp_squad_id = getattr(cadet_prof, "squad_id", None) or getattr(user, "squad_id", None)

    if user_role == "JUO":
        company_id = ra_company_id or cp_company_id
        squad_id = cp_squad_id or ra_squad_id
    elif user_role in ("Leader", "CADET_LEADER"):
        squad_id = ra_squad_id or cp_squad_id
        company_id = cp_company_id or ra_company_id
    else:
        company_id = cp_company_id or ra_company_id
        squad_id = cp_squad_id or ra_squad_id

    return (
        str(company_id) if company_id is not None else None,
        str(squad_id) if squad_id is not None else None,
    )


def check_scope(
    user: User,
    target_unit_id: Any | None = None,
    target_contingent_id: Any | None = None,
    target_company_id: Any | None = None,
    target_squad_id: Any | None = None,
    target_cadet_id: Any | None = None,
) -> bool:
    """Validate whether the user's role and assignment grant access to the specified target.

    Rules per CADENCE operational hierarchy:
    - CO has battalion/unit-wide authority.
    - ANO has authority strictly confined to their assigned contingent (fails closed if unassigned).
    - JUO has supervisory access within their assigned company/squads.
    - Cadet Leader has access strictly confined to their assigned squad.
    - Cadet has access strictly confined to their own cadet records.
    """
    user_role = user.role.value if hasattr(user.role, "value") else str(user.role)
    user_company_id, user_squad_id = _get_assigned_scope_ids(user)

    # CO: Battalion/unit-wide authority
    if user_role in ("CO", "BATTALION"):
        if target_unit_id is not None and user.unit_id is not None:
            return _match_id(user.unit_id, target_unit_id)
        return True

    # ANO: Contingent-scoped administrative authority (fail closed if contingent_id is missing)
    if user_role == "ANO":
        if not user.unit_id or not user.contingent_id:
            return False
        if target_unit_id is not None and not _match_id(user.unit_id, target_unit_id):
            return False
        if (
            target_contingent_id is not None
            or target_company_id is not None
            or target_squad_id is not None
        ):
            if target_contingent_id is None:
                return False
            return _match_id(user.contingent_id, target_contingent_id)
        return True

    # JUO: Operational supervisor across all squads in their assigned company
    if user_role == "JUO":
        if target_unit_id is not None and not _match_id(user.unit_id, target_unit_id):
            return False
        if (
            target_company_id is not None
            or target_squad_id is not None
            or target_cadet_id is not None
        ):
            if not user.unit_id or not user_company_id:
                return False
            if target_company_id is not None:
                return _match_id(user_company_id, target_company_id)
            if target_squad_id is not None:
                if user_squad_id is not None:
                    return _match_id(user_squad_id, target_squad_id)
                return False
            # target_cadet_id provided without target_company_id or target_squad_id
            return False
        if target_contingent_id is not None and user.contingent_id is not None:
            return _match_id(user.contingent_id, target_contingent_id)
        return True

    # Leader: Squad-level access (fail closed if squad_id is missing for scoped resources)
    if user_role in ("Leader", "CADET_LEADER"):
        if target_unit_id is not None and not _match_id(user.unit_id, target_unit_id):
            return False
        if (
            target_squad_id is not None
            or target_company_id is not None
            or target_cadet_id is not None
        ):
            if not user.unit_id or not user_squad_id:
                return False
            if target_squad_id is None:
                return False
            return _match_id(user_squad_id, target_squad_id)
        if target_contingent_id is not None and user.contingent_id is not None:
            return _match_id(user.contingent_id, target_contingent_id)
        return True

    # Cadet: Strictly own records
    if user_role in ("Cadet", "CADET"):
        if target_cadet_id is not None:
            return _match_id(user.id, target_cadet_id)
        return False

    return False


def enforce_scope(
    user: User,
    target_unit_id: Any | None = None,
    target_contingent_id: Any | None = None,
    target_company_id: Any | None = None,
    target_squad_id: Any | None = None,
    target_cadet_id: Any | None = None,
) -> None:
    """Enforce scope validation, raising HTTP 403 Forbidden on violation."""
    if not check_scope(
        user,
        target_unit_id=target_unit_id,
        target_contingent_id=target_contingent_id,
        target_company_id=target_company_id,
        target_squad_id=target_squad_id,
        target_cadet_id=target_cadet_id,
    ):
        raise AuthorizationError(detail="Forbidden: Access outside assigned scope denied.")


def require_ano_contingent(
    user: User,
    detail: str = "Forbidden: ANO account has no assigned contingent.",
) -> str | None:
    """Fail closed if an ANO lacks a unit or contingent assignment."""
    user_role = user.role.value if hasattr(user.role, "value") else str(user.role)
    if user_role == "ANO" and (not user.unit_id or not user.contingent_id):
        raise AuthorizationError(detail=detail)
    return user.contingent_id


def require_juo_company(
    user: User,
    detail: str = "Forbidden: JUO account has no assigned company.",
) -> str:
    """Fail closed if a JUO lacks a unit or company assignment."""
    company_id, _ = _get_assigned_scope_ids(user)
    if not user.unit_id or not company_id:
        raise AuthorizationError(detail=detail)
    return company_id


def require_leader_squad(
    user: User,
    detail: str = "Forbidden: Leader account has no assigned squad.",
) -> str:
    """Fail closed if a Leader lacks a unit or squad assignment."""
    _, squad_id = _get_assigned_scope_ids(user)
    if not user.unit_id or not squad_id:
        raise AuthorizationError(detail=detail)
    return squad_id


def resolve_company_scope(db: Session, company_id: str) -> Company:
    """Resolve a Company from DB and validate its Company -> Contingent -> Unit hierarchy."""
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    contingent = (
        db.query(Contingent).filter(Contingent.id == company.contingent_id).first()
        if company.contingent_id
        else None
    )
    if (
        not contingent
        or not company.unit_id
        or str(company.unit_id) != str(contingent.unit_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inconsistent company contingent hierarchy",
        )
    return company


def resolve_squad_scope(db: Session, squad_id: str) -> Squad:
    """Resolve a Squad from DB and validate its Squad -> Company -> Contingent -> Unit chain."""
    squad = db.query(Squad).filter(Squad.id == squad_id).first()
    if not squad:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Squad not found")
    company = resolve_company_scope(db, squad.company_id) if squad.company_id else None
    if (
        not company
        or not squad.unit_id
        or not squad.contingent_id
        or str(squad.unit_id) != str(company.unit_id)
        or str(squad.contingent_id) != str(company.contingent_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Inconsistent squad organization hierarchy",
        )
    return squad


def can(user: User, action: str, resource: Any = None) -> bool:
    """Determine if a user has permission to perform an action on an optional resource.

    Contract actions:
    attendance.mark, attendance.review, attendance.approve, attendance.edit_locked,
    leave.apply, leave.forward, leave.decide, leave.cancel,
    notice.publish, roster.manage, rank.assign, report.export, audit.view,
    exam_resource.manage.
    """
    user_role = user.role.value if hasattr(user.role, "value") else str(user.role)

    permissions: dict[str, set[str]] = {
        "attendance.mark": {"Leader", "CADET_LEADER", "ANO", "CO"},
        "attendance.review": {"JUO", "ANO", "CO"},
        "attendance.approve": {"ANO", "CO"},
        "attendance.edit_locked": {"ANO", "CO"},
        "leave.apply": {"Cadet", "CADET", "Leader", "CADET_LEADER", "JUO"},
        "leave.forward": {"Leader", "CADET_LEADER", "JUO", "ANO", "CO"},
        "leave.decide": {"ANO", "CO"},
        "leave.cancel": {"Cadet", "CADET", "Leader", "CADET_LEADER", "JUO"},
        "notice.publish": {"JUO", "ANO", "CO"},
        "roster.manage": {"ANO", "CO"},
        "user.manage": {"ANO", "CO"},
        "rank.assign": {"ANO", "CO"},
        "report.export": {"JUO", "ANO", "CO"},
        "audit.view": {"ANO", "CO"},
        "exam_resource.manage": {"ANO", "CO"},
    }

    allowed_roles = permissions.get(action, set())
    if user_role not in allowed_roles:
        return False

    return True


def require(action: str):
    """FastAPI dependency to require permission for an action."""

    def dependency(current_user: User = Depends(get_current_user)) -> User:
        if not can(current_user, action):
            raise AuthorizationError(
                detail=f"Action '{action}' is forbidden for role {current_user.role}"
            )
        return current_user

    return dependency
