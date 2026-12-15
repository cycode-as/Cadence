"""Pydantic schemas for authentication and authorization."""

from typing import Any

from database.models import Role
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class UserBrief(BaseModel):
    """Brief user representation for authentication responses."""

    id: str
    email: str
    full_name: str
    cadet_number: str | None = None
    rank: str | None = None
    role: str | Role
    unit_id: str | None = None
    squad_id: str | None = None
    mfa_enabled: bool = False
    must_change_password: bool = False

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def extract_from_user(cls, data: Any) -> Any:
        if hasattr(data, "id") and hasattr(data, "email"):
            cadet_profile = getattr(data, "cadet_profile", None)
            cadet_no = getattr(cadet_profile, "cadet_no", None) or getattr(
                data, "cadet_number", None
            )
            rank = getattr(cadet_profile, "rank", None) or getattr(data, "rank", None)
            if hasattr(rank, "value"):
                rank = rank.value
            squad_id = getattr(cadet_profile, "squad_id", None) or getattr(data, "squad_id", None)
            role = getattr(data, "role", None)
            return {
                "id": str(data.id),
                "email": data.email,
                "full_name": data.full_name,
                "cadet_number": str(cadet_no) if cadet_no else None,
                "rank": str(rank) if rank else None,
                "role": role,
                "unit_id": str(data.unit_id) if data.unit_id else None,
                "squad_id": str(squad_id) if squad_id else None,
                "mfa_enabled": bool(getattr(data, "mfa_enabled", False)),
                "must_change_password": bool(getattr(data, "must_change_password", False)),
            }
        return data


class LoginRequest(BaseModel):
    """User login request payload."""

    email: str = Field(min_length=3, max_length=255)
    password: str
    mfa_code: str | None = None

    @field_validator("email")
    @classmethod
    def validate_email_syntax(cls, v: str) -> str:
        clean = v.strip().lower()
        if "@" not in clean or "." not in clean.split("@", 1)[-1]:
            raise ValueError("Invalid email address format")
        return clean


class TokenResponse(BaseModel):
    """Successful authentication response containing tokens and user data."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserBrief


class RefreshTokenRequest(BaseModel):
    """Refresh token request payload (if not sent via cookie)."""

    refresh_token: str | None = None


class ChangePasswordRequest(BaseModel):
    """Password change request payload."""

    current_password: str
    new_password: str = Field(min_length=8)


class ResetPasswordRequest(BaseModel):
    """ANO/CO administrative password reset request payload."""

    user_id: str | None = None
    new_password: str = Field(min_length=8)


class MFASetupResponse(BaseModel):
    """Response containing MFA provisioning details."""

    secret: str
    provisioning_uri: str
    qr_code_data_uri: str


class MFAVerifyRequest(BaseModel):
    """Payload to verify TOTP or email OTP code."""

    code: str | None = None
    method: str | None = "totp"
