"""
Read-Only PostgreSQL Live State Auditor — Project Nirmaan (Phase 2B.8.1B.2.1)
=============================================================================

Performs non-destructive, strictly read-only inspection of PostgreSQL 16 databases:
- nirmaan_staging (Authoritative baseline)
- nirmaan_etl_validation (Validation target)

Reports:
1. Database existence, owner, encoding, size.
2. Alembic migration head in alembic_version table.
3. Tables in public schema (count, names).
4. Append-only triggers and trigger functions.
5. Exact record counts across all 16 application tables.

Safety Guarantee:
Executes ONLY SELECT queries with autocommit. Zero DDL, zero DML, zero mutations.
"""

from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL

EXPECTED_APPLICATION_TABLES = (
    "activities",
    "users",
    "firebase_identities",
    "child_profiles",
    "child_support_contexts",
    "child_goals",
    "adaptive_recommendations",
    "child_assignments",
    "assignment_history",
    "activity_sessions",
    "session_processed_events",
    "attempts",
    "baseline_assessments",
    "assessments",
    "provisioning_operations",
    "audit_logs",
)


def inspect_database_details(
    admin_url_template: URL,
    dbname: str,
) -> Dict[str, Any]:
    """Inspect an individual database in read-only mode."""
    target_url = admin_url_template.set(database=dbname)
    engine = create_engine(target_url, isolation_level="AUTOCOMMIT", future=True)
    report: Dict[str, Any] = {"database": dbname, "exists": True}

    try:
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY;"))

            # 1. Database metadata
            meta_row = conn.execute(
                text("""
                SELECT
                    current_user,
                    pg_encoding_to_char(encoding),
                    pg_size_pretty(pg_database_size(current_database()))
                FROM pg_database
                WHERE datname = current_database();
                """)
            ).fetchone()
            report["connected_user"] = meta_row[0]
            report["encoding"] = meta_row[1]
            report["size"] = meta_row[2]

            # 2. Public base tables
            tbl_rows = conn.execute(
                text("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                ORDER BY table_name;
                """)
            ).fetchall()
            tables = [r[0] for r in tbl_rows]
            report["tables"] = tables
            report["table_count"] = len(tables)

            # 3. Alembic revision
            if "alembic_version" in tables:
                rev = conn.scalar(text("SELECT version_num FROM alembic_version;"))
                report["alembic_revision"] = rev
            else:
                report["alembic_revision"] = "<no alembic_version table>"

            # 4. Triggers
            trg_rows = conn.execute(
                text("""
                SELECT tgname, relname, tgenabled
                FROM pg_trigger t
                JOIN pg_class c ON t.tgrelid = c.oid
                JOIN pg_namespace n ON c.relnamespace = n.oid
                WHERE n.nspname = 'public'
                  AND tgname IN ('trg_audit_logs_append_only', 'trg_assignment_history_append_only');
                """)
            ).fetchall()
            report["triggers"] = {r[0]: {"table": r[1], "status": "ENABLED" if r[2] == "O" else r[2]} for r in trg_rows}

            # 5. Row counts across all application tables
            row_counts: Dict[str, int] = {}
            for tbl in EXPECTED_APPLICATION_TABLES:
                if tbl in tables:
                    cnt = conn.scalar(text(f'SELECT count(*) FROM public."{tbl}";'))
                    row_counts[tbl] = cnt
                else:
                    row_counts[tbl] = -1  # Table missing
            report["row_counts"] = row_counts
            report["total_application_rows"] = sum(v for v in row_counts.values() if v >= 0)

    except Exception as exc:
        report["error"] = str(exc).splitlines()[0]
    finally:
        engine.dispose()

    return report


def run_inspection(
    pg_password: Optional[str] = None,
    interactive: bool = True,
) -> int:
    """Run full PostgreSQL state audit."""
    print("=" * 70)
    print("NIRMAAN POSTGRESQL 16 LIVE STATE AUDITOR (READ-ONLY)")
    print("=" * 70)
    print("Host:     127.0.0.1:5432")
    print("Mode:     STRICTLY READ-ONLY (Zero mutations / Zero DDL)")
    print("-" * 70)

    admin_pass = pg_password or os.environ.get("NIRMAAN_PG_PASSWORD") or os.environ.get("PGPASSWORD")
    if not admin_pass:
        if not interactive:
            print("[-] FAIL-CLOSED: Non-interactive execution requires password parameter or NIRMAAN_PG_PASSWORD.")
            return 1
        try:
            admin_pass = getpass.getpass("Enter password for PostgreSQL administrator ('postgres'): ")
        except (KeyboardInterrupt, EOFError):
            print("\n[-] Operation cancelled by user.")
            return 1

    if not admin_pass or not admin_pass.strip():
        print("[-] Error: Password cannot be empty.")
        return 1

    admin_pass = admin_pass.strip()

    base_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_pass,
        host="127.0.0.1",
        port=5432,
        database="postgres",
    )

    # 1. Connect to postgres database to list existing databases
    print("\n[+] Querying PostgreSQL cluster catalog...")
    try:
        engine_cluster = create_engine(base_url, isolation_level="AUTOCOMMIT", future=True)
        with engine_cluster.connect() as conn:
            dbs = conn.execute(
                text("""
                SELECT datname, pg_get_userbyid(datdba), pg_size_pretty(pg_database_size(datname))
                FROM pg_database
                WHERE datname NOT LIKE 'template%'
                ORDER BY datname;
                """)
            ).fetchall()
            existing_dbs = {r[0]: {"owner": r[1], "size": r[2]} for r in dbs}

            ver = conn.scalar(text("SELECT version();"))
            print(f"[+] Server Version: {ver.splitlines()[0]}")
            print(f"[+] Databases found: {', '.join(sorted(existing_dbs.keys()))}\n")
        engine_cluster.dispose()
    except Exception as exc:
        print(f"[-] Connection failed: {exc}")
        return 1

    # 2. Inspect nirmaan_staging
    print("-" * 70)
    print("DATABASE: nirmaan_staging (Authoritative Staging Baseline)")
    print("-" * 70)
    if "nirmaan_staging" in existing_dbs:
        stg_meta = existing_dbs["nirmaan_staging"]
        print(f"  Owner:              {stg_meta['owner']}")
        print(f"  Size:               {stg_meta['size']}")
        stg_report = inspect_database_details(base_url, "nirmaan_staging")
        if "error" in stg_report:
            print(f"  [-] Error reading database: {stg_report['error']}")
        else:
            print(f"  Table Count:        {stg_report['table_count']} (Expected: 17)")
            print(f"  Alembic Head:       {stg_report['alembic_revision']}")
            print(f"  Triggers:           {', '.join(stg_report['triggers'].keys())}")
            print(f"  Total App Records:  {stg_report['total_application_rows']} rows (Expected: 0 in baseline)")
            if stg_report["total_application_rows"] > 0:
                print("  Non-zero tables:")
                for tbl, cnt in stg_report["row_counts"].items():
                    if cnt > 0:
                        print(f"    - {tbl}: {cnt} rows")
            else:
                print("  Status:             CLEAN EMPTY BASELINE (0 rows across all 16 application tables)")
    else:
        print("  [-] nirmaan_staging is NOT PRESENT in pg_database.")

    # 3. Inspect nirmaan_etl_validation
    print("\n" + "-" * 70)
    print("DATABASE: nirmaan_etl_validation (Validation Target)")
    print("-" * 70)
    if "nirmaan_etl_validation" in existing_dbs:
        val_meta = existing_dbs["nirmaan_etl_validation"]
        print(f"  Owner:              {val_meta['owner']}")
        print(f"  Size:               {val_meta['size']}")
        val_report = inspect_database_details(base_url, "nirmaan_etl_validation")
        if "error" in val_report:
            print(f"  [-] Error reading database: {val_report['error']}")
        else:
            print(f"  Table Count:        {val_report['table_count']}")
            print(f"  Alembic Head:       {val_report['alembic_revision']}")
            print(f"  Triggers:           {', '.join(val_report['triggers'].keys())}")
            print(f"  Total App Records:  {val_report['total_application_rows']} rows")
            if val_report["total_application_rows"] > 0:
                print("  Committed Table Rows:")
                for tbl, cnt in val_report["row_counts"].items():
                    print(f"    - {tbl:<28}: {cnt:4d} rows")
            else:
                print("  Status:             CLEAN EMPTY BASELINE (0 rows across all 16 application tables)")
    else:
        print("  Status:             ABSENT (Database has not yet been created in pg_database)")

    print("\n" + "=" * 70)
    print("STATUS: READ-ONLY AUDIT COMPLETE")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read-only PostgreSQL State Auditor.")
    parser.add_argument("--pg-password", help="Password for PostgreSQL 'postgres' administrator (optional).")
    parser.add_argument("--non-interactive", action="store_true", help="Run without interactive prompt.")
    args = parser.parse_args()

    sys.exit(
        run_inspection(
            pg_password=args.pg_password,
            interactive=not args.non_interactive,
        )
    )

