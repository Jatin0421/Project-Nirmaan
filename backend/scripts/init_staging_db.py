"""
Live PostgreSQL Staging Initializer & Recovery Manager — Project Nirmaan (Phase 2B.8.1B.1.13)

Performs secure, fail-closed initialization and controlled recovery of the local
PostgreSQL 16 staging environment ('nirmaan_staging') on 127.0.0.1:5432.

Execution Modes:
1. Fresh Initialization (default):
   - Confirms database is absent from pg_database and creates it.
   - Assigns role passwords via native interactive psql \\password.
   - Runs Alembic migrations to head.
   - Applies least-privilege grants and generates initial backup.
2. Controlled Recovery (--resume-interrupted-init):
   - Resumes interrupted initialization where database and roles already exist.
   - Ingests verified credentials in-memory via getpass (no password re-assignment).
   - Validates live catalog against the exact interrupted Phase 2B.8.1B.1.12 state.
   - Applies Alembic migrations under 'nirmaan_migrator'.
   - Applies least-privilege table grants under 'postgres' administrator.
   - Conducts deep catalog, constraint, index, and privilege verification.
   - Generates initial backup via interactive pg_dump -Fc -W.
"""

from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

# Ensure backend root is on sys.path
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

TARGET_DATABASE = "nirmaan_staging"
EXPECTED_ALEMBIC_HEAD = "0002_add_assignment_due_date"
EXPECTED_APPLICATION_TABLES = (
    "users",
    "firebase_identities",
    "activities",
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
EXPECTED_TOTAL_TABLES = set(EXPECTED_APPLICATION_TABLES) | {"alembic_version"}
EXPECTED_TABLE_COUNT = 17
REQUIRED_ROLES = ["nirmaan_migrator", "nirmaan_app", "nirmaan_readonly"]

# Reconciled against backend/alembic/versions/0001_initial_nirmaan_schema.py and postgres_schema.py
EXPECTED_TRIGGER_FUNCTION = "nirmaan_prevent_row_mutation"
REQUIRED_TRIGGERS = {
    "trg_audit_logs_append_only": "audit_logs",
    "trg_assignment_history_append_only": "assignment_history",
}


def split_sql_statements(sql_text: str) -> list[str]:
    """Strip SQL comments and psql commands, returning clean executable statements."""
    lines = []
    for line in sql_text.splitlines():
        trimmed = line.strip()
        if trimmed.startswith("\\set") or trimmed.startswith("--"):
            continue
        if "--" in line:
            line = line.split("--", 1)[0]
        lines.append(line)
    clean_sql = "\n".join(lines)
    return [stmt.strip() for stmt in clean_sql.split(";") if stmt.strip()]


def assign_role_passwords_psql(psql_bin: Path, target_db: str, roles: list[str]) -> bool:
    """
    Assign role passwords using PostgreSQL's native interactive psql command:
        psql -h 127.0.0.1 -p 5432 -U postgres -d <target_db> -X -W -c "\\password <role>"
    Uses shell=False and inherits stdin, stdout, and stderr for interactive terminal operation.
    Never passes passwords in CLI arguments, environment variables, or SQL strings.
    """
    if not psql_bin.exists():
        print(f"[-] psql binary not found at '{psql_bin}'.")
        return False

    if not sys.stdin.isatty():
        print("[-] Interactive terminal (TTY) not detected.")
        print("[-] Native role password assignment requires an interactive terminal for 'psql \\password'.")
        print("[-] Halting safely. Do not continue with unverified role credentials.")
        return False

    clean_env = {k: v for k, v in os.environ.items() if k != "PGPASSWORD"}

    print("\n" + "=" * 70)
    print("NATIVE POSTGRESQL ROLE PASSWORD ASSIGNMENT (psql -X -W \\password)")
    print("=" * 70)
    print("Note: psql will prompt interactively for the administrator password (-W),")
    print("followed by native masked password entry and confirmation for each role.")

    for role in roles:
        print(f"\n[*] Assigning password for role '{role}'...")
        cmd = [
            str(psql_bin),
            "-h", "127.0.0.1",
            "-p", "5432",
            "-U", "postgres",
            "-d", target_db,
            "-X",
            "-W",
            "-c", f"\\password {role}",
        ]
        res = subprocess.run(cmd, env=clean_env, shell=False)
        if res.returncode != 0:
            print(f"[-] Native psql password assignment failed for '{role}' (exit code {res.returncode}).")
            return False
        print(f"[+] Role '{role}' password verified assigned.")

    return True


def inspect_database_safety(conn: Any, target_db: str, created_by_current_run: bool) -> tuple[str, str, dict[str, Any]]:
    """
    Query the live PostgreSQL catalog to classify the database state into:
      STATE A: DATABASE_CREATED_BY_CURRENT_RUN
      STATE B: ALREADY_INITIALIZED
      STATE C: PREEXISTING_EMPTY_OR_PARTIAL (Fail-closed)
    """
    meta: dict[str, Any] = {}

    # 1. Verify schema boundaries (only standard schemas allowed)
    schemas = conn.execute(
        text("""
        SELECT schema_name
        FROM information_schema.schemata
        WHERE schema_name NOT IN ('public', 'information_schema', 'pg_catalog', 'pg_toast')
          AND schema_name NOT LIKE 'pg_temp_%'
          AND schema_name NOT LIKE 'pg_toast_temp_%'
        ORDER BY schema_name;
        """)
    ).fetchall()
    extra_schemas = [s[0] for s in schemas]
    if extra_schemas:
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Unexpected custom schemas found: {extra_schemas}. Expected only standard schemas.",
            {"extra_schemas": extra_schemas},
        )

    # 2. Verify extensions (only plpgsql allowed by default)
    exts = conn.execute(text("SELECT extname FROM pg_extension WHERE extname != 'plpgsql' ORDER BY extname;")).fetchall()
    extra_exts = [e[0] for e in exts]
    if extra_exts:
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Unexpected database extensions found: {extra_exts}. Expected only default plpgsql.",
            {"extra_extensions": extra_exts},
        )

    # 3. Inspect public base tables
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

    # STATE A: Freshly created by current execution
    if created_by_current_run:
        obj_inv = conn.execute(
            text("""
            SELECT
                (SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public') AS table_count,
                (SELECT count(*) FROM information_schema.views WHERE table_schema = 'public') AS view_count,
                (SELECT count(*) FROM pg_matviews WHERE schemaname = 'public') AS matview_count,
                (SELECT count(*) FROM information_schema.sequences WHERE sequence_schema = 'public') AS seq_count,
                (SELECT count(*) FROM information_schema.routines WHERE routine_schema = 'public') AS routine_count,
                (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON t.typnamespace = n.oid WHERE n.nspname = 'public') AS type_count;
            """)
        ).fetchone()

        tbl_cnt, view_cnt, matview_cnt, seq_cnt, routine_cnt, type_cnt = obj_inv
        meta["fresh_inventory"] = {
            "tables": tbl_cnt,
            "views": view_cnt,
            "matviews": matview_cnt,
            "sequences": seq_cnt,
            "routines": routine_cnt,
            "types": type_cnt,
        }

        if tbl_cnt == 0 and view_cnt == 0 and matview_cnt == 0 and seq_cnt == 0 and routine_cnt == 0 and type_cnt == 0:
            return (
                "DATABASE_CREATED_BY_CURRENT_RUN",
                "Database was confirmed absent through pg_database and freshly created by current run with clean template baseline (0 tables, 0 views, 0 sequences, 0 routines, 0 types).",
                meta,
            )
        else:
            return (
                "PREEXISTING_EMPTY_OR_PARTIAL",
                f"Database was created by current run but template contained unexpected objects: tables={tbl_cnt}, views={view_cnt}, matviews={matview_cnt}, sequences={seq_cnt}, routines={routine_cnt}, types={type_cnt}.",
                meta,
            )

    # Pre-existing database: check if it satisfies ALREADY_INITIALIZED (State B)
    if table_names != EXPECTED_TOTAL_TABLES:
        missing = sorted(list(EXPECTED_TOTAL_TABLES - table_names))
        unexpected = sorted(list(table_names - EXPECTED_TOTAL_TABLES))
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Pre-existing database tables do not match expected 17 tables (missing: {missing}, unexpected: {unexpected}).",
            meta,
        )

    # Check 2: Alembic revision
    try:
        rev = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
        meta["alembic_version"] = rev
        if rev != EXPECTED_ALEMBIC_HEAD:
            return (
                "PREEXISTING_EMPTY_OR_PARTIAL",
                f"Recorded Alembic revision is '{rev}' (expected '{EXPECTED_ALEMBIC_HEAD}').",
                meta,
            )
    except Exception as exc:
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Failed to query alembic_version: {exc}",
            meta,
        )

    # Check 3: Append-only triggers and function reconciliation
    triggers = conn.execute(
        text("""
        SELECT trigger_name, event_object_table
        FROM information_schema.triggers
        WHERE trigger_schema = 'public';
        """)
    ).fetchall()
    trigger_map = {t[0]: t[1] for t in triggers}
    meta["triggers"] = trigger_map
    for req_trg, req_tbl in REQUIRED_TRIGGERS.items():
        if trigger_map.get(req_trg) != req_tbl:
            return (
                "PREEXISTING_EMPTY_OR_PARTIAL",
                f"Missing required trigger '{req_trg}' on table '{req_tbl}'.",
                meta,
            )

    # Check 3b: Append-only trigger function existence and ownership
    func_row = conn.execute(
        text("""
        SELECT p.proname, pg_get_userbyid(p.proowner)
        FROM pg_proc p
        JOIN pg_namespace n ON p.pronamespace = n.oid
        WHERE n.nspname = 'public' AND p.proname = :fname;
        """),
        {"fname": EXPECTED_TRIGGER_FUNCTION},
    ).fetchone()
    if func_row is None:
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Required append-only function '{EXPECTED_TRIGGER_FUNCTION}' is missing from schema public.",
            meta,
        )
    if func_row[1] not in ("nirmaan_migrator", "postgres"):
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Function '{EXPECTED_TRIGGER_FUNCTION}' has unexpected owner '{func_row[1]}' (expected 'nirmaan_migrator' or 'postgres').",
            meta,
        )

    # Check 4: Roles exist with all 7 least-privilege attributes
    roles = conn.execute(
        text("""
        SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolinherit
        FROM pg_roles
        WHERE rolname IN ('nirmaan_migrator', 'nirmaan_app', 'nirmaan_readonly');
        """)
    ).fetchall()
    found_roles = {r[0]: {
        "canlogin": r[1],
        "super": r[2],
        "createdb": r[3],
        "createrole": r[4],
        "replication": r[5],
        "bypassrls": r[6],
        "inherit": r[7],
    } for r in roles}
    meta["roles"] = found_roles

    for req_role in REQUIRED_ROLES:
        if req_role not in found_roles:
            return (
                "PREEXISTING_EMPTY_OR_PARTIAL",
                f"Required role '{req_role}' is missing from PostgreSQL catalog.",
                meta,
            )
        attrs = found_roles[req_role]
        if not attrs["canlogin"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolcanlogin is FALSE.", meta)
        if attrs["super"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolsuper is TRUE (violates least-privilege).", meta)
        if attrs["createdb"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolcreatedb is TRUE (unauthorized privilege).", meta)
        if attrs["createrole"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolcreaterole is TRUE (unauthorized privilege).", meta)
        if attrs["replication"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolreplication is TRUE (unauthorized privilege).", meta)
        if attrs["bypassrls"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolbypassrls is TRUE (unauthorized privilege).", meta)
        if attrs["inherit"]:
            return ("PREEXISTING_EMPTY_OR_PARTIAL", f"Role '{req_role}' rolinherit is TRUE (expected NOINHERIT).", meta)

    # Check 5: Table-level privileges & Schema privileges
    priv_checks = conn.execute(
        text("""
        SELECT
            has_schema_privilege('nirmaan_app', 'public', 'CREATE') AS app_schema_create,
            has_schema_privilege('nirmaan_readonly', 'public', 'CREATE') AS ro_schema_create,
            has_schema_privilege('nirmaan_migrator', 'public', 'CREATE') AS mig_schema_create,
            has_table_privilege('nirmaan_app', 'audit_logs', 'UPDATE') AS app_audit_update,
            has_table_privilege('nirmaan_app', 'audit_logs', 'DELETE') AS app_audit_delete,
            has_table_privilege('nirmaan_app', 'assignment_history', 'UPDATE') AS app_hist_update,
            has_table_privilege('nirmaan_app', 'assignment_history', 'DELETE') AS app_hist_delete,
            has_table_privilege('nirmaan_readonly', 'users', 'INSERT') AS ro_users_insert,
            has_table_privilege('nirmaan_readonly', 'users', 'UPDATE') AS ro_users_update,
            has_table_privilege('nirmaan_readonly', 'users', 'DELETE') AS ro_users_delete;
        """)
    ).fetchone()

    if priv_checks[0]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_app' has unauthorized CREATE on schema public.", meta)
    if priv_checks[1]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_readonly' has unauthorized CREATE on schema public.", meta)
    if not priv_checks[2]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_migrator' is missing CREATE privilege on schema public.", meta)
    if priv_checks[3]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_app' has unauthorized UPDATE on audit_logs.", meta)
    if priv_checks[4]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_app' has unauthorized DELETE on audit_logs.", meta)
    if priv_checks[5]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_app' has unauthorized UPDATE on assignment_history.", meta)
    if priv_checks[6]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_app' has unauthorized DELETE on assignment_history.", meta)
    if priv_checks[7]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_readonly' has unauthorized INSERT on users.", meta)
    if priv_checks[8]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_readonly' has unauthorized UPDATE on users.", meta)
    if priv_checks[9]:
        return ("PREEXISTING_EMPTY_OR_PARTIAL", "Role 'nirmaan_readonly' has unauthorized DELETE on users.", meta)

    # Check 6: Table ownership (must be nirmaan_migrator or postgres)
    tbl_owners = conn.execute(
        text("""
        SELECT tablename, tableowner
        FROM pg_tables
        WHERE schemaname = 'public';
        """)
    ).fetchall()
    owner_map = {t[0]: t[1] for t in tbl_owners}
    meta["table_owners"] = owner_map
    for tbl in EXPECTED_TOTAL_TABLES:
        owner = owner_map.get(tbl)
        if owner not in ("nirmaan_migrator", "postgres"):
            return (
                "PREEXISTING_EMPTY_OR_PARTIAL",
                f"Table '{tbl}' has unexpected owner '{owner}' (expected 'nirmaan_migrator' or 'postgres').",
                meta,
            )

    # Check 7: Schema public ownership
    pub_owner = conn.execute(
        text("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'public';")
    ).scalar()
    if pub_owner not in ("postgres", "pg_database_owner"):
        return (
            "PREEXISTING_EMPTY_OR_PARTIAL",
            f"Schema public has unexpected owner '{pub_owner}' (expected 'postgres' or 'pg_database_owner').",
            meta,
        )

    return (
        "ALREADY_INITIALIZED",
        f"Pre-existing database verified fully initialized at Alembic head ('{EXPECTED_ALEMBIC_HEAD}') with all 16 application tables, append-only triggers, trigger function, table ownership, and least-privilege roles.",
        meta,
    )


def verify_interrupted_catalog_state(conn: Any, target_db: str) -> tuple[bool, str, dict[str, Any]]:
    """
    Specifically inspects and verifies the live catalog of nirmaan_staging in its
    interrupted post-provisioning, pre-migration state (Phase 2B.8.1B.1.12).
    """
    meta: dict[str, Any] = {}

    # 1. Database ownership
    db_owner = conn.execute(
        text("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = :target;"),
        {"target": target_db},
    ).scalar()
    meta["database_owner"] = db_owner
    if db_owner != "postgres":
        return False, f"Target database owner is '{db_owner}', expected 'postgres'.", meta

    # 2. Schema boundaries and ownership
    pub_owner = conn.execute(
        text("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = 'public';")
    ).scalar()
    meta["public_schema_owner"] = pub_owner
    if pub_owner not in ("pg_database_owner", "postgres"):
        return False, f"Public schema owner is '{pub_owner}', expected 'pg_database_owner' or 'postgres'.", meta

    schemas = conn.execute(
        text("""
        SELECT schema_name
        FROM information_schema.schemata
        WHERE schema_name NOT IN ('public', 'information_schema', 'pg_catalog', 'pg_toast')
          AND schema_name NOT LIKE 'pg_temp_%'
          AND schema_name NOT LIKE 'pg_toast_temp_%'
        ORDER BY schema_name;
        """)
    ).fetchall()
    extra_schemas = [s[0] for s in schemas]
    if extra_schemas:
        return False, f"Unexpected custom schemas found: {extra_schemas}.", meta

    # 3. Extensions (plpgsql only)
    exts = conn.execute(text("SELECT extname FROM pg_extension WHERE extname != 'plpgsql' ORDER BY extname;")).fetchall()
    extra_exts = [e[0] for e in exts]
    if extra_exts:
        return False, f"Unexpected extensions found: {extra_exts}.", meta

    # 4. Object inventory in public schema (must be 0)
    obj_inv = conn.execute(
        text("""
        SELECT
            (SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public') AS table_count,
            (SELECT count(*) FROM information_schema.views WHERE table_schema = 'public') AS view_count,
            (SELECT count(*) FROM pg_matviews WHERE schemaname = 'public') AS matview_count,
            (SELECT count(*) FROM information_schema.sequences WHERE sequence_schema = 'public') AS seq_count,
            (SELECT count(*) FROM information_schema.routines WHERE routine_schema = 'public') AS routine_count,
            (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON t.typnamespace = n.oid WHERE n.nspname = 'public') AS type_count;
        """)
    ).fetchone()
    tbl_cnt, view_cnt, matview_cnt, seq_cnt, routine_cnt, type_cnt = obj_inv
    meta["object_inventory"] = {
        "tables": tbl_cnt,
        "views": view_cnt,
        "matviews": matview_cnt,
        "sequences": seq_cnt,
        "routines": routine_cnt,
        "types": type_cnt,
    }
    if any(c > 0 for c in (tbl_cnt, view_cnt, matview_cnt, seq_cnt, routine_cnt, type_cnt)):
        return False, f"Public schema is not empty: tables={tbl_cnt}, views={view_cnt}, matviews={matview_cnt}, sequences={seq_cnt}, routines={routine_cnt}, types={type_cnt}.", meta

    # 5. alembic_version must not exist
    alem_exists = conn.execute(
        text("SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'alembic_version';")
    ).fetchone()
    if alem_exists is not None:
        return False, "alembic_version table unexpectedly already exists in public schema.", meta

    # 6. Roles exist with all 7 least-privilege attributes
    roles = conn.execute(
        text("""
        SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolinherit
        FROM pg_roles
        WHERE rolname IN ('nirmaan_migrator', 'nirmaan_app', 'nirmaan_readonly');
        """)
    ).fetchall()
    found_roles = {r[0]: {
        "canlogin": r[1],
        "super": r[2],
        "createdb": r[3],
        "createrole": r[4],
        "replication": r[5],
        "bypassrls": r[6],
        "inherit": r[7],
    } for r in roles}
    meta["roles"] = found_roles
    for req_role in REQUIRED_ROLES:
        if req_role not in found_roles:
            return False, f"Required role '{req_role}' is missing.", meta
        attrs = found_roles[req_role]
        if not attrs["canlogin"] or attrs["super"] or attrs["createdb"] or attrs["createrole"] or attrs["replication"] or attrs["bypassrls"] or attrs["inherit"]:
            return False, f"Role '{req_role}' has invalid attributes: {attrs}.", meta

    # 7. Schema privileges match interrupted state
    schema_privs = conn.execute(
        text("""
        SELECT
            has_schema_privilege('nirmaan_migrator', 'public', 'USAGE') AS mig_usage,
            has_schema_privilege('nirmaan_migrator', 'public', 'CREATE') AS mig_create,
            has_schema_privilege('nirmaan_app', 'public', 'USAGE') AS app_usage,
            has_schema_privilege('nirmaan_app', 'public', 'CREATE') AS app_create,
            has_schema_privilege('nirmaan_readonly', 'public', 'USAGE') AS ro_usage,
            has_schema_privilege('nirmaan_readonly', 'public', 'CREATE') AS ro_create;
        """)
    ).fetchone()
    mig_u, mig_c, app_u, app_c, ro_u, ro_c = schema_privs
    if not (mig_u and mig_c and app_u and not app_c and ro_u and not ro_c):
        return False, f"Schema public privileges do not match expected interrupted state (mig={mig_u}/{mig_c}, app={app_u}/{app_c}, ro={ro_u}/{ro_c}).", meta

    return True, "Interrupted database catalog matches expected pre-migration provisioning baseline.", meta


def verify_service_role_authentication(target_db: str, passwords: dict[str, str]) -> tuple[bool, str]:
    """
    Test real authentication for postgres and all 3 service roles.
    Zero persistent credentials. Ephemeral connection test.
    """
    for role_name, pwd in passwords.items():
        url = URL.create(
            "postgresql+psycopg",
            username=role_name,
            password=pwd,
            host="127.0.0.1",
            port=5432,
            database=target_db,
        )
        try:
            test_engine = create_engine(url, echo=False)
            with test_engine.connect() as conn:
                res = conn.execute(text("SELECT current_user;")).scalar()
                if res != role_name:
                    test_engine.dispose()
                    return False, f"Connection succeeded but current_user '{res}' != expected '{role_name}'."
            test_engine.dispose()
        except Exception as exc:
            return False, f"Authentication failed for role '{role_name}': {type(exc).__name__}: {str(exc).splitlines()[0]}"
    return True, "Authentication verified successful for all roles."


def check_backup_destination(backup_file: Path, repo_root: Path) -> tuple[bool, str]:
    """
    Verify backup destination safety:
    - Must be within designated ignored path.
    - Destination must not already exist (no overwrites).
    - Destination must not be tracked by Git.
    """
    if backup_file.exists():
        return False, f"Backup destination '{backup_file.name}' already exists. Refusing to overwrite existing archive."

    try:
        git_check = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(backup_file)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
        )
        if git_check.returncode == 0:
            return False, f"Backup destination '{backup_file.name}' is tracked by Git. Backups must remain unversioned."
    except Exception:
        pass

    backup_file.parent.mkdir(parents=True, exist_ok=True)
    return True, "Backup destination verified safe."


def run_backup(pg_dump_bin: Path, pg_restore_bin: Path, backup_file: Path, db_name: str = TARGET_DATABASE) -> int:
    """
    Execute pg_dump using interactive terminal authentication (-W).
    Zero PGPASSWORD environment variables. Zero command-line credentials.
    Validates archive readability using pg_restore --list without claiming a full restore test.
    """
    print("\n" + "=" * 70)
    print("INITIAL BACKUP GENERATION (pg_dump -Fc -W)")
    print("=" * 70)

    if not pg_dump_bin.exists():
        print(f"[-] pg_dump binary not found at '{pg_dump_bin}'.")
        return 1

    if not sys.stdin.isatty():
        print("[-] Interactive terminal (TTY) not detected.")
        print("[-] 'pg_dump -W' requires an interactive terminal for masked password entry.")
        print(f"[-] Please execute the backup manually from an interactive terminal:\n"
              f"    \"{pg_dump_bin}\" -h 127.0.0.1 -p 5432 -U postgres -d {db_name} -Fc -W -f \"{backup_file}\"")
        return 1

    print(f"[+] Output file: {backup_file}")
    print("[*] Prompting PostgreSQL administrator password interactively via pg_dump (-W)...")

    dump_cmd = [
        str(pg_dump_bin),
        "-h", "127.0.0.1",
        "-p", "5432",
        "-U", "postgres",
        "-d", db_name,
        "-Fc",
        "-W",
        "-f", str(backup_file),
    ]

    clean_env = {k: v for k, v in os.environ.items() if k != "PGPASSWORD"}

    res = subprocess.run(dump_cmd, env=clean_env, shell=False)
    if res.returncode != 0:
        print(f"[-] pg_dump failed with exit code {res.returncode}.")
        if backup_file.exists() and backup_file.stat().st_size == 0:
            backup_file.unlink(missing_ok=True)
        return 1

    if not backup_file.exists() or backup_file.stat().st_size == 0:
        print("[-] Backup file was not created or is empty.")
        return 1

    size = backup_file.stat().st_size
    print(f"[+] Backup created successfully: {backup_file.name} ({size} bytes).")

    if pg_restore_bin.exists():
        res_list = subprocess.run(
            [str(pg_restore_bin), "--list", str(backup_file)],
            capture_output=True,
            text=True,
        )
        if res_list.returncode == 0:
            toc_entries = len(res_list.stdout.splitlines())
            print(f"[+] Backup archive header validated via pg_restore --list ({toc_entries} TOC entries).")
            print("[*] NOTE: Header readability verifies archive format integrity; it does NOT constitute")
            print("    a complete database restore recovery test (which requires restoring to an isolated database).")
        else:
            print(f"[-] pg_restore --list warning: {res_list.stderr.strip()}")
            return 1
    return 0


def resume_interrupted_init() -> int:
    """
    Executes controlled recovery of nirmaan_staging from the interrupted Phase 2B.8.1B.1.12 state.
    """
    print("=" * 70)
    print("NIRMAAN LIVE POSTGRESQL STAGING RECOVERY (--resume-interrupted-init)")
    print("=" * 70)
    print(f"Host:      127.0.0.1:5432")
    print(f"Target DB: {TARGET_DATABASE}")
    print("Mode:      Controlled Recovery of Interrupted Provisioning State")
    print("-" * 70)

    if not sys.stdin.isatty():
        print("[-] Error: Controlled recovery requires an interactive terminal (TTY).")
        return 1

    # Pre-flight backup collision check
    backup_file = _REPO_ROOT / "backups" / f"{TARGET_DATABASE}_initial.dump"
    safe_backup, backup_reason = check_backup_destination(backup_file, _REPO_ROOT)
    if not safe_backup:
        print(f"[-] Pre-flight backup check failed: {backup_reason}")
        return 1
    print(f"[+] Pre-flight backup check passed: {backup_reason}")

    # Explicit operator confirmation
    try:
        conf = input("\nConfirm resuming interrupted initialization of 'nirmaan_staging' (Type 'yes' to proceed): ").strip()
        if conf.lower() != "yes":
            print("[-] Operator confirmation was not 'yes'. Aborting recovery without modifying database.")
            return 1
    except (KeyboardInterrupt, EOFError):
        print("\n[-] Operation cancelled by operator.")
        return 1

    # Ingest verified credentials interactively
    print("\n--- Enter Verified Service-Role and Administrator Credentials (Masked) ---")
    try:
        admin_pass = getpass.getpass("Enter password for 'postgres' administrator: ")
        migrator_pass = getpass.getpass("Enter password for 'nirmaan_migrator': ")
        app_pass = getpass.getpass("Enter password for 'nirmaan_app': ")
        readonly_pass = getpass.getpass("Enter password for 'nirmaan_readonly': ")
    except (KeyboardInterrupt, EOFError):
        print("\n[-] Password entry cancelled.")
        return 1

    if not (admin_pass.strip() and migrator_pass.strip() and app_pass.strip() and readonly_pass.strip()):
        print("[-] Error: Passwords cannot be blank.")
        return 1

    passwords = {
        "postgres": admin_pass,
        "nirmaan_migrator": migrator_pass,
        "nirmaan_app": app_pass,
        "nirmaan_readonly": readonly_pass,
    }

    # Step 1: Verify service-role and admin authentication
    print("\n[+] Verifying functional authentication for all 4 roles...")
    auth_ok, auth_reason = verify_service_role_authentication(TARGET_DATABASE, passwords)
    if not auth_ok:
        print(f"[-] Authentication verification failed: {auth_reason}")
        return 1
    print(f"[+] {auth_reason}")

    # Step 2: Connect as postgres to inspect interrupted catalog state
    print(f"\n[+] Inspecting live catalog of '{TARGET_DATABASE}' as administrator...")
    admin_staging_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_pass,
        host="127.0.0.1",
        port=5432,
        database=TARGET_DATABASE,
    )
    try:
        engine_admin = create_engine(admin_staging_url, isolation_level="AUTOCOMMIT", echo=False)
        with engine_admin.connect() as conn:
            cat_ok, cat_reason, meta = verify_interrupted_catalog_state(conn, TARGET_DATABASE)
            if not cat_ok:
                print(f"[-] Catalog inspection failed: {cat_reason}")
                print("[-] FAIL-CLOSED: Refusing to proceed against database with unexpected state.")
                return 1
            print(f"[+] Catalog inspection passed: {cat_reason}")
        engine_admin.dispose()
    except Exception as exc:
        print(f"[-] Error connecting to '{TARGET_DATABASE}': {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    # Step 3: Apply Alembic Migrations to head under nirmaan_migrator
    print("\n[+] Applying Alembic migrations to head under 'nirmaan_migrator'...")
    migrator_url = URL.create(
        "postgresql+psycopg",
        username="nirmaan_migrator",
        password=migrator_pass,
        host="127.0.0.1",
        port=5432,
        database=TARGET_DATABASE,
    )
    try:
        engine_migrator = create_engine(migrator_url, echo=False)
        with engine_migrator.connect() as conn:
            cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            conn.commit()
            print("[+] Alembic migration upgrade to head (0002_add_assignment_due_date) completed successfully.")
        engine_migrator.dispose()
    except Exception as exc:
        print(f"[-] Alembic migration error under 'nirmaan_migrator': {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    # Step 4: Apply least-privilege table grants (02_grant_privileges.sql) under postgres
    print("\n[+] Applying least-privilege table grants and transferring ownership under administrator...")
    try:
        engine_admin = create_engine(admin_staging_url, isolation_level="AUTOCOMMIT", echo=False)
        with engine_admin.connect() as conn:
            grants_path = _BACKEND_DIR / "db" / "roles" / "02_grant_privileges.sql"
            sql_statements = split_sql_statements(grants_path.read_text(encoding="utf-8"))
            for stmt in sql_statements:
                conn.execute(text(stmt))
            print(f"[+] Applied {len(sql_statements)} privilege grants and verified ownership transfers.")
        engine_admin.dispose()
    except Exception as exc:
        print(f"[-] Error applying table grants: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    # Step 5: Full Deep Verification of Live PostgreSQL Catalog
    print("\n" + "=" * 70)
    print("LIVE SCHEMA AND SECURITY VERIFICATION REPORT")
    print("=" * 70)
    try:
        engine_admin = create_engine(admin_staging_url, isolation_level="AUTOCOMMIT", echo=False)
        with engine_admin.connect() as conn:
            state_status, state_reason, state_meta = inspect_database_safety(conn, TARGET_DATABASE, created_by_current_run=False)
            if state_status != "ALREADY_INITIALIZED":
                print(f"[-] Post-migration safety inspection failed: [{state_status}] {state_reason}")
                return 1
            print(f"[+] State B Verification: [{state_status}] {state_reason}")

            # Detailed constraints and index audit
            pk_count = conn.execute(
                text("SELECT count(*) FROM information_schema.table_constraints WHERE table_schema = 'public' AND constraint_type = 'PRIMARY KEY';")
            ).scalar()
            fk_count = conn.execute(
                text("SELECT count(*) FROM information_schema.table_constraints WHERE table_schema = 'public' AND constraint_type = 'FOREIGN KEY';")
            ).scalar()
            idx_count = conn.execute(text("SELECT count(*) FROM pg_indexes WHERE schemaname = 'public';")).scalar()
            chk_count = conn.execute(
                text("SELECT count(*) FROM information_schema.table_constraints WHERE table_schema = 'public' AND constraint_type = 'CHECK';")
            ).scalar()
            print(f"[+] Integrity Constraints: Primary Keys={pk_count}, Foreign Keys={fk_count}, Checks={chk_count}, Indexes={idx_count}")

            # Verify append-only trigger status
            trg_rows = conn.execute(
                text("""
                SELECT tgname, tgenabled, relname
                FROM pg_trigger t
                JOIN pg_class c ON t.tgrelid = c.oid
                JOIN pg_namespace n ON c.relnamespace = n.oid
                WHERE n.nspname = 'public'
                  AND tgname IN ('trg_audit_logs_append_only', 'trg_assignment_history_append_only');
                """)
            ).fetchall()
            for tg in trg_rows:
                status_str = "ENABLED (Origin)" if tg[1] == "O" else f"STATUS({tg[1]})"
                print(f"[+] Trigger '{tg[0]}' on '{tg[2]}': {status_str}")

        engine_admin.dispose()
    except Exception as exc:
        print(f"[-] Deep catalog verification error: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    # Step 6: Initial Backup using pg_dump
    pg_dump_bin = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_dump.exe")
    pg_restore_bin = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe")

    backup_rc = run_backup(pg_dump_bin, pg_restore_bin, backup_file, TARGET_DATABASE)
    if backup_rc != 0:
        print("[-] Backup step failed. See logs above.")
        return backup_rc

    print("\n" + "=" * 70)
    print("STATUS: CONTROLLED STAGING RECOVERY AND INITIALIZATION COMPLETE")
    print("=" * 70)
    return 0


def init_staging() -> int:
    """Standard fresh initialization workflow."""
    print("=" * 70)
    print("NIRMAAN POSTGRESQL 16 LIVE STAGING INITIALIZER (RELEASE GATE)")
    print("=" * 70)
    print(f"Host:      127.0.0.1:5432")
    print(f"Database:  {TARGET_DATABASE}")
    print("Auth:      Interactive masked prompts (not persisted to disk, env, or logs)")
    print("-" * 70)

    psql_bin = Path(r"C:\Program Files\PostgreSQL\16\bin\psql.exe")
    pg_dump_bin = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_dump.exe")
    pg_restore_bin = Path(r"C:\Program Files\PostgreSQL\16\bin\pg_restore.exe")

    backup_file = _REPO_ROOT / "backups" / f"{TARGET_DATABASE}_initial.dump"
    safe_backup, backup_reason = check_backup_destination(backup_file, _REPO_ROOT)
    if not safe_backup:
        print(f"[-] Pre-flight backup check failed: {backup_reason}")
        return 1
    print(f"[+] Pre-flight backup check passed: {backup_reason}")

    try:
        admin_pass = getpass.getpass("Enter password for PostgreSQL administrator ('postgres'): ")
    except (KeyboardInterrupt, EOFError):
        print("\n[-] Operation cancelled by user.")
        return 1

    if not admin_pass.strip():
        print("[-] Error: Password cannot be blank.")
        return 1

    admin_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_pass,
        host="127.0.0.1",
        port=5432,
        database="postgres",
    )

    created_by_current_run = False
    try:
        engine_admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", echo=False)
        with engine_admin.connect() as conn:
            ident = conn.execute(text("SELECT current_database(), current_user, version();")).fetchone()
            print(f"\n[+] Connected to '{ident[0]}' as '{ident[1]}'")
            print(f"[+] Server: {ident[2].splitlines()[0]}")

            db_row = conn.execute(
                text("SELECT datname, pg_get_userbyid(datdba) FROM pg_database WHERE datname = :target;"),
                {"target": TARGET_DATABASE},
            ).fetchone()

            if db_row is None:
                print(f"\n[+] Database '{TARGET_DATABASE}' does not exist. Creating with owner 'postgres'...")
                conn.execute(text(f"CREATE DATABASE {TARGET_DATABASE} WITH OWNER postgres;"))
                print(f"[+] Database '{TARGET_DATABASE}' created successfully.")
                created_by_current_run = True
            else:
                db_owner = db_row[1]
                if db_owner != "postgres":
                    print(f"\n[-] FAIL-CLOSED: Database '{TARGET_DATABASE}' exists but owner is '{db_owner}' (expected 'postgres').")
                    print("[-] Aborting to prevent operating on an unexpected database.")
                    return 1
                print(f"\n[*] Database '{TARGET_DATABASE}' already exists (Owner: {db_owner}). Checking catalog state...")
        engine_admin.dispose()
    except Exception as exc:
        print(f"\n[-] Authentication or connection error on 'postgres' database.")
        print(f"[-] Details: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    staging_admin_url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=admin_pass,
        host="127.0.0.1",
        port=5432,
        database=TARGET_DATABASE,
    )

    db_status = "UNKNOWN"
    try:
        engine_staging = create_engine(staging_admin_url, isolation_level="AUTOCOMMIT", echo=False)
        with engine_staging.connect() as conn:
            db_status, status_reason, meta = inspect_database_safety(conn, TARGET_DATABASE, created_by_current_run)
            print(f"[+] Database safety inspection: [{db_status}] {status_reason}")

            if db_status == "PREEXISTING_EMPTY_OR_PARTIAL":
                print(f"\n[-] FAIL-CLOSED: Refusing to automatically migrate or modify pre-existing database.")
                print(f"[-] Reason: {status_reason}")
                print("[-] To resume an interrupted installation with verified credentials, use:")
                print(f"    python {Path(__file__).name} --resume-interrupted-init")
                return 1

            if db_status == "ALREADY_INITIALIZED":
                print("\n[*] Pre-existing database is already fully initialized at Alembic head with 16 application tables.")
                print("[*] Skipping schema creation to prevent redundant/conflicting operations.")
            elif db_status == "DATABASE_CREATED_BY_CURRENT_RUN":
                print("\n[+] Database was confirmed absent and created by current execution. Proceeding with role setup...")
                roles_statements = [
                    "REVOKE ALL ON SCHEMA public FROM PUBLIC",
                    """
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nirmaan_migrator') THEN
                            CREATE ROLE nirmaan_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nirmaan_app') THEN
                            CREATE ROLE nirmaan_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nirmaan_readonly') THEN
                            CREATE ROLE nirmaan_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
                        END IF;
                    END
                    $$;
                    """,
                    f"GRANT CONNECT ON DATABASE {TARGET_DATABASE} TO nirmaan_migrator, nirmaan_app, nirmaan_readonly",
                    "GRANT USAGE, CREATE ON SCHEMA public TO nirmaan_migrator",
                    "GRANT USAGE ON SCHEMA public TO nirmaan_app, nirmaan_readonly",
                    "REVOKE CREATE ON SCHEMA public FROM nirmaan_app, nirmaan_readonly",
                ]
                for stmt in roles_statements:
                    conn.execute(text(stmt.strip()))
                print("[+] Roles and schema usage rights provisioned.")

                ok_passwords = assign_role_passwords_psql(psql_bin, TARGET_DATABASE, REQUIRED_ROLES)
                if not ok_passwords:
                    print("[-] Native role password assignment failed or cancelled. Halting safely.")
                    return 1

        engine_staging.dispose()
    except Exception as exc:
        print(f"\n[-] Error during database inspection or role provisioning.")
        print(f"[-] Details: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    if db_status == "DATABASE_CREATED_BY_CURRENT_RUN":
        print("\n[+] Applying Alembic migrations to head under administrator connection...")
        try:
            engine_migrator = create_engine(staging_admin_url, echo=False)
            with engine_migrator.connect() as conn:
                cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                conn.commit()
                print("[+] Alembic migration upgrade to head completed successfully.")
            engine_migrator.dispose()
        except Exception as exc:
            print(f"\n[-] Alembic migration error: {type(exc).__name__}: {str(exc).splitlines()[0]}")
            return 1

        print("\n[+] Applying least-privilege table grants and transferring table ownership...")
        try:
            engine_staging_admin = create_engine(staging_admin_url, isolation_level="AUTOCOMMIT", echo=False)
            with engine_staging_admin.connect() as conn:
                grants_path = _BACKEND_DIR / "db" / "roles" / "02_grant_privileges.sql"
                sql_statements = split_sql_statements(grants_path.read_text(encoding="utf-8"))
                for stmt in sql_statements:
                    conn.execute(text(stmt))
                print(f"[+] Applied {len(sql_statements)} privilege grants and transferred ownership to 'nirmaan_migrator'.")
            engine_staging_admin.dispose()
        except Exception as exc:
            print(f"\n[-] Error applying table grants: {type(exc).__name__}: {str(exc).splitlines()[0]}")
            return 1

    print("\n" + "=" * 70)
    print("LIVE CATALOG VERIFICATION REPORT")
    print("=" * 70)
    try:
        engine_staging_admin = create_engine(staging_admin_url, isolation_level="AUTOCOMMIT", echo=False)
        with engine_staging_admin.connect() as conn:
            tables = conn.execute(
                text("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                ORDER BY table_name;
                """)
            ).fetchall()
            table_names = [t[0] for t in tables]
            print(f"[+] Total Base Tables in '{TARGET_DATABASE}': {len(table_names)}")
            for idx, t in enumerate(table_names, 1):
                print(f"    {idx:2d}. {t}")

            rev = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
            print(f"\n[+] Current Alembic Revision in Database: {rev}")

            triggers = conn.execute(
                text("""
                SELECT trigger_name, event_manipulation, event_object_table, action_statement
                FROM information_schema.triggers
                WHERE trigger_schema = 'public'
                ORDER BY trigger_name;
                """)
            ).fetchall()
            print(f"[+] Live Append-Only Triggers: {len(triggers)}")
            for trg in triggers:
                print(f"    - {trg[0]} on {trg[2]} ({trg[1]})")
        engine_staging_admin.dispose()
    except Exception as exc:
        print(f"\n[-] Catalog verification error: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return 1

    backup_rc = run_backup(pg_dump_bin, pg_restore_bin, backup_file, TARGET_DATABASE)
    if backup_rc != 0:
        print("[-] Backup step failed. See logs above.")
        return backup_rc

    print("\n" + "=" * 70)
    print("STATUS: STAGING INITIALIZATION COMPLETE AND VERIFIED")
    print("=" * 70)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="NIRMAAN PostgreSQL 16 Staging Initializer & Recovery Manager")
    parser.add_argument(
        "--resume-interrupted-init",
        action="store_true",
        help="Resume interrupted live initialization of nirmaan_staging using verified role credentials.",
    )
    args = parser.parse_args()

    if args.resume_interrupted_init:
        return resume_interrupted_init()
    return init_staging()


if __name__ == "__main__":
    sys.exit(main())
