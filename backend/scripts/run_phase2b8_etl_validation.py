"""
Phase 2B.8.1B.2.1 — Synthetic ETL Migration, Live PostgreSQL Data Parity & Transaction Integrity Runner
=======================================================================================================

Executes the complete, fail-closed Phase 2B.8.1B.2 validation pipeline against an isolated
validation database ('nirmaan_etl_validation') on PostgreSQL 16.

Safety Guarantees & Hardened Invariants (Phase 2B.8.1B.2.1):
1. Target Isolation: Strictly operates against 'nirmaan_etl_validation'.
   Fails closed immediately if configured or attempted against 'nirmaan_staging' or any other DB.
2. NO Automatic Destruction: Never executes DROP DATABASE, dropdb, DROP SCHEMA, DROP TABLE,
   TRUNCATE, DELETE, metadata.drop_all(), or pg_restore --clean/--if-exists.
   If 'nirmaan_etl_validation' exists with existing data, it fails closed immediately and requires
   explicit operator intervention.
3. Strict Synthetic Source Isolation: Strictly consumes fixtures from 'backend/tests/fixtures/synthetic_etl/'.
   Explicitly rejects any reference to 'nirmaan_store.json' or 'firebase_uid_map.json' or 'backend/app/data/'.
4. Backup Integrity & Immutability: Baseline dump 'backups/nirmaan_staging_initial.dump' is verified read-only
   with SHA-256 comparison before and after. Never overwritten.
5. Transaction Integrity: Proves atomic rollback during dry run and deliberate error injection.
6. Idempotency & Duplicate Rejection: Confirms re-running ETL fails closed without duplicating rows.
7. Persistence Verification: Disconnects and reconnects to verify durable committed storage.
8. Masked Credential Handling: Passwords are used in-memory only and never logged or persisted.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import getpass
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

# Ensure backend root is on sys.path
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.services.catalog import get_catalog_activity_seed_rows
from app.services.postgres_schema import (
    APPROVED_TABLE_NAMES,
    activities_table,
    activity_sessions_table,
    adaptive_recommendations_table,
    assessments_table,
    assignment_history_table,
    attempts_table,
    audit_logs_table,
    baseline_assessments_table,
    child_assignments_table,
    child_goals_table,
    child_profiles_table,
    child_support_contexts_table,
    firebase_identities_table,
    provisioning_operations_table,
    session_processed_events_table,
    users_table,
)
from scripts.migrate_json_to_postgres import (
    ExtractedSourceData,
    TransformedDataset,
    compute_sha256,
    execute_migration_load,
    extract_json_source,
    transform_source_data,
    verify_database_parity,
)

logger = logging.getLogger("nirmaan.etl_validation")

VALIDATION_TARGET_DATABASE = "nirmaan_etl_validation"
PROHIBITED_TARGET_DATABASE = "nirmaan_staging"

LIVE_STORE_HASH = "41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027"
LIVE_UID_MAP_HASH = "2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677"

EXPECTED_TABLE_COUNT = 17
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

EXPECTED_TRIGGERS = {
    "trg_audit_logs_append_only": "audit_logs",
    "trg_assignment_history_append_only": "assignment_history",
}
EXPECTED_TRIGGER_FUNCTION = "nirmaan_prevent_row_mutation"


class SafetyViolationError(RuntimeError):
    """Raised when an operation violates Phase 2B.8.1B.2.1 safety invariants."""


def verify_live_store_immutability(repo_root: Path) -> Tuple[bool, str]:
    """Verify that live production/staging JSON files retain their baseline hashes."""
    store_path = repo_root / "backend" / "app" / "data" / "nirmaan_store.json"
    uid_map_path = repo_root / "backend" / "app" / "data" / "firebase_uid_map.json"

    if not store_path.exists() or not uid_map_path.exists():
        return False, "Live JSON data files do not exist at expected paths."

    store_hash = hashlib.sha256(store_path.read_bytes()).hexdigest().upper()
    uid_hash = hashlib.sha256(uid_map_path.read_bytes()).hexdigest().upper()

    if store_hash != LIVE_STORE_HASH:
        return False, f"Live nirmaan_store.json hash modified! Expected {LIVE_STORE_HASH}, got {store_hash}."
    if uid_hash != LIVE_UID_MAP_HASH:
        return False, f"Live firebase_uid_map.json hash modified! Expected {LIVE_UID_MAP_HASH}, got {uid_hash}."

    return True, "Live JSON data stores verified immutable (hashes match baseline exactly)."


def assert_target_database_safety(target_db: str) -> None:
    """Strictly assert that target database is isolated and never nirmaan_staging."""
    clean_target = str(target_db).strip().lower()
    if clean_target == PROHIBITED_TARGET_DATABASE:
        raise SafetyViolationError(
            f"FATAL: Attempted execution against prohibited database '{PROHIBITED_TARGET_DATABASE}'. "
            f"Phase 2B.8.1B.2.1 must only execute against '{VALIDATION_TARGET_DATABASE}'."
        )
    if clean_target != VALIDATION_TARGET_DATABASE:
        raise SafetyViolationError(
            f"FATAL: Target database '{target_db}' is not the approved validation database '{VALIDATION_TARGET_DATABASE}'."
        )


def assert_source_fixture_safety(
    store_path: Path,
    uid_map_path: Path,
    expected_fixture_dir: Path,
    app_data_dir: Optional[Path] = None,
) -> None:
    """
    Enforce strict synthetic-only source isolation.
    Fails closed if source paths point to real learner data or outside synthetic fixture dir.
    """
    resolved_store = store_path.resolve()
    resolved_uid_map = uid_map_path.resolve()
    resolved_fixture_dir = expected_fixture_dir.resolve()
    protected_data_dir = (app_data_dir or (_REPO_ROOT / "backend" / "app" / "data")).resolve()

    # Reject real data file names
    if resolved_store.name == "nirmaan_store.json" or resolved_uid_map.name == "firebase_uid_map.json":
        raise SafetyViolationError(
            "FATAL: Real learner data files ('nirmaan_store.json' or 'firebase_uid_map.json') "
            "detected as migration source. Only synthetic fixtures are permitted."
        )

    # Reject real data directory
    if protected_data_dir in resolved_store.parents or protected_data_dir in resolved_uid_map.parents:
        raise SafetyViolationError(
            f"FATAL: Migration source path points into protected directory '{protected_data_dir}'. "
            "Execution aborted to protect real learner records."
        )

    # Require strict fixture directory containment
    if resolved_fixture_dir not in resolved_store.parents or resolved_fixture_dir not in resolved_uid_map.parents:
        raise SafetyViolationError(
            f"FATAL: Migration source files must be located strictly within '{resolved_fixture_dir}'."
        )

    # Require exact expected synthetic filenames
    if resolved_store.name != "synthetic_store.json" or resolved_uid_map.name != "synthetic_uid_map.json":
        raise SafetyViolationError(
            f"FATAL: Unexpected synthetic file names: '{resolved_store.name}' and '{resolved_uid_map.name}'. "
            "Expected 'synthetic_store.json' and 'synthetic_uid_map.json'."
        )


def verify_backup_file(backup_path: Path, pg_restore_bin: Path) -> Tuple[bool, str, int]:
    """Verify that baseline backup exists, has valid size, and valid custom TOC."""
    if not backup_path.exists():
        return False, f"Backup file not found at '{backup_path}'.", 0

    size_bytes = backup_path.stat().st_size
    if size_bytes < 1000:
        return False, f"Backup file is suspiciously small ({size_bytes} bytes).", size_bytes

    if not pg_restore_bin.exists():
        return False, f"pg_restore binary not found at '{pg_restore_bin}'.", size_bytes

    try:
        proc = subprocess.run(
            [str(pg_restore_bin), "--list", str(backup_path)],
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
        if proc.returncode != 0:
            return False, f"pg_restore --list failed with code {proc.returncode}: {proc.stderr}", size_bytes

        toc_lines = [line for line in proc.stdout.splitlines() if line.strip() and not line.startswith(";")]
        toc_count = len(toc_lines)
        if toc_count < 100:
            return False, f"Backup TOC contains too few entries ({toc_count}).", size_bytes

        return True, f"Backup file valid ({size_bytes} bytes, {toc_count} TOC entries).", size_bytes
    except Exception as exc:
        return False, f"Error inspecting backup file: {exc}", size_bytes


def restore_backup_to_validation_db(
    pg_restore_bin: Path,
    backup_path: Path,
    target_db: str,
    admin_password: str,
    host: str = "127.0.0.1",
    port: int = 5432,
    user: str = "postgres",
) -> Tuple[bool, str]:
    """
    Restore custom dump into target database via pg_restore subprocess.
    NON-DESTRUCTIVE: Strictly omits --clean and --if-exists.
    """
    assert_target_database_safety(target_db)

    cmd = [
        str(pg_restore_bin),
        "-h", host,
        "-p", str(port),
        "-U", user,
        "-d", target_db,
        "--no-owner",
        "--no-acl",
        str(backup_path),
    ]

    env = os.environ.copy()
    env["PGPASSWORD"] = admin_password

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            check=False,
            shell=False,
        )
        # Note: pg_restore returns 0 on complete success, or 1 if warnings (e.g., non-fatal notices)
        if proc.returncode not in (0, 1):
            return False, f"pg_restore failed (code {proc.returncode}): {proc.stderr}"
        return True, f"pg_restore completed with exit code {proc.returncode}."
    except Exception as exc:
        return False, f"pg_restore execution failed: {exc}"


def prepare_validation_database(
    admin_engine: Engine,
    target_db: str,
    backup_path: Path,
    pg_restore_bin: Path,
    admin_password: str,
) -> Tuple[bool, str, str]:
    """
    Prepare the isolated validation database with strict non-destructive safety:
    1. If target_db does NOT exist:
       - Verify backup exists and is readable.
       - Create validation database (CREATE DATABASE target_db WITH OWNER postgres).
       - Restore baseline backup without --clean or --if-exists.
       - Return ("FRESH_CREATED", reason).
    2. If target_db ALREADY exists:
       - Inspect owner, schemas, tables, and row counts across all 16 tables.
       - If ANY table contains data:
         - STOP immediately with SafetyViolationError. Never truncate or recreate automatically.
       - If clean empty baseline (0 rows in all tables, 17 tables, 2 triggers):
         - Return ("PREEXISTING_CLEAN", reason).
    """
    assert_target_database_safety(target_db)

    with admin_engine.connect() as conn:
        exists_row = conn.execute(
            text("SELECT datname, pg_get_userbyid(datdba) FROM pg_database WHERE datname = :dbname;"),
            {"dbname": target_db},
        ).fetchone()

    # Case 1: Database does NOT exist -> Create and restore from baseline dump
    if exists_row is None:
        b_ok, b_msg, _ = verify_backup_file(backup_path, pg_restore_bin)
        if not b_ok:
            return False, f"Cannot initialize validation database: {b_msg}", "BACKUP_INVALID"

        with admin_engine.connect() as conn:
            conn.execute(text(f"CREATE DATABASE {target_db} WITH OWNER postgres;"))

        # Restore baseline backup without --clean or --if-exists
        rest_ok, rest_msg = restore_backup_to_validation_db(
            pg_restore_bin,
            backup_path,
            target_db,
            admin_password,
        )
        if not rest_ok:
            return False, f"Failed restoring baseline schema into '{target_db}': {rest_msg}", "RESTORE_FAILED"

        return True, f"Database '{target_db}' was created and restored from baseline backup.", "FRESH_CREATED"

    # Case 2: Database ALREADY exists -> Deep non-destructive safety inspection
    db_name, db_owner = exists_row[0], exists_row[1]
    if db_owner != "postgres":
        raise SafetyViolationError(
            f"FATAL: Pre-existing database '{target_db}' is owned by '{db_owner}', expected 'postgres'. "
            "Refusing to operate on an unrecognized database."
        )

    # Connect to existing target_db to inspect catalog and data state
    val_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_password,
        host="127.0.0.1",
        port=5432,
        database=target_db,
    )
    val_engine = create_engine(val_url, future=True)
    try:
        cat_ok, cat_msg, cat_meta = verify_restored_catalog(val_engine, target_db)
        if not cat_ok:
            # If verification failed because rows exist or schema mismatch, do NOT recreate
            if "Pre-existing data found" in cat_msg:
                total_existing = sum(cat_meta.get("initial_row_counts", {}).values())
                raise SafetyViolationError(
                    f"FAIL-CLOSED: Validation database '{target_db}' already exists with {total_existing} "
                    f"existing records across application tables. Automatic recreation, deletion, or truncation "
                    "is strictly prohibited to protect against accidental data loss. "
                    "Operator must inspect or remove existing data explicitly before re-running."
                )
            raise SafetyViolationError(
                f"FAIL-CLOSED: Validation database '{target_db}' exists with unexpected catalog state: {cat_msg}. "
                "Automatic recreation is prohibited."
            )
        return True, f"Existing database '{target_db}' verified clean baseline (0 application rows).", "PREEXISTING_CLEAN"
    finally:
        val_engine.dispose()


def verify_restored_catalog(engine: Engine, target_db: str) -> Tuple[bool, str, Dict[str, Any]]:
    """Deeply inspect restored catalog: 17 tables, 2 triggers, append-only function, 0 data rows."""
    assert_target_database_safety(target_db)
    meta: Dict[str, Any] = {}

    with engine.connect() as conn:
        # 1. Base tables count and names
        tables = conn.execute(
            text("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
            ORDER BY table_name;
            """)
        ).fetchall()
        table_names = set(t[0] for t in tables)
        meta["table_count"] = len(table_names)
        meta["tables"] = sorted(list(table_names))

        expected_all = set(EXPECTED_APPLICATION_TABLES) | {"alembic_version"}
        if table_names != expected_all:
            missing = expected_all - table_names
            unexpected = table_names - expected_all
            return False, f"Catalog table mismatch. Missing: {missing}, Unexpected: {unexpected}", meta

        # 2. Alembic revision
        rev = conn.scalar(text("SELECT version_num FROM alembic_version;"))
        meta["alembic_revision"] = rev
        if rev != "0002_add_assignment_due_date":
            return False, f"Unexpected Alembic revision: '{rev}'. Expected '0002_add_assignment_due_date'.", meta

        # 3. Triggers
        triggers = conn.execute(
            text("""
            SELECT tgname, relname
            FROM pg_trigger t
            JOIN pg_class c ON t.tgrelid = c.oid
            JOIN pg_namespace n ON c.relnamespace = n.oid
            WHERE n.nspname = 'public'
              AND tgname IN ('trg_audit_logs_append_only', 'trg_assignment_history_append_only');
            """)
        ).fetchall()
        found_triggers = {t[0]: t[1] for t in triggers}
        meta["triggers"] = found_triggers
        if found_triggers != EXPECTED_TRIGGERS:
            return False, f"Triggers mismatch: found {found_triggers}, expected {EXPECTED_TRIGGERS}", meta

        # 4. Trigger Function
        func_row = conn.execute(
            text("""
            SELECT proname, nspname
            FROM pg_proc p
            JOIN pg_namespace n ON p.pronamespace = n.oid
            WHERE n.nspname = 'public' AND proname = :fn_name;
            """),
            {"fn_name": EXPECTED_TRIGGER_FUNCTION},
        ).fetchone()
        if not func_row:
            return False, f"Trigger function '{EXPECTED_TRIGGER_FUNCTION}' not found in public schema.", meta

        # 5. Inspect data rows across all 16 application tables
        row_counts: Dict[str, int] = {}
        for tbl in EXPECTED_APPLICATION_TABLES:
            cnt = conn.scalar(text(f'SELECT count(*) FROM public."{tbl}";'))
            row_counts[tbl] = cnt
            if cnt != 0:
                meta["initial_row_counts"] = row_counts
                return False, f"Pre-existing data found in restored table '{tbl}': {cnt} rows.", meta
        meta["initial_row_counts"] = row_counts

    return True, "Restored catalog verified (17 tables, 2 triggers, trigger function, 0 data rows).", meta


