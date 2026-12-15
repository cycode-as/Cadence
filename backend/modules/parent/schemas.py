"""Pydantic schemas for Parent / Guardian Portal & Privacy Controls."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

VISIBILITY_SECTIONS = (
    "ATTENDANCE",
    "LEAVE",
    "ACADEMICS",
    "TRAINING",
    "CAMPS",
    "ACHIEVEMENTS",
    "RANK",
    "DISCIPLINE",
    "WELFARE",
)


class GuardianProvisionRequest(BaseModel):
    parent_name: str = Field(min_length=2, max_length=120)
    parent_email: EmailStr
    cadet_id: str = Field(min_length=1)
    relationship_label: Literal["MOTHER", "FATHER", "GUARDIAN", "OTHER"] = "GUARDIAN"


class VisibilityUpdateRequest(BaseModel):
    section: str = Field(min_length=2, max_length=32)
    level: Literal["HIDDEN", "SUMMARY", "FULL"]
    ceiling: Literal["HIDDEN", "SUMMARY", "FULL"] | None = None


class ConsentRequestCreate(BaseModel):
    cadet_id: str = Field(min_length=1)
    consent_type: Literal["CAMP", "TRAVEL", "MEDICAL", "GENERAL"] = "GENERAL"
    title: str = Field(min_length=3, max_length=200)
    details: str | None = Field(default=None, max_length=2000)
    deadline: date | None = None


class ConsentRespondRequest(BaseModel):
    decision: Literal["APPROVED", "DECLINED"]
    response_notes: str | None = Field(default=None, max_length=1000)
