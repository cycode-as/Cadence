"""Pydantic schemas for Events & Community Service."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class EventCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    event_type: Literal["CEREMONY", "SEMINAR", "COMPETITION", "PARADE", "WORKSHOP"] = "CEREMONY"
    event_date: date
    location: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    capacity: int = Field(default=100, ge=1, le=5000)
    contingent_id: str | None = None


class EventAttendanceRequest(BaseModel):
    cadet_id: str = Field(min_length=1)
    status: Literal["REGISTERED", "ATTENDED", "CANCELLED"] = "ATTENDED"


class ServiceActivityCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    activity_type: Literal[
        "AWARENESS", "BLOOD_DONATION", "CLEANLINESS", "PLANTATION", "DISASTER_RELIEF"
    ] = "AWARENESS"
    activity_date: date
    location: str = Field(min_length=2, max_length=200)
    default_hours: float = Field(default=4.0, gt=0, le=24)
    description: str | None = Field(default=None, max_length=2000)
    contingent_id: str | None = None


class ServiceLogRequest(BaseModel):
    cadet_id: str | None = None
    hours: float = Field(gt=0, le=24)
    remarks: str | None = Field(default=None, max_length=500)
