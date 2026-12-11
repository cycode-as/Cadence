"""Core database compatibility module forwarding to authoritative root database.session."""

# ruff: noqa: E402
from __future__ import annotations

import os
import sys

_repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

from database.session import (
    Base,
    SessionLocal,
    create_db_engine,
    engine,
    get_db,
    get_engine,
    init_engine,
)

__all__ = [
    "Base",
    "SessionLocal",
    "create_db_engine",
    "engine",
    "get_db",
    "get_engine",
    "init_engine",
]
