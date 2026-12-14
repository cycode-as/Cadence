"""Pydantic schemas for Welfare Requests & Confidential Discipline Records."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class WelfareCreateRequest(BaseModel):
    cadet_id: str | None = None
    kind: Literal["WELFARE", "GRIEVANCE", "MEDICAL_SUPPORT"] = "WELFARE"
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=5, max_length=4000)


class WelfareAssignRequest(BaseModel):
    assigned_to_id: str = Field(min_length=1)


class WelfareResolveRequest(BaseModel):
    status: Literal["IN_REVIEW", "RESOLVED", "CLOSED"] = "RESOLVED"
    resolution_notes: str = Field(min_length=3, max_length=2000)


class DisciplineCreateRequest(BaseModel):
    cadet_id: str = Field(min_length=1)
    record_type: Literal["WARNING", "COUNSELLING", "CONDUCT", "MEMORANDUM"] = "WARNING"
    incident_date: date
    description: str = Field(min_length=5, max_length=3000)
    action_taken: str | None = Field(default=None, max_length=2000)


class DisciplineResolveRequest(BaseModel):
    action_taken: str | None = Field(default=None, max_length=2000)
