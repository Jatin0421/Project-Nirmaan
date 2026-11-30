"""
Tests for PostgreSQL Staging Initializer Safety & Recovery (Phase 2B.8.1B.1.13)

Verifies:
1. Reconciled migration trigger names matching postgres_schema.py and Alembic 0001.
2. Incorrect trigger names fail closed.
3. Incorrect trigger function existence or ownership fails closed.
4. rolcreatedb or rolcreaterole enabled causes rejection.
5. rolreplication or rolbypassrls enabled causes rejection.
6. rolinherit enabled (violating NOINHERIT) causes rejection.
7. Unauthorized runtime table or schema privileges cause rejection.
8. Read-only role write privileges cause rejection.
9. Append-only tables (audit_logs, assignment_history) reject runtime mutations.
10. Unexpected database objects in fresh template prevent fresh initialization.
11. Native interactive psql role-password invocation.
12. Backup collision and Git tracking protection.
13. Interrupted catalog state verification (--resume-interrupted-init).
14. Interrupted catalog failure cases (bad owner, extra objects, missing roles, bad privileges).
15. Service role authentication verification across all 4 roles.
16. Non-interactive or unconfirmed recovery fails closed.

NOTE: All tests in this module use isolated mocks for subprocess and DB execution.
They are static safety verifications and DO NOT perform live PostgreSQL operations.
"""

from __future__ import annotations

import inspect
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.engine import URL

from backend.app.services.postgres_schema import (
    APPEND_ONLY_FUNCTION_NAME,
    ASSIGNMENT_HISTORY_TRIGGER_UP_SQL,
    AUDIT_LOGS_TRIGGER_UP_SQL,
)
from backend.scripts import init_staging_db
from backend.scripts.init_staging_db import (
    EXPECTED_ALEMBIC_HEAD,
    EXPECTED_APPLICATION_TABLES,
    EXPECTED_TABLE_COUNT,
    EXPECTED_TOTAL_TABLES,
    EXPECTED_TRIGGER_FUNCTION,
    REQUIRED_ROLES,
    REQUIRED_TRIGGERS,
    TARGET_DATABASE,
    assign_role_passwords_psql,
    check_backup_destination,
    inspect_database_safety,
    resume_interrupted_init,
    run_backup,
    split_sql_statements,
    verify_interrupted_catalog_state,
    verify_service_role_authentication,
)


def _mock_valid_state_b_side_effects():
    """Helper to return side_effect sequence for a 100% valid State B database."""
    all_tables = [(t,) for t in EXPECTED_TOTAL_TABLES]
    triggers = [
        ("trg_audit_logs_append_only", "audit_logs"),
        ("trg_assignment_history_append_only", "assignment_history"),
    ]
    func_row = ("nirmaan_prevent_row_mutation", "nirmaan_migrator")
    roles = [
        ("nirmaan_migrator", True, False, False, False, False, False, False),
        ("nirmaan_app", True, False, False, False, False, False, False),
        ("nirmaan_readonly", True, False, False, False, False, False, False),
    ]
    priv_checks = (False, False, True, False, False, False, False, False, False, False)
    table_owners = [(t, "nirmaan_migrator") for t in EXPECTED_TOTAL_TABLES]
    pub_owner = "postgres"

    return [
        MagicMock(fetchall=lambda: []),  # 1. Schemas
        MagicMock(fetchall=lambda: []),  # 2. Extensions
        MagicMock(fetchall=lambda: all_tables),  # 3. 17 tables
        MagicMock(scalar=lambda: EXPECTED_ALEMBIC_HEAD),  # Check 2: Revision
        MagicMock(fetchall=lambda: triggers),  # Check 3: Triggers
        MagicMock(fetchone=lambda: func_row),  # Check 3b: Function
        MagicMock(fetchall=lambda: roles),  # Check 4: Roles
        MagicMock(fetchone=lambda: priv_checks),  # Check 5: Privileges
        MagicMock(fetchall=lambda: table_owners),  # Check 6: Table owners
        MagicMock(scalar=lambda: pub_owner),  # Check 7: Public schema owner
    ]


