"""Compatibility package forwarding to the authoritative root database package."""

# ruff: noqa: E402
from __future__ import annotations

import os
import sys

_repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_root_db = os.path.join(_repo_root, "database")

if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

# Resolve submodules from the authoritative root database directory.
__path__ = [_root_db]
__file__ = os.path.join(_root_db, "__init__.py")

from database.base import Base
from database.config import (
    DatabaseSettings,
    get_database_url,
    normalize_database_url,
    require_database_url,
    settings,
)
from database.models import (
    ApprovalStep,
    AttendanceRecord,
    AttendanceSheet,
    AttendanceStatus,
    AuditLog,
    CadetProfile,
    Company,
    Contingent,
    ExamLevel,
    ExamResource,
    LeaveRequest,
    LeaveStatus,
    Notice,
    NoticeReceipt,
    OtpCode,
    Parade,
    Rank,
    RankHistory,
    RefreshToken,
    Role,
    RoleAssignment,
    ScopeType,
    SheetStatus,
    Squad,
    Task,
    Unit,
    User,
)
from database.session import (
    SessionLocal,
    create_db_engine,
    engine,
    get_db,
    get_engine,
    init_engine,
)

__all__ = [
    "ApprovalStep",
    "AttendanceRecord",
    "AttendanceSheet",
    "AttendanceStatus",
    "AuditLog",
    "Base",
    "CadetProfile",
    "Company",
    "Contingent",
    "DatabaseSettings",
    "ExamLevel",
    "ExamResource",
    "LeaveRequest",
    "LeaveStatus",
    "Notice",
    "NoticeReceipt",
    "OtpCode",
    "Parade",
    "Rank",
    "RankHistory",
    "RefreshToken",
    "Role",
    "RoleAssignment",
    "ScopeType",
    "SessionLocal",
    "SheetStatus",
    "Squad",
    "Task",
    "Unit",
    "User",
    "create_db_engine",
    "engine",
    "get_database_url",
    "get_db",
    "get_engine",
    "init_engine",
    "normalize_database_url",
    "require_database_url",
    "settings",
]
