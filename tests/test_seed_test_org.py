"""Tests for the isolated 95-account test organization seed utility."""

from __future__ import annotations

import pytest
from database.base import Base
from database.models import (
    CadetProfile,
    Company,
    Contingent,
    Role,
    RoleAssignment,
    ScopeType,
    Squad,
    User,
)
from database.seed_test_org import seed_test_organization, validate_test_database_url
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def test_validate_test_database_url_rejects_production_and_requires_explicit_url(monkeypatch):
    monkeypatch.delenv("CADENCE_ALLOW_LOCAL_TEST_PG", raising=False)
    with pytest.raises(ValueError, match="Explicit TEST_DATABASE_URL"):
        validate_test_database_url(None)

    with pytest.raises(ValueError, match="remote/production"):
        validate_test_database_url("postgresql://user:pass@dpg-abc123.oregon-postgres.render.com/cadence")

    with pytest.raises(ValueError, match="non-local"):
        validate_test_database_url("postgresql://user:pass@10.0.0.5/cadence_test")

    with pytest.raises(ValueError, match="without 'test'"):
        validate_test_database_url("postgresql://user:pass@localhost:5432/cadence_prod")

    assert (
        validate_test_database_url("sqlite:///./isolated_test_org.db")
        == "sqlite:///./isolated_test_org.db"
    )


def test_seed_test_organization_structure_counts_and_idempotency(tmp_path):
    db_file = tmp_path / "cadence_test_org.db"
    safe_url = validate_test_database_url(f"sqlite:///{db_file}")
    engine = create_engine(safe_url)
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with TestingSession() as db:
        counts = seed_test_organization(db)
        assert counts == {
            "units": 1,
            "contingents": 2,
            "companies": 4,
            "squads": 8,
            "users": 95,
            "co": 1,
            "ano": 2,
            "juo": 4,
            "cadet_leader": 8,
            "cadet": 80,
            "cadet_profiles": 88,
            "role_assignments": 95,
        }

        # Verify hierarchy integrity: 2 companies per contingent, 2 squads per company
        contingents = db.query(Contingent).all()
        assert len(contingents) == 2
        for cont in contingents:
            comps = db.query(Company).filter(Company.contingent_id == cont.id).all()
            assert len(comps) == 2
            for comp in comps:
                squads = db.query(Squad).filter(Squad.company_id == comp.id).all()
                assert len(squads) == 2
                for sq in squads:
                    assert sq.contingent_id == cont.id
                    sq_cadets = (
                        db.query(CadetProfile).filter(CadetProfile.squad_id == sq.id).count()
                    )
                    assert sq_cadets == 11

        # Verify RoleAssignment scopes for every role
        juos = db.query(User).filter(User.role == Role.JUO).all()
        assert len(juos) == 4
        for j in juos:
            ra = (
                db.query(RoleAssignment)
                .filter(RoleAssignment.user_id == j.id, RoleAssignment.is_active.is_(True))
                .one()
            )
            assert ra.scope_type == ScopeType.COMPANY
            assert db.query(Company).filter(Company.id == ra.scope_id).first() is not None

        leaders = db.query(User).filter(User.role == Role.CADET_LEADER).all()
        assert len(leaders) == 8
        for ldr in leaders:
            ra = (
                db.query(RoleAssignment)
                .filter(RoleAssignment.user_id == ldr.id, RoleAssignment.is_active.is_(True))
                .one()
            )
            assert ra.scope_type == ScopeType.SQUAD
            ldr_cp = db.query(CadetProfile).filter(CadetProfile.user_id == ldr.id).one()
            assert ldr_cp.squad_id == ra.scope_id

        # Repeatable re-run must not duplicate accounts or org nodes
        second_counts = seed_test_organization(db)
        assert second_counts == counts
