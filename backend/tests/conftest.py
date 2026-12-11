"""Pytest configuration and shared fixtures for Cadence test suite."""

from collections.abc import Generator

import pytest
from database.base import Base, new_uuid
from database.models import (
    CadetProfile,
    Company,
    Contingent,
    Rank,
    Role,
    RoleAssignment,
    ScopeType,
    Squad,
    Unit,
    User,
)
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import get_db
from core.security import create_access_token, hash_password
from main import app

# In-memory SQLite engine for fast, isolated tests
TEST_DB_URL = "sqlite:///:memory:"
engine = create_engine(
    TEST_DB_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    """Create all shared tables before tests run and drop them after."""
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Provide a fresh, clean database session for each test."""
    session = TestingSessionLocal()
    yield session
    session.close()
    with engine.connect() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
        conn.commit()


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Test client overriding the get_db dependency."""

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def seed_data(db_session: Session):
    """Seed foundational Unit, Squads, and Users using authoritative shared models."""
    # 1. Shared Org hierarchy
    unit = Unit(id=new_uuid(), name="1 PB BN NCC", code="1PBBN")
    db_session.add(unit)
    db_session.flush()

    contingent = Contingent(id=new_uuid(), unit_id=unit.id, name="Contingent Alpha")
    db_session.add(contingent)
    db_session.flush()

    company = Company(
        id=new_uuid(), unit_id=unit.id, contingent_id=contingent.id, name="Company Alpha"
    )
    db_session.add(company)
    db_session.flush()

    squad1 = Squad(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        name="Alpha Squad",
    )
    squad2 = Squad(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        name="Bravo Squad",
    )
    db_session.add_all([squad1, squad2])
    db_session.flush()

    password_hash = hash_password("CadencePass123!")

    # 2. Shared Users (UUID string IDs, password_hash, Role enum)
    co = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=None,
        email="co@cadence.ncc",
        password_hash=password_hash,
        full_name="Col. R. Sharma",
        role=Role.CO,
        is_active=True,
    )
    ano = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="ano@cadence.ncc",
        password_hash=password_hash,
        full_name="Capt. V. Verma",
        role=Role.ANO,
        is_active=True,
    )
    juo = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="juo@cadence.ncc",
        password_hash=password_hash,
        full_name="JUO A. Singh",
        role=Role.JUO,
        is_active=True,
    )
    leader = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="leader@cadence.ncc",
        password_hash=password_hash,
        full_name="Sgt. K. Patel",
        role=Role.CADET_LEADER,
        is_active=True,
    )
    cadet1 = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="cadet1@cadence.ncc",
        password_hash=password_hash,
        full_name="Cdt. N. Kumar",
        role=Role.CADET,
        is_active=True,
    )
    cadet2 = User(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        email="cadet2@cadence.ncc",
        password_hash=password_hash,
        full_name="Cdt. P. Rao",
        role=Role.CADET,
        is_active=True,
    )

    db_session.add_all([co, ano, juo, leader, cadet1, cadet2])
    db_session.flush()

    # 3. CadetProfiles (linking operational details to cadet users)
    profile_juo = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        squad_id=squad1.id,
        user_id=juo.id,
        cadet_no="CADET-JUO-01",
        rank=Rank.JUO,
    )
    profile_leader = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        squad_id=squad1.id,
        user_id=leader.id,
        cadet_no="CADET-SGT-01",
        rank=Rank.SGT,
    )
    profile_cadet1 = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        squad_id=squad1.id,
        user_id=cadet1.id,
        cadet_no="CADET-CDT-01",
        rank=Rank.CADET,
    )
    profile_cadet2 = CadetProfile(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        squad_id=squad2.id,
        user_id=cadet2.id,
        cadet_no="CADET-CDT-02",
        rank=Rank.CADET,
    )
    db_session.add_all([profile_juo, profile_leader, profile_cadet1, profile_cadet2])

    # 4. Role Assignments for scoped access
    ra_leader = RoleAssignment(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        user_id=leader.id,
        role=Role.CADET_LEADER,
        scope_type=ScopeType.SQUAD,
        scope_id=squad1.id,
        is_active=True,
    )
    ra_juo = RoleAssignment(
        id=new_uuid(),
        unit_id=unit.id,
        contingent_id=contingent.id,
        user_id=juo.id,
        role=Role.JUO,
        scope_type=ScopeType.COMPANY,
        scope_id=company.id,
        is_active=True,
    )
    db_session.add_all([ra_leader, ra_juo])
    db_session.commit()

    return {
        "unit": unit,
        "contingent": contingent,
        "company": company,
        "squad1": squad1,
        "squad2": squad2,
        "co": co,
        "ano": ano,
        "juo": juo,
        "leader": leader,
        "cadet1": cadet1,
        "cadet2": cadet2,
        "profile_juo": profile_juo,
        "profile_leader": profile_leader,
        "profile_cadet1": profile_cadet1,
        "profile_cadet2": profile_cadet2,
    }


def auth_headers_for(user: User) -> dict[str, str]:
    """Helper to generate Authorization header for a given user."""
    cadet_profile = getattr(user, "cadet_profile", None)
    squad_id = getattr(cadet_profile, "squad_id", None) or getattr(user, "squad_id", None)
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    token = create_access_token(
        subject=str(user.id),
        role=role_val,
        scopes={
            "unit_id": str(user.unit_id) if user.unit_id else None,
            "squad_id": str(squad_id) if squad_id else None,
        },
    )
    return {"Authorization": f"Bearer {token}"}
