"""Unit tests for one-time fail-closed initial CO administrator bootstrap."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from database.base import Base
from database.bootstrap_admin import (
    BootstrapError,
    bootstrap_initial_admin,
    resolve_production_database_url,
    run_interactive,
)
from database.models import (
    AuditLog,
    Role,
    RoleAssignment,
    ScopeType,
    Unit,
    User,
)


def _sqlite_session_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def test_bootstrap_creates_unit_co_role_and_audit_atomically():
    Session = _sqlite_session_factory()
    with Session() as db:
        res = bootstrap_initial_admin(
            db,
            unit_name="1st Karnataka NCC Bn",
            unit_code="1KAR-BN",
            full_name="Col. Vikram Rathore",
            email="CO@1KARBN.ORG",
            password="StrongProd!Password2026",
            password_confirm="StrongProd!Password2026",
        )
        assert res["unit_code"] == "1KAR-BN"
        assert res["email"] == "co@1karbn.org"
        assert res["role"] == "CO"

        assert db.scalar(select(func.count()).select_from(Unit)) == 1
        assert db.scalar(select(func.count()).select_from(User)) == 1
        assert db.scalar(select(func.count()).select_from(RoleAssignment)) == 1
        assert db.scalar(select(func.count()).select_from(AuditLog)) == 1

        user = db.scalar(select(User))
        assert user is not None
        assert user.role == Role.CO
        assert user.contingent_id is None
        assert user.password_hash.startswith("$argon2")
        assert user.mfa_enabled is False
        assert user.totp_secret is None

        ra = db.scalar(select(RoleAssignment))
        assert ra is not None
        assert ra.scope_type == ScopeType.BATTALION
        assert ra.scope_id == user.unit_id

        audit = db.scalar(select(AuditLog))
        assert audit is not None
        assert audit.action == "BOOTSTRAP_CO_CREATED"
        assert "StrongProd" not in str(audit.after_data)


def test_bootstrap_fails_safely_on_second_run_without_duplicating():
    Session = _sqlite_session_factory()
    with Session() as db:
        bootstrap_initial_admin(
            db,
            unit_name="1st Karnataka NCC Bn",
            unit_code="1KAR-BN",
            full_name="Col. Vikram Rathore",
            email="co@1karbn.org",
            password="StrongProd!Password2026",
            password_confirm="StrongProd!Password2026",
        )

        with pytest.raises(BootstrapError, match="existing records"):
            bootstrap_initial_admin(
                db,
                unit_name="2nd Unit",
                unit_code="2ND-BN",
                full_name="Another CO",
                email="co2@1karbn.org",
                password="AnotherStrongPassword!2026",
                password_confirm="AnotherStrongPassword!2026",
            )

        assert db.scalar(select(func.count()).select_from(Unit)) == 1
        assert db.scalar(select(func.count()).select_from(User)) == 1


def test_bootstrap_rejects_demo_domains_and_weak_or_mismatched_passwords():
    Session = _sqlite_session_factory()
    with Session() as db:
        with pytest.raises(BootstrapError, match="demo/example"):
            bootstrap_initial_admin(
                db,
                unit_name="1st Bn",
                unit_code="BN01",
                full_name="Admin",
                email="co@cadence.test",
                password="StrongProd!Password2026",
                password_confirm="StrongProd!Password2026",
            )

        with pytest.raises(BootstrapError, match="at least 12"):
            bootstrap_initial_admin(
                db,
                unit_name="1st Bn",
                unit_code="BN01",
                full_name="Admin",
                email="co@nccunit.org",
                password="short",
                password_confirm="short",
            )

        with pytest.raises(BootstrapError, match="do not match"):
            bootstrap_initial_admin(
                db,
                unit_name="1st Bn",
                unit_code="BN01",
                full_name="Admin",
                email="co@nccunit.org",
                password="StrongProd!Password2026",
                password_confirm="DifferentProd!Password2026",
            )

        assert db.scalar(select(func.count()).select_from(Unit)) == 0
        assert db.scalar(select(func.count()).select_from(User)) == 0


def test_run_interactive_uses_getpass_and_aborts_before_prompt_if_nonempty():
    Session = _sqlite_session_factory()
    answers = iter(["1st Bn", "BN-01", "CO Name", "co@unit.org"])
    prompts: list[str] = []

    def fake_input(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    def fake_getpass(prompt: str) -> str:
        prompts.append(prompt)
        return "VeryStrongPassphrase#99"

    res = run_interactive(
        input_fn=fake_input,
        getpass_fn=fake_getpass,
        session_factory=Session,
    )
    assert res["email"] == "co@unit.org"
    assert len(prompts) == 6

    # Second run aborts immediately during pre-flight without even prompting for password
    with pytest.raises(BootstrapError, match="existing records"):
        run_interactive(
            input_fn=lambda _: pytest.fail("Should not prompt on non-empty DB"),
            getpass_fn=lambda _: pytest.fail("Should not prompt password on non-empty DB"),
            session_factory=Session,
        )


def test_missing_database_url_is_rejected(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(BootstrapError, match="DATABASE_URL is not set"):
        resolve_production_database_url()

    with pytest.raises(BootstrapError, match="DATABASE_URL is not set"):
        run_interactive(
            input_fn=lambda _: pytest.fail("Should not prompt when DATABASE_URL is missing"),
            getpass_fn=lambda _: pytest.fail("Should not prompt when DATABASE_URL is missing"),
        )


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///./cadence.db",
        "sqlite:///:memory:",
        "sqlite+pysqlite:///./backend/cadence.db",
        "mysql+pymysql://user:secret@host:3306/cadence",
        "not-a-valid-url",
    ],
)
def test_sqlite_and_non_postgres_urls_are_rejected_without_leaking_credentials(
    monkeypatch, bad_url
):
    monkeypatch.setenv("DATABASE_URL", bad_url)
    with pytest.raises(BootstrapError) as exc_info:
        resolve_production_database_url()
    assert "secret" not in str(exc_info.value)

    with pytest.raises(BootstrapError):
        run_interactive(
            database_url=bad_url,
            input_fn=lambda _: pytest.fail("Should not prompt on invalid/SQLite URL"),
            getpass_fn=lambda _: pytest.fail("Should not prompt on invalid/SQLite URL"),
        )


def test_local_dotenv_database_url_is_refused(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "DATABASE_URL=postgresql://local:localpass@localhost:5432/local_db\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql://local:localpass@localhost:5432/local_db")

    with pytest.raises(BootstrapError, match="local .env file"):
        resolve_production_database_url()

    # Explicitly passed PostgreSQL URL is accepted and normalized
    resolved = resolve_production_database_url(
        "postgres://produser:prodpass@db.example.net:5432/cadence_prod"
    )
    assert resolved.startswith("postgresql")
    assert "cadence_prod" in resolved
