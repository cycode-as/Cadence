"""Repeatable, production-safe 95-account test organization seed utility for CADENCE.

Structure created (1 Unit -> 2 Contingents -> 4 Companies -> 8 Squads):
- 1 CO (unit-wide BATTALION RoleAssignment)
- 2 ANOs (1 per contingent, CONTINGENT RoleAssignment)
- 4 JUOs (1 per company, COMPANY RoleAssignment across 2 squads)
- 8 CADET_LEADERs (1 per squad, SQUAD RoleAssignment + CadetProfile)
- 80 CADETs (10 per squad, SELF RoleAssignment + CadetProfile)
Total: 95 User accounts, 88 CadetProfiles, 95 active RoleAssignments.

Safety:
- Never reads backend/.env automatically.
- Explicitly rejects remote PostgreSQL, Render hosts, and non-test PostgreSQL databases.
- Intended strictly for a separate SQLite or local *_test PostgreSQL database.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from typing import Any

from argon2 import PasswordHasher
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session, sessionmaker

from database.base import Base
from database.config import normalize_database_url
from database.models import (
    CadetProfile,
    Company,
    Contingent,
    Rank,
    RankHistory,
    Role,
    RoleAssignment,
    ScopeType,
    Squad,
    Unit,
    User,
)

TEST_ORG_NAMESPACE = uuid.UUID("a4b9c210-3e51-47f8-9c2d-81b6e4a90d11")
_argon2 = PasswordHasher()

FORBIDDEN_REMOTE_HOST_MARKERS = (
    "render.com",
    "amazonaws.com",
    "supabase",
    "neon.tech",
    "railway.app",
    "herokuapp.com",
    "azure.com",
)


def _seed_uuid(key: str) -> str:
    return str(uuid.uuid5(TEST_ORG_NAMESPACE, key))


def validate_test_database_url(raw_url: str | None) -> str:
    """Validate that the target URL points strictly to a separate non-production test database."""
    if not raw_url or not raw_url.strip():
        raise ValueError(
            "Explicit TEST_DATABASE_URL / --database-url is required "
            "(for example: sqlite:///./cadence_test_org.db)."
        )

    normalized = normalize_database_url(raw_url.strip())
    try:
        parsed = make_url(normalized)
    except ArgumentError as exc:
        raise ValueError("Invalid database URL format.") from exc

    backend = parsed.get_backend_name()
    if backend == "sqlite":
        return normalized

    if backend == "postgresql":
        host = (parsed.host or "").lower()
        dbname = (parsed.database or "").lower()
        if any(marker in host for marker in FORBIDDEN_REMOTE_HOST_MARKERS):
            raise ValueError(f"Refusing remote/production PostgreSQL host '{host}'.")
        if host not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError(
                f"Refusing non-local PostgreSQL host '{host}'. Only local test DBs are permitted."
            )
        if "test" not in dbname:
            raise ValueError(
                f"Refusing local PostgreSQL database '{dbname}' without 'test' in database name."
            )
        if os.getenv("CADENCE_ALLOW_LOCAL_TEST_PG") != "1":
            raise ValueError(
                "Set CADENCE_ALLOW_LOCAL_TEST_PG=1 to allow seeding a local test PostgreSQL DB."
            )
        return normalized

    raise ValueError(f"Unsupported database backend '{backend}' for test organization seeding.")


def _get_or_create_unit(db: Session, code: str, name: str) -> Unit:
    unit = db.execute(select(Unit).where(Unit.code == code)).scalar_one_or_none()
    if unit:
        return unit
    unit = Unit(id=_seed_uuid(f"unit:{code}"), name=name, code=code)
    db.add(unit)
    db.flush()
    return unit


def _get_or_create_contingent(db: Session, unit: Unit, key: str, name: str) -> Contingent:
    cid = _seed_uuid(f"contingent:{unit.code}:{key}")
    cont = db.execute(
        select(Contingent).where(Contingent.unit_id == unit.id, Contingent.name == name)
    ).scalar_one_or_none()
    if cont:
        return cont
    cont = Contingent(id=cid, unit_id=unit.id, name=name)
    db.add(cont)
    db.flush()
    return cont


def _get_or_create_company(
    db: Session, unit: Unit, contingent: Contingent, key: str, name: str
) -> Company:
    comp = db.execute(
        select(Company).where(Company.contingent_id == contingent.id, Company.name == name)
    ).scalar_one_or_none()
    if comp:
        return comp
    comp = Company(
        id=_seed_uuid(f"company:{contingent.id}:{key}"),
        unit_id=unit.id,
        contingent_id=contingent.id,
        name=name,
    )
    db.add(comp)
    db.flush()
    return comp


def _get_or_create_squad(
    db: Session, unit: Unit, contingent: Contingent, company: Company, key: str, name: str
) -> Squad:
    squad = db.execute(
        select(Squad).where(Squad.company_id == company.id, Squad.name == name)
    ).scalar_one_or_none()
    if squad:
        return squad
    squad = Squad(
        id=_seed_uuid(f"squad:{company.id}:{key}"),
        unit_id=unit.id,
        contingent_id=contingent.id,
        company_id=company.id,
        name=name,
    )
    db.add(squad)
    db.flush()
    return squad


def _ensure_user(
    db: Session,
    *,
    key: str,
    email: str,
    full_name: str,
    role: Role,
    unit_id: str,
    contingent_id: str | None,
    password_hash: str,
    must_change_password: bool = False,
) -> User:
    clean_email = email.strip().lower()
    user = db.execute(select(User).where(User.email == clean_email)).scalar_one_or_none()
    if user:
        user.full_name = full_name
        user.role = role
        user.unit_id = unit_id
        user.contingent_id = contingent_id
        user.is_active = True
        db.add(user)
        db.flush()
        return user
    user = User(
        id=_seed_uuid(f"user:{key}"),
        unit_id=unit_id,
        contingent_id=contingent_id,
        email=clean_email,
        password_hash=password_hash,
        full_name=full_name,
        role=role,
        is_active=True,
        mfa_enabled=False,
        must_change_password=must_change_password,
    )
    db.add(user)
    db.flush()
    return user


def _ensure_role_assignment(
    db: Session,
    *,
    user: User,
    role: Role,
    scope_type: ScopeType,
    scope_id: str,
    assigned_by_id: str | None,
) -> RoleAssignment:
    existing = db.execute(
        select(RoleAssignment).where(
            RoleAssignment.user_id == user.id,
            RoleAssignment.is_active.is_(True),
        )
    ).scalar_one_or_none()
    if existing:
        existing.role = role
        existing.scope_type = scope_type
        existing.scope_id = scope_id
        existing.unit_id = user.unit_id
        existing.contingent_id = user.contingent_id
        db.add(existing)
        return existing

    ra = RoleAssignment(
        id=_seed_uuid(f"ra:{user.id}:{role.value}:{scope_type.value}:{scope_id}"),
        unit_id=user.unit_id,
        contingent_id=user.contingent_id,
        user_id=user.id,
        role=role,
        scope_type=scope_type,
        scope_id=scope_id,
        assigned_by_id=assigned_by_id,
        is_active=True,
    )
    db.add(ra)
    db.flush()
    return ra


def _ensure_cadet_profile(
    db: Session,
    *,
    user: User,
    squad: Squad,
    cadet_no: str,
    rank: Rank,
    division: str,
    assigned_by_id: str,
) -> CadetProfile:
    cp = db.execute(
        select(CadetProfile).where(CadetProfile.user_id == user.id)
    ).scalar_one_or_none()
    if cp:
        cp.unit_id = squad.unit_id
        cp.contingent_id = squad.contingent_id
        cp.company_id = squad.company_id
        cp.squad_id = squad.id
        cp.rank = rank
        db.add(cp)
        return cp

    cp = CadetProfile(
        id=_seed_uuid(f"cadet:{user.id}"),
        unit_id=squad.unit_id,
        contingent_id=squad.contingent_id,
        company_id=squad.company_id,
        squad_id=squad.id,
        user_id=user.id,
        cadet_no=cadet_no,
        rank=rank,
        division=division,
    )
    db.add(cp)
    db.flush()

    db.add(
        RankHistory(
            id=_seed_uuid(f"rankhist:{cp.id}:{rank.value}"),
            unit_id=squad.unit_id,
            contingent_id=squad.contingent_id,
            cadet_id=cp.id,
            from_rank=None,
            to_rank=rank,
            changed_by_id=assigned_by_id,
            reason="Initial test organization enrollment",
        )
    )
    return cp


def seed_test_organization(
    db: Session,
    *,
    test_password: str = "DemoTestPass@2026!",
    unit_code: str = "22PBBN-TEST",
    unit_name: str = "22 PB BN NCC (Test Org)",
    force_password_change: bool = False,
) -> dict[str, Any]:
    """Idempotently seed the 95-account hierarchical test organization into `db`."""
    if len(test_password) < 12:
        raise ValueError("Test password must be at least 12 characters.")
    password_hash = _argon2.hash(test_password)

    # 1. Hierarchy: 1 Unit -> 2 Contingents -> 2 Companies/Cont -> 2 Squads/Company
    unit = _get_or_create_unit(db, code=unit_code, name=unit_name)

    cont_specs = [
        ("alpha", "Contingent Alpha", ["Alpha Coy 1", "Alpha Coy 2"]),
        ("bravo", "Contingent Bravo", ["Bravo Coy 1", "Bravo Coy 2"]),
    ]

    # 2. 1 CO
    co_user = _ensure_user(
        db,
        key="co",
        email="co.testorg@cadence.test",
        full_name="Col. Test Commander",
        role=Role.CO,
        unit_id=unit.id,
        contingent_id=None,
        password_hash=password_hash,
        must_change_password=force_password_change,
    )
    _ensure_role_assignment(
        db,
        user=co_user,
        role=Role.CO,
        scope_type=ScopeType.BATTALION,
        scope_id=unit.id,
        assigned_by_id=co_user.id,
    )

    contingents: list[Contingent] = []
    companies: list[Company] = []
    squads: list[Squad] = []
    ano_idx = 0
    juo_idx = 0
    leader_idx = 0
    cadet_idx = 0

    for c_key, c_name, comp_names in cont_specs:
        cont = _get_or_create_contingent(db, unit, c_key, c_name)
        contingents.append(cont)
        ano_idx += 1

        # 3. 1 ANO per Contingent (2 total)
        ano_user = _ensure_user(
            db,
            key=f"ano:{ano_idx}",
            email=f"ano.{ano_idx}@cadence.test",
            full_name=f"Capt. ANO {ano_idx}",
            role=Role.ANO,
            unit_id=unit.id,
            contingent_id=cont.id,
            password_hash=password_hash,
            must_change_password=force_password_change,
        )
        _ensure_role_assignment(
            db,
            user=ano_user,
            role=Role.ANO,
            scope_type=ScopeType.CONTINGENT,
            scope_id=cont.id,
            assigned_by_id=co_user.id,
        )

        for comp_i, comp_name in enumerate(comp_names, start=1):
            comp = _get_or_create_company(db, unit, cont, f"{c_key}-comp-{comp_i}", comp_name)
            companies.append(comp)
            juo_idx += 1

            # 4. 1 JUO per Company (4 total), COMPANY RoleAssignment covering both squads
            juo_user = _ensure_user(
                db,
                key=f"juo:{juo_idx}",
                email=f"juo.{juo_idx}@cadence.test",
                full_name=f"JUO Officer {juo_idx}",
                role=Role.JUO,
                unit_id=unit.id,
                contingent_id=cont.id,
                password_hash=password_hash,
                must_change_password=force_password_change,
            )
            _ensure_role_assignment(
                db,
                user=juo_user,
                role=Role.JUO,
                scope_type=ScopeType.COMPANY,
                scope_id=comp.id,
                assigned_by_id=ano_user.id,
            )

            for sq_i in (1, 2):
                sq_name = f"{comp_name} - Squad {sq_i}"
                squad = _get_or_create_squad(
                    db, unit, cont, comp, f"{c_key}-comp-{comp_i}-sq-{sq_i}", sq_name
                )
                squads.append(squad)
                leader_idx += 1

                # 5. 1 CADET_LEADER per Squad (8 total)
                ldr_user = _ensure_user(
                    db,
                    key=f"leader:{leader_idx}",
                    email=f"leader.{leader_idx}@cadence.test",
                    full_name=f"Sgt. Squad Leader {leader_idx}",
                    role=Role.CADET_LEADER,
                    unit_id=unit.id,
                    contingent_id=cont.id,
                    password_hash=password_hash,
                    must_change_password=force_password_change,
                )
                _ensure_role_assignment(
                    db,
                    user=ldr_user,
                    role=Role.CADET_LEADER,
                    scope_type=ScopeType.SQUAD,
                    scope_id=squad.id,
                    assigned_by_id=ano_user.id,
                )
                _ensure_cadet_profile(
                    db,
                    user=ldr_user,
                    squad=squad,
                    cadet_no=f"TEST-LDR-{leader_idx:03d}",
                    rank=Rank.SGT,
                    division="SD" if leader_idx % 2 == 1 else "SW",
                    assigned_by_id=ano_user.id,
                )

                # 6. 10 CADETs per Squad (80 total)
                for _ in range(10):
                    cadet_idx += 1
                    cdt_user = _ensure_user(
                        db,
                        key=f"cadet:{cadet_idx}",
                        email=f"cadet.{cadet_idx:02d}@cadence.test",
                        full_name=f"Cdt. Test Cadet {cadet_idx:02d}",
                        role=Role.CADET,
                        unit_id=unit.id,
                        contingent_id=cont.id,
                        password_hash=password_hash,
                        must_change_password=force_password_change,
                    )
                    _ensure_role_assignment(
                        db,
                        user=cdt_user,
                        role=Role.CADET,
                        scope_type=ScopeType.SELF,
                        scope_id=cdt_user.id,
                        assigned_by_id=ano_user.id,
                    )
                    _ensure_cadet_profile(
                        db,
                        user=cdt_user,
                        squad=squad,
                        cadet_no=f"TEST-CDT-{cadet_idx:03d}",
                        rank=Rank.CADET,
                        division="SD" if cadet_idx % 2 == 1 else "SW",
                        assigned_by_id=ano_user.id,
                    )

    db.commit()

    return {
        "units": db.query(Unit).filter(Unit.id == unit.id).count(),
        "contingents": db.query(Contingent).filter(Contingent.unit_id == unit.id).count(),
        "companies": db.query(Company).filter(Company.unit_id == unit.id).count(),
        "squads": db.query(Squad).filter(Squad.unit_id == unit.id).count(),
        "users": db.query(User).filter(User.unit_id == unit.id).count(),
        "co": db.query(User).filter(User.unit_id == unit.id, User.role == Role.CO).count(),
        "ano": db.query(User).filter(User.unit_id == unit.id, User.role == Role.ANO).count(),
        "juo": db.query(User).filter(User.unit_id == unit.id, User.role == Role.JUO).count(),
        "cadet_leader": db.query(User)
        .filter(User.unit_id == unit.id, User.role == Role.CADET_LEADER)
        .count(),
        "cadet": db.query(User).filter(User.unit_id == unit.id, User.role == Role.CADET).count(),
        "cadet_profiles": db.query(CadetProfile).filter(CadetProfile.unit_id == unit.id).count(),
        "role_assignments": db.query(RoleAssignment)
        .filter(RoleAssignment.unit_id == unit.id, RoleAssignment.is_active.is_(True))
        .count(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed isolated 95-account CADENCE test database.")
    parser.add_argument(
        "--database-url",
        default=os.getenv("TEST_DATABASE_URL"),
        help="Explicit test SQLite/local *_test DB URL (never production).",
    )
    parser.add_argument(
        "--password",
        default=os.getenv("CADENCE_TEST_ORG_PASSWORD", "DemoTestPass@2026!"),
        help="Test account password (min 12 chars).",
    )
    parser.add_argument(
        "--create-schema",
        action="store_true",
        help="Create ORM tables on an empty SQLite test DB before seeding.",
    )
    parser.add_argument(
        "--force-password-change",
        action="store_true",
        help="Set must_change_password=True on seeded accounts.",
    )
    args = parser.parse_args(argv)

    safe_url = validate_test_database_url(args.database_url)
    engine = create_engine(safe_url, pool_pre_ping=True)
    if args.create_schema:
        Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with session_factory() as db:
        summary = seed_test_organization(
            db,
            test_password=args.password,
            force_password_change=args.force_password_change,
        )
    print(
        "CADENCE test org seed complete:",
        ", ".join(f"{k}={v}" for k, v in summary.items()),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