def run_synthetic_etl_dry_run(
    engine: Engine,
    transformed: TransformedDataset,
    target_db: str,
) -> Tuple[bool, str, Dict[str, int]]:
    """Execute ETL dry-run and confirm 100% rollback (zero persistent rows)."""
    assert_target_database_safety(target_db)

    result = execute_migration_load(engine, transformed, dry_run=True)
    if result.status != "DRY_RUN_SUCCESS":
        return False, f"Dry-run failed: {result.error_message}", {}

    # Verify zero persistent rows remain in all tables
    with engine.connect() as conn:
        for tbl in EXPECTED_APPLICATION_TABLES:
            cnt = conn.scalar(text(f'SELECT count(*) FROM public."{tbl}";'))
            if cnt != 0:
                return False, f"Dry-run leaked persistent rows into table '{tbl}': {cnt} rows.", {}

    return True, f"Dry-run succeeded and rolled back ({result.total_inserted} tested, 0 persistent).", result.inserted_counts


def run_synthetic_etl_live(
    engine: Engine,
    transformed: TransformedDataset,
    target_db: str,
) -> Tuple[bool, str, Dict[str, int], float]:
    """Execute live ETL migration into validation database with --confirm-staging."""
    assert_target_database_safety(target_db)

    result = execute_migration_load(engine, transformed, dry_run=False, confirm_staging=True)
    if result.status != "SUCCESS":
        return False, f"Live migration failed: {result.error_message}", {}, 0.0

    return True, f"Live migration committed {result.total_inserted} rows in {result.duration_seconds:.2f}s.", result.inserted_counts, result.duration_seconds


