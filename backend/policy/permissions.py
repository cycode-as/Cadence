"""Role-Based and Scope-Based Access Control policies for Cadence."""

from __future__ import annotations

from typing import Any

from database.models import User
from fastapi import Depends, HTTPException, status

from core.dependencies import get_current_user


class AuthorizationError(HTTPException):
    """Exception raised when an action is unauthorized."""

    def __init__(self, detail: str = "Permission denied"):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _match_id(a: Any, b: Any) -> bool:
    """Compare two identifiers supporting both UUID string and integer types."""
    if a is None or b is None:
        return False
    return str(a) == str(b)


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
    - CO and ANO have unit-wide / contingent-wide authority.
    - JUO has supervisory access within their assigned company/squads.
    - Cadet Leader has access strictly confined to their assigned squad.
    - Cadet has access strictly confined to their own cadet records.
    """
    user_role = user.role.value if hasattr(user.role, "value") else str(user.role)
    cadet_prof = getattr(user, "cadet_profile", None)
    user_squad_id = getattr(cadet_prof, "squad_id", getattr(user, "squad_id", None))

    # CO: Battalion/unit-wide authority
    if user_role in ("CO", "BATTALION"):
        if target_unit_id is not None and user.unit_id is not None:
            return _match_id(user.unit_id, target_unit_id)
        return True

    # ANO: Unit-wide administrative authority
    if user_role == "ANO":
        if target_unit_id is not None and user.unit_id is not None:
            return _match_id(user.unit_id, target_unit_id)
        return True

    # JUO: Operational supervisor within company/squad
    if user_role == "JUO":
        if target_unit_id is not None and user.unit_id is not None:
            if not _match_id(user.unit_id, target_unit_id):
                return False
        if target_squad_id is not None and user_squad_id is not None:
            return _match_id(user_squad_id, target_squad_id)
        return True

    # Leader: Squad-level access
    if user_role in ("Leader", "CADET_LEADER"):
        if target_unit_id is not None and user.unit_id is not None:
            if not _match_id(user.unit_id, target_unit_id):
                return False
        if target_squad_id is not None and user_squad_id is not None:
            return _match_id(user_squad_id, target_squad_id)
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