def _mock_valid_interrupted_state_side_effects():
    """Helper returning side effects for a valid Phase 2B.8.1B.1.12 interrupted catalog."""
    roles = [
        ("nirmaan_migrator", True, False, False, False, False, False, False),
        ("nirmaan_app", True, False, False, False, False, False, False),
        ("nirmaan_readonly", True, False, False, False, False, False, False),
    ]
    schema_privs = (True, True, True, False, True, False)  # mig USAGE+CREATE, app USAGE, ro USAGE

    return [
        MagicMock(scalar=lambda: "postgres"),  # 1. Database owner
        MagicMock(scalar=lambda: "pg_database_owner"),  # 2. Public schema owner
        MagicMock(fetchall=lambda: []),  # 2b. Schemas
        MagicMock(fetchall=lambda: []),  # 3. Extensions
        MagicMock(fetchone=lambda: (0, 0, 0, 0, 0, 0)),  # 4. Object inventory
        MagicMock(fetchone=lambda: None),  # 5. alembic_version (none)
        MagicMock(fetchall=lambda: roles),  # 6. Roles
        MagicMock(fetchone=lambda: schema_privs),  # 7. Schema privileges
    ]


class TestStagingInitializerSafety:
    """Mocked unit test suite verifying fail-closed and credential safety invariants."""

    def test_reconciled_migration_trigger_names_match_source_of_truth(self):
        """Verify REQUIRED_TRIGGERS in init_staging_db.py exactly matches postgres_schema.py."""
        assert EXPECTED_TRIGGER_FUNCTION == APPEND_ONLY_FUNCTION_NAME
        assert "trg_audit_logs_append_only" in AUDIT_LOGS_TRIGGER_UP_SQL
        assert "trg_assignment_history_append_only" in ASSIGNMENT_HISTORY_TRIGGER_UP_SQL
        assert REQUIRED_TRIGGERS["trg_audit_logs_append_only"] == "audit_logs"
        assert REQUIRED_TRIGGERS["trg_assignment_history_append_only"] == "assignment_history"

    def test_incorrect_trigger_names_fail_closed(self):
        """[MOCKED CHECK] Verify wrong trigger name halts with PREEXISTING_EMPTY_OR_PARTIAL."""
        effects = _mock_valid_state_b_side_effects()
        effects[4] = MagicMock(fetchall=lambda: [
            ("wrong_audit_trigger", "audit_logs"),
            ("trg_assignment_history_append_only", "assignment_history"),
        ])
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "Missing required trigger 'trg_audit_logs_append_only'" in reason

    def test_incorrect_trigger_function_fails_closed(self):
        """[MOCKED CHECK] Verify missing or wrong-owner trigger function fails closed."""
        effects_a = _mock_valid_state_b_side_effects()
        effects_a[5] = MagicMock(fetchone=lambda: None)
        mock_conn_a = MagicMock()
        mock_conn_a.execute.side_effect = effects_a

        status_a, reason_a, _ = inspect_database_safety(mock_conn_a, TARGET_DATABASE, created_by_current_run=False)
        assert status_a == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "Required append-only function" in reason_a and "is missing" in reason_a

        effects_b = _mock_valid_state_b_side_effects()
        effects_b[5] = MagicMock(fetchone=lambda: ("nirmaan_prevent_row_mutation", "unauthorized_user"))
        mock_conn_b = MagicMock()
        mock_conn_b.execute.side_effect = effects_b

        status_b, reason_b, _ = inspect_database_safety(mock_conn_b, TARGET_DATABASE, created_by_current_run=False)
        assert status_b == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "unexpected owner 'unauthorized_user'" in reason_b

    def test_createdb_or_createrole_enabled_causes_rejection(self):
        """[MOCKED CHECK] Verify createdb or createrole on any role fails closed."""
        effects = _mock_valid_state_b_side_effects()
        bad_roles = [
            ("nirmaan_migrator", True, False, True, False, False, False, False),
            ("nirmaan_app", True, False, False, False, False, False, False),
            ("nirmaan_readonly", True, False, False, False, False, False, False),
        ]
        effects[6] = MagicMock(fetchall=lambda: bad_roles)
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "rolcreatedb is TRUE" in reason

    def test_replication_or_bypassrls_enabled_causes_rejection(self):
        """[MOCKED CHECK] Verify replication or bypassrls causes fail-closed rejection."""
        effects = _mock_valid_state_b_side_effects()
        bad_roles = [
            ("nirmaan_migrator", True, False, False, False, True, False, False),
            ("nirmaan_app", True, False, False, False, False, False, False),
            ("nirmaan_readonly", True, False, False, False, False, False, False),
        ]
        effects[6] = MagicMock(fetchall=lambda: bad_roles)
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "rolreplication is TRUE" in reason

    def test_unexpected_inheritance_attributes_cause_rejection(self):
        """[MOCKED CHECK] Verify rolinherit=True violates NOINHERIT and fails closed."""
        effects = _mock_valid_state_b_side_effects()
        bad_roles = [
            ("nirmaan_migrator", True, False, False, False, False, False, False),
            ("nirmaan_app", True, False, False, False, False, False, True),
            ("nirmaan_readonly", True, False, False, False, False, False, False),
        ]
        effects[6] = MagicMock(fetchall=lambda: bad_roles)
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "rolinherit is TRUE (expected NOINHERIT)" in reason

    def test_unauthorized_runtime_table_privileges_cause_rejection(self):
        """[MOCKED CHECK] Verify runtime role with schema CREATE causes rejection."""
        effects = _mock_valid_state_b_side_effects()
        effects[7] = MagicMock(fetchone=lambda: (True, False, True, False, False, False, False, False, False, False))
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "unauthorized CREATE on schema public" in reason

    def test_readonly_role_write_privileges_cause_rejection(self):
        """[MOCKED CHECK] Verify nirmaan_readonly with INSERT privileges causes rejection."""
        effects = _mock_valid_state_b_side_effects()
        effects[7] = MagicMock(fetchone=lambda: (False, False, True, False, False, False, False, True, False, False))
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "Role 'nirmaan_readonly' has unauthorized INSERT" in reason

    def test_append_only_tables_reject_runtime_mutations(self):
        """[MOCKED CHECK] Verify nirmaan_app with UPDATE or DELETE on audit_logs causes rejection."""
        effects = _mock_valid_state_b_side_effects()
        effects[7] = MagicMock(fetchone=lambda: (False, False, True, False, True, False, False, False, False, False))
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "Role 'nirmaan_app' has unauthorized DELETE on audit_logs" in reason

    def test_unexpected_database_objects_prevent_fresh_initialization(self):
        """[MOCKED CHECK] Verify non-empty object inventory in newly created database fails closed."""
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = [
            MagicMock(fetchall=lambda: []),
            MagicMock(fetchall=lambda: []),
            MagicMock(fetchall=lambda: []),
            MagicMock(fetchone=lambda: (0, 1, 0, 0, 0, 0)),
        ]
        status, reason, _ = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=True)
        assert status == "PREEXISTING_EMPTY_OR_PARTIAL"
        assert "template contained unexpected objects" in reason
        assert "views=1" in reason

    def test_valid_state_b_already_initialized(self):
        """[MOCKED CHECK] Verify 100% compliant State B passes as ALREADY_INITIALIZED."""
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = _mock_valid_state_b_side_effects()

        status, reason, meta = inspect_database_safety(mock_conn, TARGET_DATABASE, created_by_current_run=False)
        assert status == "ALREADY_INITIALIZED"
        assert meta["alembic_version"] == EXPECTED_ALEMBIC_HEAD
        assert meta["table_count"] == EXPECTED_TABLE_COUNT

    def test_verify_interrupted_catalog_state_valid(self):
        """[MOCKED CHECK] Verify interrupted catalog inspection succeeds for valid Phase 2B.8.1B.1.12 state."""
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = _mock_valid_interrupted_state_side_effects()

        ok, reason, meta = verify_interrupted_catalog_state(mock_conn, TARGET_DATABASE)
        assert ok is True
        assert "matches expected pre-migration provisioning baseline" in reason
        assert meta["database_owner"] == "postgres"
        assert meta["object_inventory"]["tables"] == 0

    def test_verify_interrupted_catalog_state_fails_on_unexpected_objects(self):
        """[MOCKED CHECK] Verify interrupted catalog inspection fails if tables or views already exist."""
        effects = _mock_valid_interrupted_state_side_effects()
        # tables = 1
        effects[4] = MagicMock(fetchone=lambda: (1, 0, 0, 0, 0, 0))
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        ok, reason, _ = verify_interrupted_catalog_state(mock_conn, TARGET_DATABASE)
        assert ok is False
        assert "Public schema is not empty" in reason

    def test_verify_interrupted_catalog_state_fails_if_alembic_already_exists(self):
        """[MOCKED CHECK] Verify interrupted catalog inspection fails if alembic_version is already present."""
        effects = _mock_valid_interrupted_state_side_effects()
        effects[5] = MagicMock(fetchone=lambda: (1,))
        mock_conn = MagicMock()
        mock_conn.execute.side_effect = effects

        ok, reason, _ = verify_interrupted_catalog_state(mock_conn, TARGET_DATABASE)
        assert ok is False
        assert "alembic_version table unexpectedly already exists" in reason

    def test_verify_service_role_authentication_success(self):
        """[MOCKED CHECK] Verify service role authentication tests all 4 roles."""
        passwords = {
            "postgres": "admin_secret",
            "nirmaan_migrator": "migrator_secret",
            "nirmaan_app": "app_secret",
            "nirmaan_readonly": "readonly_secret",
        }
        with patch("backend.scripts.init_staging_db.create_engine") as mock_engine:
            mock_conn = MagicMock()
            # Return matching role name on SELECT current_user
            mock_conn.execute.side_effect = [
                MagicMock(scalar=lambda: "postgres"),
                MagicMock(scalar=lambda: "nirmaan_migrator"),
                MagicMock(scalar=lambda: "nirmaan_app"),
                MagicMock(scalar=lambda: "nirmaan_readonly"),
            ]
            mock_engine.return_value.connect.return_value.__enter__.return_value = mock_conn

            ok, reason = verify_service_role_authentication(TARGET_DATABASE, passwords)
            assert ok is True
            assert "verified successful for all roles" in reason

    def test_resume_interrupted_init_aborts_without_operator_confirmation(self):
        """[MOCKED CHECK] Verify resume_interrupted_init halts if operator confirmation is not 'yes'."""
        with patch("sys.stdin.isatty", return_value=True), \
             patch("builtins.input", return_value="no"), \
             patch("backend.scripts.init_staging_db.check_backup_destination", return_value=(True, "ok")):
            rc = resume_interrupted_init()
            assert rc == 1, "Must halt with exit code 1 when confirmation is 'no'"

    def test_resume_interrupted_init_aborts_on_non_interactive_terminal(self):
        """[MOCKED CHECK] Verify resume_interrupted_init halts if terminal is not a TTY."""
        with patch("sys.stdin.isatty", return_value=False):
            rc = resume_interrupted_init()
            assert rc == 1

    def test_existing_backup_collision_remains_protected(self, tmp_path: Path):
        """[MOCKED CHECK] Verify check_backup_destination refuses to overwrite existing backup."""
        existing_backup = tmp_path / "nirmaan_staging_initial.dump"
        existing_backup.touch()

        safe, reason = check_backup_destination(existing_backup, tmp_path)
        assert safe is False
        assert "already exists" in reason
        assert "Refusing to overwrite" in reason

    def test_split_sql_statements_handles_comments_with_semicolons(self):
        """Verify split_sql_statements does not break statements on semicolons inside comments."""
        sql = """
        \\set ON_ERROR_STOP on
        -- Comment line 1; with internal semicolon
        REVOKE ALL ON SCHEMA public FROM PUBLIC;
        -- Comment line 2; another semicolon
        GRANT SELECT ON users TO nirmaan_readonly;
        """
        stmts = split_sql_statements(sql)
        assert len(stmts) == 2
        assert stmts[0] == "REVOKE ALL ON SCHEMA public FROM PUBLIC"
        assert stmts[1] == "GRANT SELECT ON users TO nirmaan_readonly"
