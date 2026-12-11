"""Pydantic schemas for Organization, Cadets/Roster, Exam Resources, Audit, and Bell."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from database.models.enums import ExamLevel, Rank, Role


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
