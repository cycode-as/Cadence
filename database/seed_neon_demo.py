import os
import getpass
import argparse

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from database.config import normalize_database_url
from database.seed_test_org import seed_test_organization

EXPECTED_HOST = "ep-flat-river-bi5hj1lz.c-5.ap-southeast-1.aws.neon.tech"
EXPECTED_DB = "neondb"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm", required=True)
    args = parser.parse_args()

    if args.confirm != "SEED-CADENCE-DEMO-NEON":
        raise SystemExit("Confirmation failed.")

    raw = os.environ.get("DATABASE_URL")
    if not raw:
        raise SystemExit("DATABASE_URL missing.")

    url = make_url(normalize_database_url(raw))

    if (url.host or "").lower() != EXPECTED_HOST:
        raise SystemExit("STOP: Database host does not match verified demo Neon.")
    if url.database != EXPECTED_DB:
        raise SystemExit("STOP: Database name mismatch.")
    if url.get_backend_name() != "postgresql":
        raise SystemExit("STOP: PostgreSQL required.")

    password = getpass.getpass("Set demo account password (hidden): ")
    confirm = getpass.getpass("Confirm demo password: ")

    if password != confirm or len(password) < 12:
        raise SystemExit("Passwords do not match or are shorter than 12 characters.")

    engine = create_engine(url, pool_pre_ping=True)

    try:
        inspector = inspect(engine)
        tables = [
            t for t in inspector.get_table_names()
            if t != "alembic_version"
        ]

        with engine.connect() as conn:
            nonempty = []
            for table in tables:
                count = conn.execute(
                    text(f'SELECT COUNT(*) FROM "{table}"')
                ).scalar_one()
                if count:
                    nonempty.append((table, count))

        if nonempty:
            raise SystemExit(f"STOP: Database is not empty: {nonempty}")

        print(f"Verified Neon database: {url.database}")
        print(f"Empty application tables: {len(tables)}")
        print("Creating demo organization...")

        factory = sessionmaker(bind=engine, autoflush=False)
        with factory() as db:
            summary = seed_test_organization(
                db,
                test_password=password,
                unit_code="22PBBN-DEMO",
                unit_name="22 PB BN NCC (Demo)",
                force_password_change=False,
            )

        print("\nDEMO SEED COMPLETE")
        for key, value in summary.items():
            print(f"{key}: {value}")

    finally:
        engine.dispose()

if __name__ == "__main__":
    main()