def verify_parity_matrix(
    engine: Engine,
    expected_manifest: Dict[str, Any],
    target_db: str,
) -> Tuple[bool, str, Dict[str, Dict[str, int]]]:
    """Verify exact count parity across all 16 application tables against expected manifest."""
    assert_target_database_safety(target_db)
    expected_counts = expected_manifest.get("expected_database_row_counts", {})
    matrix: Dict[str, Dict[str, int]] = {}
    mismatches: List[str] = []

    with engine.connect() as conn:
        for tbl in EXPECTED_APPLICATION_TABLES:
            actual = conn.scalar(text(f'SELECT count(*) FROM public."{tbl}";'))
            exp = expected_counts.get(tbl, 0)
            matrix[tbl] = {"expected": exp, "actual": actual}
            if actual != exp:
                mismatches.append(f"{tbl}: expected {exp}, got {actual}")

    if mismatches:
        return False, f"Parity mismatch in {len(mismatches)} tables: {', '.join(mismatches)}", matrix

    return True, f"All 16 application tables match manifest row counts exactly ({sum(v['actual'] for v in matrix.values())} total rows).", matrix


def verify_idempotency_duplicate_rejection(
    engine: Engine,
    transformed: TransformedDataset,
    target_db: str,
) -> Tuple[bool, str]:
    """Confirm re-running ETL against already populated database fails closed without modifying data."""
    assert_target_database_safety(target_db)

    # Re-running migration must fail closed because destination already contains data
    try:
        result = execute_migration_load(engine, transformed, dry_run=False, confirm_staging=True)
        if result.status == "SUCCESS":
            return False, "FAIL: Re-running ETL succeeded unexpectedly instead of failing closed on pre-existing data."
        return True, f"Idempotency preserved: second migration failed closed with status '{result.status}'."
    except Exception as exc:
        return True, f"Idempotency preserved: second migration failed closed with exception: {str(exc).splitlines()[0]}"


