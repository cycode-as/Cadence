"""One-time, fail-closed CLI bootstrap for the initial CADENCE CO administrator.

Usage (interactive on production shell, e.g. Render):
    python -m database.bootstrap_admin

Safeguards:
- Creates ONLY 1 Unit, 1 CO User, 1 RoleAssignment, and 1 AuditLog.
- Prompts for password interactively via getpass (never accepts password flags).
- Verifies empty user/org state before writing and aborts on any existing
  users or conflicting organizational records (safe & idempotent-fail on re-run).
- Executes inside a single atomic transaction with full rollback on error.
- Hashes password with Argon2id; leaves mfa_enabled=False and totp_secret=None
  so mandatory TOTP MFA setup is enforced at /mfa/setup on first browser login.
"""

from __future__ import annotations

import getpass
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from argon2 import PasswordHasher
from dotenv import dotenv_values
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session, sessionmaker

from database.base import new_uuid
from database.config import normalize_database_url
from database.models import (
    AuditLog,
    Company,
    Contingent,
    Role,
    RoleAssignment,
    ScopeType,
    Squad,
    Unit,
    User,
)

MIN_PASSWORD_LENGTH = 12
FORBIDDEN_EMAIL_DOMAINS = ("cadence.test", "example.com", "example.org", "test.local")
PLACEHOLDER_PASSWORDS = {
    "",
    "REPLACE_WITH_LOCAL_DEMO_PASSWORD",
    "CadenceDemo@123",
    "CadencePass123!",
    "password",
    "changeme",
    "change-me",
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_argon2 = PasswordHasher()


class BootstrapError(RuntimeError):
    """Raised when pre-flight checks fail or bootstrap input is invalid."""


def _validate_inputs(
    *,
    unit_name: str,
    unit_code: str,
    full_name: str,
    email: str,
    password: str,
    password_confirm: str,
) -> tuple[str, str, str, str, str]:
    clean_unit_name = unit_name.strip()
    clean_unit_code = unit_code.strip().upper()
    clean_full_name = full_name.strip()
    clean_email = email.strip().lower()

    if len(clean_unit_name) < 3 or len(clean_unit_name) > 120:
        raise BootstrapError("Unit name must be between 3 and 120 characters.")
    if len(clean_unit_code) < 2 or len(clean_unit_code) > 32:
        raise BootstrapError("Unit code must be between 2 and 32 characters.")
    if len(clean_full_name) < 2 or len(clean_full_name) > 150:
        raise BootstrapError("Administrator full name must be between 2 and 150 characters.")
    if not _EMAIL_RE.match(clean_email):
        raise BootstrapError("Invalid administrator email format.")

    domain = clean_email.split("@", 1)[1]
    if domain in FORBIDDEN_EMAIL_DOMAINS:
        raise BootstrapError(
            f"Refusing demo/example email domain '{domain}' for production admin."
        )

    if not password or password in PLACEHOLDER_PASSWORDS:
        raise BootstrapError("Refusing empty or placeholder administrator password.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise BootstrapError(
            f"Administrator password must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    if password != password_confirm:
        raise BootstrapError("Administrator passwords do not match.")

    return clean_unit_name, clean_unit_code, clean_full_name, clean_email, password


def _verify_clean_database_state(db: Session) -> None:
    """Verify database has no existing users or conflicting organizational rows."""
    checks: list[tuple[str, object]] = [
        ("user", User),
        ("unit", Unit),
        ("contingent", Contingent),
        ("company", Company),
        ("squad", Squad),
        ("role_assignment", RoleAssignment),
    ]
    non_empty: list[str] = []
    for table_label, model in checks:
        count = db.scalar(select(func.count()).select_from(model)) or 0
        if count > 0:
            non_empty.append(f"{table_label}={count}")

    if non_empty:
        raise BootstrapError(
            "Database already contains existing records ("
            + ", ".join(non_empty)
            + "). Aborting bootstrap without making any changes."
        )


def bootstrap_initial_admin(
    db: Session,
    *,
    unit_name: str,
    unit_code: str,
    full_name: str,
    email: str,
    password: str,
    password_confirm: str,
) -> dict[str, str]:
    """Atomically verify DB state and create the initial Unit and CO administrator."""
    clean_unit_name, clean_unit_code, clean_full_name, clean_email, valid_password = (
        _validate_inputs(
            unit_name=unit_name,
            unit_code=unit_code,
            full_name=full_name,
            email=email,
            password=password,
            password_confirm=password_confirm,
        )
    )

    try:
        _verify_clean_database_state(db)

        unit = Unit(
            id=new_uuid(),
            name=clean_unit_name,
            code=clean_unit_code,
        )
        db.add(unit)
        db.flush()

        co_user = User(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=None,
            email=clean_email,
            full_name=clean_full_name,
            phone=None,
            password_hash=_argon2.hash(valid_password),
            role=Role.CO,
            is_active=True,
            must_change_password=False,
            totp_secret=None,
            mfa_enabled=False,
        )
        db.add(co_user)
        db.flush()

        assignment = RoleAssignment(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=None,
            user_id=co_user.id,
            role=Role.CO,
            scope_type=ScopeType.BATTALION,
            scope_id=unit.id,
            assigned_by_id=co_user.id,
            is_active=True,
        )
        db.add(assignment)

        audit = AuditLog(
            id=new_uuid(),
            unit_id=unit.id,
            contingent_id=None,
            actor_id=co_user.id,
            action="BOOTSTRAP_CO_CREATED",
            entity_type="User",
            entity_id=co_user.id,
            before_data=None,
            after_data={
                "email": clean_email,
                "role": Role.CO.value,
                "unit_id": unit.id,
                "unit_code": clean_unit_code,
            },
            reason="Initial production CO administrator bootstrap",
        )
        db.add(audit)
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "unit_id": unit.id,
        "unit_name": unit.name,
        "unit_code": unit.code or clean_unit_code,
        "user_id": co_user.id,
        "email": co_user.email,
        "role": Role.CO.value,
    }


def _local_dotenv_database_urls() -> set[str]:
    """Collect DATABASE_URL values present in local .env files to prevent accidental use."""
    repo_root = Path(__file__).resolve().parents[1]
    candidates = (
        Path.cwd() / ".env",
        repo_root / ".env",
        repo_root / "backend" / ".env",
    )
    urls: set[str] = set()
    for env_path in candidates:
        if env_path.is_file():
            val = dotenv_values(env_path).get("DATABASE_URL")
            if isinstance(val, str) and val.strip():
                urls.add(val.strip())
    return urls


def resolve_production_database_url(database_url: str | None = None) -> str:
    """Validate and normalize an explicitly supplied PostgreSQL DATABASE_URL.

    Rejects missing URLs, local .env values, SQLite, and all non-PostgreSQL dialects.
    Never logs or exposes credentials in error messages.
    """
    if database_url is not None:
        raw = database_url.strip()
        if not raw:
            raise BootstrapError("Explicitly supplied DATABASE_URL must not be empty.")
    else:
        env_raw = os.environ.get("DATABASE_URL")
        raw = env_raw.strip() if isinstance(env_raw, str) else ""
        if not raw:
            raise BootstrapError(
                "DATABASE_URL is not set. Explicitly supply a production PostgreSQL DATABASE_URL."
            )
        if raw in _local_dotenv_database_urls():
            raise BootstrapError(
                "Refusing DATABASE_URL from a local .env file. "
                "Explicitly supply the production PostgreSQL DATABASE_URL."
            )

    normalized = normalize_database_url(raw)
    try:
        parsed = make_url(normalized)
    except ArgumentError as exc:
        raise BootstrapError("Invalid DATABASE_URL format.") from exc

    backend = parsed.get_backend_name()
    if backend != "postgresql":
        raise BootstrapError(
            f"Refusing non-PostgreSQL DATABASE_URL (backend='{backend}'). "
            "Only PostgreSQL is permitted for production bootstrap."
        )

    return normalized


def run_interactive(
    *,
    input_fn: Callable[[str], str] = input,
    getpass_fn: Callable[[str], str] = getpass.getpass,
    session_factory: Callable[[], Session] | None = None,
    database_url: str | None = None,
) -> dict[str, str]:
    """Prompt interactively (using getpass for secrets) and bootstrap the initial CO."""
    owned_engine = None
    if session_factory is None:
        pg_url = resolve_production_database_url(database_url)
        owned_engine = create_engine(pg_url, pool_pre_ping=True)
        if owned_engine.dialect.name != "postgresql":
            owned_engine.dispose()
            raise BootstrapError(
                f"Refusing non-PostgreSQL database dialect '{owned_engine.dialect.name}'."
            )
        session_factory = sessionmaker(
            bind=owned_engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

    try:
        # Run pre-flight check before prompting so a second run fails immediately.
        with session_factory() as check_db:
            _verify_clean_database_state(check_db)

        unit_name = input_fn("Battalion / Unit Name (e.g. 1st NCC Battalion): ")
        unit_code = input_fn("Unit Code (e.g. BN-01): ")
        full_name = input_fn("CO Administrator Full Name: ")
        email = input_fn("CO Administrator Email: ")
        password = getpass_fn("CO Password (min 12 chars, input hidden): ")
        password_confirm = getpass_fn("Confirm CO Password (input hidden): ")

        with session_factory() as db:
            return bootstrap_initial_admin(
                db,
                unit_name=unit_name,
                unit_code=unit_code,
                full_name=full_name,
                email=email,
                password=password,
                password_confirm=password_confirm,
            )
    finally:
        if owned_engine is not None:
            owned_engine.dispose()


def main() -> int:
    """CLI entrypoint for `python -m database.bootstrap_admin`."""
    try:
        result = run_interactive()
    except BootstrapError as exc:
        print(f"BOOTSTRAP ABORTED: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nBOOTSTRAP CANCELLED.", file=sys.stderr)
        return 130

    print(
        "CADENCE initial CO bootstrap succeeded: "
        f"unit_code={result['unit_code']}, email={result['email']}, role={result['role']}. "
        "Sign in via /login to complete mandatory TOTP MFA enrollment (/mfa/setup)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
