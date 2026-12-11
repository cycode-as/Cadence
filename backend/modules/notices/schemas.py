"""Pydantic schemas for Notices management."""

from datetime import datetime
from typing import Any

from database.models import ScopeType
from pydantic import BaseModel, ConfigDict, Field, model_validator


class NoticeCreateRequest(BaseModel):
    """Payload to create a new notice."""

    title: str = Field(min_length=3, max_length=200)
    content: str | None = None
    body: str | None = None
    target_squad_id: str | None = None
    target_scope_type: ScopeType | str | None = None
    target_scope_id: str | None = None
    is_published: bool = True
    is_public: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def unify_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "content" in data and "body" not in data:
                data["body"] = data["content"]
            elif "body" in data and "content" not in data:
                data["content"] = data["body"]
            if "is_public" in data and "is_published" not in data:
                data["is_published"] = data["is_public"]
            elif "is_published" in data and "is_public" not in data:
                data["is_public"] = data["is_published"]
            if data.get("target_squad_id"):
                data["target_squad_id"] = str(data["target_squad_id"])
        return data

    @model_validator(mode="after")
    def validate_content_presence(self):
        text = self.content or self.body
        if not text or len(text) < 5:
            raise ValueError("content or body must be at least 5 characters")
        return self


class NoticeUpdateRequest(BaseModel):
    """Payload to update an existing notice."""

    title: str | None = Field(None, min_length=3, max_length=200)
    content: str | None = None
    body: str | None = None
    target_squad_id: str | None = None
    is_published: bool | None = None
    is_public: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def unify_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "content" in data and "body" not in data:
                data["body"] = data["content"]
            elif "body" in data and "content" not in data:
                data["content"] = data["body"]
            if "is_public" in data and "is_published" not in data:
                data["is_published"] = data["is_public"]
            elif "is_published" in data and "is_public" not in data:
                data["is_public"] = data["is_published"]
            if data.get("target_squad_id"):
                data["target_squad_id"] = str(data["target_squad_id"])
        return data


class NoticeResponse(BaseModel):
    """Notice response payload."""

    id: str
    unit_id: str
    target_squad_id: str | None = None
    target_scope_type: str | None = None
    target_scope_id: str | None = None
    title: str
    content: str
    body: str | None = None
    author_id: str
    author_name: str | None = None
    is_published: bool
    is_public: bool | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