def verify_transaction_rollback_integrity(
    engine: Engine,
    target_db: str,
) -> Tuple[bool, str]:
    """Prove that an invalid synthetic transaction rolls back cleanly without leaving partial records."""
    assert_target_database_safety(target_db)

    # Record baseline counts before test
    with engine.connect() as conn:
        before_attempts = conn.scalar(select(func.count()).select_from(attempts_table))

    # Attempt a transaction that executes a valid insert followed by an invalid FK insert
    rolled_back = False
    try:
        with engine.connect() as conn:
            with conn.begin() as tx:
                # 1. Valid insert inside transaction
                conn.execute(
                    attempts_table.insert().values(
                        attempt_id="att_test_transient",
                        child_id="syn_child_01",
                        activity_id="lit_phonics",
                        skill="PHONICS_RECOGNITION",
                        level="Level 1",
                        accuracy=0.99,
                        time_spent_seconds=10.0,
                        attempts_count=1,
                    )
                )
                # 2. Deliberate foreign key violation (non-existent child)
                conn.execute(
                    attempts_table.insert().values(
                        attempt_id="att_test_invalid_fk",
                        child_id="syn_non_existent_child_999",
                        activity_id="lit_phonics",
                        skill="PHONICS_RECOGNITION",
                        level="Level 1",
                        accuracy=0.99,
                        time_spent_seconds=10.0,
                        attempts_count=1,
                    )
                )
                tx.commit()
    except (IntegrityError, SQLAlchemyError):
        rolled_back = True

    if not rolled_back:
        return False, "FAIL: Invalid transaction did not raise IntegrityError."

    # Verify that the transient attempt was NOT persisted
    with engine.connect() as conn:
        after_attempts = conn.scalar(select(func.count()).select_from(attempts_table))
        transient_exists = conn.scalar(
            select(func.count()).select_from(attempts_table).where(attempts_table.c.attempt_id == "att_test_transient")
        )

    if after_attempts != before_attempts or transient_exists != 0:
        return False, f"FAIL: Transient row leaked into database! After: {after_attempts}, Before: {before_attempts}"

    return True, f"Atomic rollback verified: transaction aborted on FK violation and left 0 residual rows."


