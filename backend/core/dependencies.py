"""Core authentication and authorization dependencies for FastAPI endpoints."""

from collections.abc import Callable

from database.models import Role, User
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from core.database import get_db
from core.security import (
    TOKEN_TYPE_ACCESS,
    InvalidTokenError,
    TokenExpiredError,
    decode_token,
)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)

MUST_CHANGE_PASSWORD_ALLOWED_PATHS = frozenset(
    {
        "/auth/change-password",
        "/auth/logout",
        "/auth/me",
        "/auth/mfa/setup",
        "/auth/mfa/setup/confirm",
        "/auth/mfa/verify",
        "/auth/mfa/email-otp",
        "/change-password",
        "/mfa/setup",
        "/mfa/verify",
    }
)


def get_token_from_request(
    request: Request,
    header_token: str | None = Depends(oauth2_scheme),
) -> str | None:
    """Extract token from Authorization header or HTTP-only access_token cookie."""
    if header_token:
        return header_token
    cookie_token = request.cookies.get("access_token")
    if cookie_token:
        return cookie_token
    return None


def get_current_user(
    request: Request,
    token: str | None = Depends(get_token_from_request),
    db: Session = Depends(get_db),
) -> User:
    """Validate access token and return the currently authenticated user."""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_token(token, expected_type=TOKEN_TYPE_ACCESS)
    except TokenExpiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired. Please refresh your session.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    subject = payload.get("sub")
    if not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = str(subject)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is deactivated",
        )

    if getattr(user, "must_change_password", False):
        if request.url.path not in MUST_CHANGE_PASSWORD_ALLOWED_PATHS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Password change required before accessing this resource.",
            )

    return user


def require_roles(*allowed_roles: Role | str) -> Callable[[User], User]:
    """Dependency factory that checks whether the user has one of the allowed roles."""
    allowed_values = {r.value if hasattr(r, "value") else str(r) for r in allowed_roles}
    if "LEADER" in allowed_values or "Leader" in allowed_values:
        allowed_values.add("CADET_LEADER")
        allowed_values.add("Leader")
        allowed_values.add("LEADER")
    if "CADET" in allowed_values or "Cadet" in allowed_values:
        allowed_values.add("CADET")
        allowed_values.add("Cadet")

    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        user_role_val = (
            current_user.role.value
            if hasattr(current_user.role, "value")
            else str(current_user.role)
        )
        if user_role_val not in allowed_values:
            role_names = [r.value if hasattr(r, "value") else str(r) for r in allowed_roles]
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: Action requires one of roles: {role_names}",
            )
        return current_user

    return role_checker
