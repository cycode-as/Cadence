"""Pydantic schemas for Camps and Training."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class CampCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    camp_type: str = Field(default="ATC", max_length=32)
    location: str = Field(min_length=2, max_length=255)
    start_date: date
    end_date: date
    capacity: int = Field(default=50, ge=1, le=2000)
    eligibility_notes: str | None = None
    contingent_id: str | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)


class CampApplyRequest(BaseModel):
    notes: str | None = None


class CampNominateRequest(BaseModel):
    cadet_id: str
    notes: str | None = None


class CampDecisionRequest(BaseModel):
    status: str = Field(pattern="^(APPROVED|REJECTED|ATTENDED)$")
    notes: str | None = None


class TrainingSessionCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    category: str = Field(default="DRILL", max_length=32)
    topic: str | None = None
    session_date: date
    instructor_name: str | None = None
    location: str | None = None
    squad_id: str | None = None
    company_id: str | None = None


class TrainingParticipationRequest(BaseModel):
    cadet_id: str
    attended: bool = True
    assessment_score: float | None = Field(default=None, ge=0.0, le=100.0)
    remarks: str | None = None