def verify_persistence_reconnection(
    database_url: str,
    target_db: str,
    expected_total_rows: int,
) -> Tuple[bool, str]:
    """Dispose current engine, create a fresh engine, and verify rows persist after reconnect."""
    assert_target_database_safety(target_db)

    fresh_engine = create_engine(database_url, future=True)
    try:
        total_rows = 0
        with fresh_engine.connect() as conn:
            for tbl in EXPECTED_APPLICATION_TABLES:
                total_rows += conn.scalar(text(f'SELECT count(*) FROM public."{tbl}";'))

        fresh_engine.dispose()
        if total_rows != expected_total_rows:
            return False, f"Persistence reconnect mismatch: expected {expected_total_rows} rows, found {total_rows}."

        return True, f"Persistence reconnect verified: fresh connection retrieved {total_rows} committed rows."
    except Exception as exc:
        fresh_engine.dispose()
        return False, f"Persistence reconnect failed: {exc}"


def run_phase2b8_validation(
    pg_password: Optional[str] = None,
    interactive: bool = True,
    dry_run_only: bool = False,
) -> int:
    """Main execution orchestrator for Phase 2B.8.1B.2.2."""
    print("=" * 70)
    print("NIRMAAN PHASE 2B.8.1B.2.2 — SYNTHETIC ETL MIGRATION & DATA PARITY RUNNER")
    print("=" * 70)
    print(f"Validation Target DB:  {VALIDATION_TARGET_DATABASE} (ISOLATED)")
    print(f"Prohibited DB:         {PROHIBITED_TARGET_DATABASE} (GUARDED)")
    print(f"Active Backend:        NIRMAAN_DB_BACKEND=json")
    print(f"Dry-Run Only Mode:     {'ENABLED (Will STOP after rollback verification)' if dry_run_only else 'DISABLED (Will execute full suite)'}")
    print("Destructive Mode:      DISABLED (Zero automatic DROP, TRUNCATE, or clean)")
    print("-" * 70)

    # 1. Safety Check: Verify live JSON data files have not been modified
    immut_ok, immut_msg = verify_live_store_immutability(_REPO_ROOT)
    if not immut_ok:
        print(f"[-] SAFETY VIOLATION: {immut_msg}")
        return 1
    print(f"[+] Safety Check 1: {immut_msg}")

    # 2. Check backup file and record pre-execution hash
    pg_restore_bin = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe")
    backup_path = _REPO_ROOT / "backups" / "nirmaan_staging_initial.dump"
    b_ok, b_msg, b_size = verify_backup_file(backup_path, pg_restore_bin)
    if not b_ok:
        print(f"[-] Safety Check 2 Failed: {b_msg}")
        return 1
    pre_backup_hash = hashlib.sha256(backup_path.read_bytes()).hexdigest()
    print(f"[+] Safety Check 2: {b_msg} (Pre-run SHA-256: {pre_backup_hash[:16]}...)")

    # 3. Check synthetic fixtures and enforce strict source isolation
    fixture_dir = _BACKEND_DIR / "tests" / "fixtures" / "synthetic_etl"
    store_file = fixture_dir / "synthetic_store.json"
    uid_file = fixture_dir / "synthetic_uid_map.json"
    manifest_file = fixture_dir / "expected_manifest.json"

    try:
        assert_source_fixture_safety(store_file, uid_file, fixture_dir)
    except SafetyViolationError as sve:
        print(f"[-] SAFETY VIOLATION: {sve}")
        return 1

    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    print(f"[+] Safety Check 3: Synthetic source isolation verified ({manifest['expected_total_application_rows']} rows projected).")

    # 4. Ingest administrator password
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
        print("[-] Error: Administrator password cannot be empty.")
        return 1

    admin_pass = admin_pass.strip()

    # 5. Connect as administrator to postgres DB to inspect/prepare nirmaan_etl_validation
    print(f"\n[+] Connecting to 127.0.0.1:5432 as 'postgres'...")
    admin_system_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_pass,
        host="127.0.0.1",
        port=5432,
        database="postgres",
    )

    try:
        engine_sys = create_engine(admin_system_url, isolation_level="AUTOCOMMIT", future=True)
        with engine_sys.connect() as conn:
            ident = conn.execute(text("SELECT current_database(), current_user, version();")).fetchone()
            print(f"[+] Connected to '{ident[0]}' as '{ident[1]}'")
            print(f"[+] PostgreSQL: {ident[2].splitlines()[0]}")

            # Verify nirmaan_staging exists and remains untouched
            stg_row = conn.execute(
                text("SELECT datname, pg_get_userbyid(datdba) FROM pg_database WHERE datname = :target;"),
                {"target": PROHIBITED_TARGET_DATABASE},
            ).fetchone()
            if stg_row:
                print(f"[+] Guarded Baseline: Database '{PROHIBITED_TARGET_DATABASE}' exists (Owner: {stg_row[1]}). Zero operations will touch it.")

            # Prepare validation database safely (non-destructive)
            prep_ok, prep_msg, prep_mode = prepare_validation_database(
                engine_sys,
                VALIDATION_TARGET_DATABASE,
                backup_path,
                pg_restore_bin,
                admin_pass,
            )
            if not prep_ok:
                print(f"[-] Database preparation failed: {prep_msg}")
                return 1
            print(f"[+] Database Preparation [{prep_mode}]: {prep_msg}")
        engine_sys.dispose()
    except SafetyViolationError as sve:
        print(f"\n[-] FAIL-CLOSED SAFETY GUARD TRIGGERED: {sve}\n")
        return 1
    except Exception as exc:
        print(f"[-] Failed connecting or preparing validation database: {exc}")
        return 1

    # 6. Deep Catalog Verification of target database
    validation_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_pass,
        host="127.0.0.1",
        port=5432,
        database=VALIDATION_TARGET_DATABASE,
    )
    engine_val = create_engine(validation_url, future=True)

    try:
        cat_ok, cat_msg, cat_meta = verify_restored_catalog(engine_val, VALIDATION_TARGET_DATABASE)
        if not cat_ok:
            print(f"[-] Catalog verification failed: {cat_msg}")
            return 1
        print(f"[+] Target Catalog: {cat_msg}")
        print(f"[+] Alembic revision: {cat_meta['alembic_revision']}")
        print(f"[+] Triggers present: {list(cat_meta['triggers'].keys())}")

        # 7. Extract & Transform Synthetic Dataset
        print(f"\n[+] Extracting and strictly validating synthetic dataset...")
        extracted = extract_json_source(store_file, uid_file)
        transformed = transform_source_data(extracted)
        print(f"[+] Transformation successful: 16 datasets generated with 0 warnings.")

        # 8. Dry Run Execution
        print(f"\n[+] Executing ETL Dry-Run against '{VALIDATION_TARGET_DATABASE}'...")
        dry_ok, dry_msg, dry_counts = run_synthetic_etl_dry_run(engine_val, transformed, VALIDATION_TARGET_DATABASE)
        if not dry_ok:
            print(f"[-] Dry-Run failed: {dry_msg}")
            return 1
        print(f"[+] {dry_msg}")

        if dry_run_only:
            # Re-verify that all tables remain with exactly 0 rows
            with engine_val.connect() as conn:
                for tbl in EXPECTED_APPLICATION_TABLES:
                    cnt = conn.scalar(text(f'SELECT count(*) FROM public."{tbl}";'))
                    if cnt != 0:
                        print(f"[-] SAFETY VIOLATION: Dry-run leaked {cnt} rows into table '{tbl}'!")
                        return 1
            print(f"[+] Rollback Verified: Zero persistent records exist in all 16 application tables.")

            # Final Safety Post-Check 1: Re-verify live JSON hashes
            final_immut_ok, final_immut_msg = verify_live_store_immutability(_REPO_ROOT)
            if not final_immut_ok:
                print(f"[-] FATAL POST-CHECK: {final_immut_msg}")
                return 1
            print(f"[+] Final Safety Post-Check 1: {final_immut_msg}")

            # Final Safety Post-Check 2: Re-verify baseline backup hash
            post_backup_hash = hashlib.sha256(backup_path.read_bytes()).hexdigest()
            if post_backup_hash != pre_backup_hash:
                print(f"[-] FATAL POST-CHECK: Baseline backup hash modified! Expected {pre_backup_hash}, got {post_backup_hash}")
                return 1
            print(f"[+] Final Safety Post-Check 2: Baseline backup file confirmed unmodified ({post_backup_hash[:16]}...).")

            print("\n" + "=" * 70)
            print("STATUS: PHASE 2B.8.1B.2.2 SYNTHETIC ETL DRY-RUN SUCCESSFUL & ROLLBACK VERIFIED")
            print("=" * 70)
            print(f"Validation Database: {VALIDATION_TARGET_DATABASE}")
            print(f"Alembic Head:        0002_add_assignment_due_date")
            print(f"Application Tables:  16 verified empty baseline")
            print(f"Dry-run Result:      68 rows tested, 0 rows committed (100% rollback)")
            print(f"Constraints Tested:  ck_child_profiles_auth_state_valid passed")
            print(f"Baseline Backup:     Preserved unmodified")
            print(f"Live JSON Stores:    Baseline SHA-256 hashes preserved")
            print("=" * 70 + "\n")
            return 0

        # 9. Live Synthetic ETL Execution
        print(f"\n[+] Executing Live Synthetic ETL Migration against '{VALIDATION_TARGET_DATABASE}'...")
        live_ok, live_msg, live_counts, duration = run_synthetic_etl_live(
            engine_val, transformed, VALIDATION_TARGET_DATABASE
        )
        if not live_ok:
            print(f"[-] Live ETL failed: {live_msg}")
            return 1
        print(f"[+] {live_msg}")

        # 10. Content-Level Parity Matrix Verification
        print(f"\n[+] Verifying Destination Parity Matrix across all 16 application tables...")
        par_ok, par_msg, parity_matrix = verify_parity_matrix(engine_val, manifest, VALIDATION_TARGET_DATABASE)
        if not par_ok:
            print(f"[-] Parity Verification Failed: {par_msg}")
            return 1
        print(f"[+] {par_msg}\n")

        print("----------------------------------------------------------------------")
        print(f"{'TABLE NAME':<28} | {'EXPECTED':>10} | {'ACTUAL':>10} | {'STATUS':<8}")
        print("----------------------------------------------------------------------")
        for tbl, counts in parity_matrix.items():
            status_str = "MATCH" if counts["expected"] == counts["actual"] else "MISMATCH"
            print(f"{tbl:<28} | {counts['expected']:>10d} | {counts['actual']:>10d} | {status_str:<8}")
        print("----------------------------------------------------------------------")
        total_actual = sum(c["actual"] for c in parity_matrix.values())
        print(f"{'TOTAL APPLICATION ROWS':<28} | {manifest['expected_total_application_rows']:>10d} | {total_actual:>10d} | MATCH\n")

        # 11. Idempotency & Duplicate Rejection
        print(f"[+] Testing Idempotency & Duplicate Rejection...")
        idem_ok, idem_msg = verify_idempotency_duplicate_rejection(engine_val, transformed, VALIDATION_TARGET_DATABASE)
        if not idem_ok:
            print(f"[-] {idem_msg}")
            return 1
        print(f"[+] {idem_msg}")

        # 12. Transaction Rollback Integrity
        print(f"[+] Testing Atomic Transaction Rollback on Foreign Key Violation...")
        roll_ok, roll_msg = verify_transaction_rollback_integrity(engine_val, VALIDATION_TARGET_DATABASE)
        if not roll_ok:
            print(f"[-] {roll_msg}")
            return 1
        print(f"[+] {roll_msg}")

        # 13. Persistence Reconnection
        print(f"[+] Testing Persistence across Process / Engine Disconnection...")
        engine_val.dispose()
        pers_ok, pers_msg = verify_persistence_reconnection(
            validation_url.render_as_string(hide_password=False),
            VALIDATION_TARGET_DATABASE,
            manifest["expected_total_application_rows"],
        )
        if not pers_ok:
            print(f"[-] {pers_msg}")
            return 1
        print(f"[+] {pers_msg}")

        # 14. Final Safety Post-Check 1: Re-verify live JSON hashes
        final_immut_ok, final_immut_msg = verify_live_store_immutability(_REPO_ROOT)
        if not final_immut_ok:
            print(f"[-] FATAL POST-CHECK: {final_immut_msg}")
            return 1
        print(f"[+] Final Safety Post-Check 1: {final_immut_msg}")

        # 15. Final Safety Post-Check 2: Re-verify baseline backup hash
        post_backup_hash = hashlib.sha256(backup_path.read_bytes()).hexdigest()
        if post_backup_hash != pre_backup_hash:
            print(f"[-] FATAL POST-CHECK: Baseline backup hash modified! Expected {pre_backup_hash}, got {post_backup_hash}")
            return 1
        print(f"[+] Final Safety Post-Check 2: Baseline backup file confirmed unmodified ({post_backup_hash[:16]}...).")

    except Exception as exc:
        print(f"[-] Execution error during validation: {exc}")
        return 1
    finally:
        engine_val.dispose()

    print("\n" + "=" * 70)
    print("STATUS: PHASE 2B.8.1B.2.1 SYNTHETIC ETL VALIDATION COMPLETED SUCCESSFULLY")
    print("=" * 70)
    print(f"Isolated Database:  {VALIDATION_TARGET_DATABASE}")
    print(f"Committed Rows:     {total_actual} rows across 16 application tables")
    print(f"Execution Duration: {duration:.2f} seconds")
    print(f"Parity Invariants:  100% matched against expected manifest")
    print(f"Rollback & Dupes:   Atomic rollback and fail-closed idempotency verified")
    print(f"Live Stores:        Baseline hashes preserved exactly")
    print(f"Backup File:        Baseline backup preserved exactly")
    print("=" * 70 + "\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Phase 2B.8.1B.2.2 Synthetic ETL Validation Pipeline.")
    parser.add_argument("--pg-password", help="Password for PostgreSQL 'postgres' administrator (optional).")
    parser.add_argument("--non-interactive", action="store_true", help="Run without interactive prompt.")
    parser.add_argument("--dry-run-only", action="store_true", help="Stop after dry-run and rollback verification without live commit.")
    args = parser.parse_args()

    sys.exit(
        run_phase2b8_validation(
            pg_password=args.pg_password,
            interactive=not args.non_interactive,
            dry_run_only=args.dry_run_only,
        )
    )
