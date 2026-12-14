"""Pydantic schemas for Stores & Inventory."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class InventoryItemCreateRequest(BaseModel):
    item_name: str = Field(min_length=2, max_length=150)
    category: Literal["UNIFORM", "FOOTWEAR", "EQUIPMENT", "STATIONERY", "OTHER"] = "UNIFORM"
    size: str | None = Field(default=None, max_length=32)
    total_qty: int = Field(ge=0, le=100000)
    low_stock_threshold: int = Field(default=5, ge=0, le=10000)
    contingent_id: str | None = None


class InventoryRestockRequest(BaseModel):
    delta_qty: int = Field(ge=1, le=50000)


class InventoryIssueCreateRequest(BaseModel):
    item_id: str = Field(min_length=1)
    cadet_id: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=1, le=500)
    issued_date: date | None = None
    remarks: str | None = Field(default=None, max_length=500)


class InventoryReturnRequest(BaseModel):
    status: Literal["RETURNED", "LOST"] = "RETURNED"
    remarks: str | None = Field(default=None, max_length=500)
