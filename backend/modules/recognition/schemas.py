"""Pydantic schemas for Achievements & Promotion Proposals."""

from __future__ import annotations

from datetime import date
from typing import Literal

from database.models import Rank
from pydantic import BaseModel, Field


class AchievementCreateRequest(BaseModel):
    cadet_id: str = Field(min_length=1)
    title: str = Field(min_length=2, max_length=200)
    category: Literal["COMMENDATION", "AWARD", "COMPETITION", "CAMP", "DRILL"] = "COMMENDATION"
    level: Literal["UNIT", "CONTINGENT", "DIRECTORATE", "NATIONAL"] = "UNIT"
    awarded_date: date
    issuer: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)


class PromotionProposalCreateRequest(BaseModel):
    cadet_id: str = Field(min_length=1)
    to_rank: Rank
    reason: str = Field(min_length=3, max_length=1500)


class PromotionDecisionRequest(BaseModel):
    decision: Literal["APPROVED", "REJECTED"]
    decision_notes: str | None = Field(default=None, max_length=1000)
