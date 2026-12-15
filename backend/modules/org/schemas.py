"""Pydantic schemas for Organization, Cadets/Roster, Exam Resources, Audit, and Bell."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from database.models.enums import ExamLevel, Rank, Role
from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_optional_id(val: str | None) -> str | None:
    if val is None:
        return None
    cleaned = val.strip()
    return cleaned or None


class OrgNodeCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    parent_id: str | None = None


class CadetCreateRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: str = Field(min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def validate_email_syntax(cls, v: str) -> str:
        clean = v.strip().lower()
        if "@" not in clean or "." not in clean.split("@", 1)[-1]:
            raise ValueError("Invalid email address format")
        return clean
    phone: str | None = None
    cadet_no: str = Field(min_length=3, max_length=32)
    rank: Rank = Rank.CADET
    division: str | None = "SD"
    squad_id: str
    enrollment_date: date | None = None
    guardian_name: str | None = None
    guardian_phone: str | None = None


class RankUpdateRequest(BaseModel):
    rank: Rank
    reason: str | None = None


class RoleUpdateRequest(BaseModel):
    role: Role
    scope_id: str | None = None


class UserCreateRequest(BaseModel):
    """Payload for CO/ANO user account provisioning."""

    full_name: str = Field(min_length=2, max_length=150)
    email: str = Field(min_length=3, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    role: Role
    contingent_id: str | None = None
    company_id: str | None = None
    squad_id: str | None = None
    cadet_no: str | None = Field(default=None, max_length=32)
    rank: Rank | None = None
    division: str | None = Field(default="SD", max_length=16)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email_syntax(cls, v: str) -> str:
        clean = v.strip().lower()
        if not _EMAIL_RE.match(clean):
            raise ValueError("Invalid email address format")
        return clean

    @field_validator("phone", "contingent_id", "company_id", "squad_id", "division")
    @classmethod
    def normalize_optional_strings(cls, v: str | None) -> str | None:
        return _normalize_optional_id(v)

    @field_validator("cadet_no")
    @classmethod
    def validate_cadet_no(cls, v: str | None) -> str | None:
        cleaned = _normalize_optional_id(v)
        if cleaned is not None and len(cleaned) < 3:
            raise ValueError("Cadet number must be at least 3 characters")
        return cleaned


class UserAccountSummary(BaseModel):
    id: str
    full_name: str
    email: str
    phone: str | None = None
    role: str
    scope_type: str
    scope_id: str
    scope_name: str
    unit_id: str
    contingent_id: str | None = None
    company_id: str | None = None
    squad_id: str | None = None
    is_active: bool
    must_change_password: bool
    mfa_enabled: bool
    created_at: datetime | None = None


class UserProvisionResponse(BaseModel):
    user: UserAccountSummary
    temporary_password: str


class CadetMoveRequest(BaseModel):
    to_squad_id: str


class ExamResourceCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    description: str | None = None
    level: ExamLevel
    url: str = Field(min_length=4, max_length=1024)


class ExamResourceUpdateRequest(BaseModel):
    title: str | None = Field(None, min_length=3, max_length=255)
    description: str | None = None
    level: ExamLevel | None = None
    url: str | None = Field(None, min_length=4, max_length=1024)


class ExamResourceResponse(BaseModel):
    id: str
    title: str
    description: str | None = None
    level: str
    url: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AuditItemResponse(BaseModel):
    id: str
    timestamp: datetime
    actor: str
    action: str
    entity: str
    entity_id: str
    details: str
    reason: str | None = None
    before_data: dict[str, Any] | None = None
    after_data: dict[str, Any] | None = None
