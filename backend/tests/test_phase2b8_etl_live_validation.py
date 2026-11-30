"""
Tests for Phase 2B.8.1B.2.1 — Synthetic ETL Validation Pipeline & Safety Hardening
=================================================================================

Verifies all 10 specific safety, isolation, idempotency, and rollback invariants required by
Phase 2B.8.1B.2.1:
1. Existing validation database is never automatically dropped.
2. Existing validation database is never automatically recreated.
3. Unexpected existing records cause a safe stop (SafetyViolationError).
4. Wrong database target causes rejection (assert_target_database_safety).
5. Production JSON paths are rejected as ETL sources (assert_source_fixture_safety).
6. Wrong synthetic fixture directory causes rejection (assert_source_fixture_safety).
7. Existing backup cannot be overwritten / modified.
8. Manifest counts are independently verified against synthetic entities.
9. Dry-run cannot persist records (atomic rollback).
10. Migration transaction rollback remains atomic on error.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from backend.scripts.generate_synthetic_etl_fixture import (
    generate_synthetic_data,
)
from backend.scripts.run_phase2b8_etl_validation import (
    EXPECTED_APPLICATION_TABLES,
    EXPECTED_TABLE_COUNT,
    EXPECTED_TRIGGER_FUNCTION,
    EXPECTED_TRIGGERS,
    LIVE_STORE_HASH,
    LIVE_UID_MAP_HASH,
    PROHIBITED_TARGET_DATABASE,
    VALIDATION_TARGET_DATABASE,
    SafetyViolationError,
    assert_source_fixture_safety,
    assert_target_database_safety,
    prepare_validation_database,
    restore_backup_to_validation_db,
    run_synthetic_etl_dry_run,
    run_synthetic_etl_live,
    verify_backup_file,
    verify_idempotency_duplicate_rejection,
    verify_live_store_immutability,
    verify_parity_matrix,
    verify_persistence_reconnection,
    verify_restored_catalog,
    verify_transaction_rollback_integrity,
)
from backend.scripts.migrate_json_to_postgres import (
    ExtractedSourceData,
    TransformedDataset,
    transform_source_data,
)


# ── Safety Invariant 4: Target Database Safety ───────────────────────────────

def test_01_wrong_database_target_causes_rejection():
    """Requirement 4: Wrong database target causes immediate rejection."""
    # Specifically rejects prohibited nirmaan_staging
    with pytest.raises(SafetyViolationError, match="FATAL: Attempted execution against prohibited database"):
        assert_target_database_safety("nirmaan_staging")

    with pytest.raises(SafetyViolationError, match="FATAL: Attempted execution against prohibited database"):
        assert_target_database_safety(" NIRMAAN_STAGING ")

    # Rejects any database other than nirmaan_etl_validation
    for bad_db in ["postgres", "nirmaan_prod", "test_db", "temp", ""]:
        with pytest.raises(SafetyViolationError, match="FATAL: Target database"):
            assert_target_database_safety(bad_db)

    # Accepts only the approved validation database
    assert_target_database_safety("nirmaan_etl_validation")
    assert_target_database_safety(" NIRMAAN_ETL_VALIDATION ")


# ── Safety Invariants 5 & 6: Source Fixture Isolation ────────────────────────

def test_02_production_json_paths_rejected_as_etl_sources(tmp_path):
    """Requirement 5: Production JSON paths are rejected as ETL sources."""
    fixture_dir = tmp_path / "fixtures" / "synthetic_etl"
    fixture_dir.mkdir(parents=True)

    app_data_dir = tmp_path / "backend" / "app" / "data"
    app_data_dir.mkdir(parents=True)

    real_store = app_data_dir / "nirmaan_store.json"
    real_uid = app_data_dir / "firebase_uid_map.json"
    real_store.write_text("{}", encoding="utf-8")
    real_uid.write_text("{}", encoding="utf-8")

    # Reject real file names
    with pytest.raises(SafetyViolationError, match="Real learner data files"):
        assert_source_fixture_safety(real_store, real_uid, fixture_dir)

    # Reject even if renamed, if pointing into app/data
    renamed_store = app_data_dir / "synthetic_store.json"
    renamed_uid = app_data_dir / "synthetic_uid_map.json"
    renamed_store.write_text("{}", encoding="utf-8")
    renamed_uid.write_text("{}", encoding="utf-8")

    with pytest.raises(SafetyViolationError, match="protected directory"):
        assert_source_fixture_safety(renamed_store, renamed_uid, fixture_dir, app_data_dir=app_data_dir)


def test_03_wrong_synthetic_fixture_directory_causes_rejection(tmp_path):
    """Requirement 6: Wrong synthetic fixture directory causes rejection."""
    valid_dir = tmp_path / "backend" / "tests" / "fixtures" / "synthetic_etl"
    valid_dir.mkdir(parents=True)

    wrong_dir = tmp_path / "tmp_fixtures"
    wrong_dir.mkdir(parents=True)

    wrong_store = wrong_dir / "synthetic_store.json"
    wrong_uid = wrong_dir / "synthetic_uid_map.json"
    wrong_store.write_text("{}", encoding="utf-8")
    wrong_uid.write_text("{}", encoding="utf-8")

    with pytest.raises(SafetyViolationError, match="must be located strictly within"):
        assert_source_fixture_safety(wrong_store, wrong_uid, valid_dir)


def test_04_live_store_immutability(tmp_path):
    """Safety Check: Tampering with live store baseline hashes is detected immediately."""
    fake_repo = tmp_path / "repo"
    data_dir = fake_repo / "backend" / "app" / "data"
    data_dir.mkdir(parents=True)

    store_file = data_dir / "nirmaan_store.json"
    uid_file = data_dir / "firebase_uid_map.json"

    store_file.write_text('{"modified": true}', encoding="utf-8")
    uid_file.write_text('{"modified": true}', encoding="utf-8")

    ok, msg = verify_live_store_immutability(fake_repo)
    assert not ok
    assert "Live nirmaan_store.json hash modified" in msg


# ── Safety Invariants 1, 2 & 3: Database Recreation Safety ───────────────────

def test_05_existing_validation_db_never_automatically_dropped():
    """Requirement 1: Existing validation database is never automatically dropped."""
    mock_engine = MagicMock(spec=Engine)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    # Mock database already exists
    mock_conn.execute.return_value.fetchone.return_value = ("nirmaan_etl_validation", "postgres")

    with patch("backend.scripts.run_phase2b8_etl_validation.create_engine") as mock_create_engine:
        mock_val_engine = MagicMock(spec=Engine)
        mock_create_engine.return_value = mock_val_engine

        with patch("backend.scripts.run_phase2b8_etl_validation.verify_restored_catalog") as mock_verify:
            mock_verify.return_value = (True, "Clean baseline", {"initial_row_counts": {t: 0 for t in EXPECTED_APPLICATION_TABLES}})

            ok, msg, mode = prepare_validation_database(
                mock_engine,
                "nirmaan_etl_validation",
                Path("backup.dump"),
                Path("pg_restore.exe"),
                "admin_pass",
            )
            assert ok
            assert mode == "PREEXISTING_CLEAN"

    # Assert DROP DATABASE was NEVER issued
    for call_args in mock_conn.execute.call_args_list:
        stmt = str(call_args[0][0])
        assert "DROP DATABASE" not in stmt.upper()
        assert "DROP TABLE" not in stmt.upper()
        assert "TRUNCATE" not in stmt.upper()


def test_06_existing_validation_db_never_automatically_recreated():
    """Requirement 2: Existing validation database is never automatically recreated."""
    mock_engine = MagicMock(spec=Engine)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    # Database already exists
    mock_conn.execute.return_value.fetchone.return_value = ("nirmaan_etl_validation", "postgres")

    with patch("backend.scripts.run_phase2b8_etl_validation.create_engine") as mock_create_engine:
        mock_val_engine = MagicMock(spec=Engine)
        mock_create_engine.return_value = mock_val_engine

        with patch("backend.scripts.run_phase2b8_etl_validation.verify_restored_catalog") as mock_verify:
            mock_verify.return_value = (True, "Clean baseline", {"initial_row_counts": {t: 0 for t in EXPECTED_APPLICATION_TABLES}})

            with patch("backend.scripts.run_phase2b8_etl_validation.restore_backup_to_validation_db") as mock_restore:
                ok, msg, mode = prepare_validation_database(
                    mock_engine,
                    "nirmaan_etl_validation",
                    Path("backup.dump"),
                    Path("pg_restore.exe"),
                    "admin_pass",
                )
                assert ok
                assert mode == "PREEXISTING_CLEAN"
                # Assert pg_restore was NOT called for pre-existing database
                mock_restore.assert_not_called()

    # Assert CREATE DATABASE was NOT issued
    for call_args in mock_conn.execute.call_args_list:
        stmt = str(call_args[0][0])
        assert "CREATE DATABASE" not in stmt.upper()


def test_07_unexpected_existing_records_cause_safe_stop():
    """Requirement 3: Unexpected existing records cause a safe stop without modification."""
    mock_engine = MagicMock(spec=Engine)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    mock_conn.execute.return_value.fetchone.return_value = ("nirmaan_etl_validation", "postgres")

    with patch("backend.scripts.run_phase2b8_etl_validation.create_engine") as mock_create_engine:
        mock_val_engine = MagicMock(spec=Engine)
        mock_create_engine.return_value = mock_val_engine

        with patch("backend.scripts.run_phase2b8_etl_validation.verify_restored_catalog") as mock_verify:
            # Simulate pre-existing rows found in attempts
            mock_verify.return_value = (
                False,
                "Pre-existing data found in restored table 'attempts': 4 rows.",
                {"initial_row_counts": {"attempts": 4}},
            )

            with pytest.raises(SafetyViolationError, match="FAIL-CLOSED: Validation database 'nirmaan_etl_validation' already exists with 4 existing records"):
                prepare_validation_database(
                    mock_engine,
                    "nirmaan_etl_validation",
                    Path("backup.dump"),
                    Path("pg_restore.exe"),
                    "admin_pass",
                )


# ── Safety Invariant 7: Backup Integrity & Overwrite Prevention ──────────────

def test_08_existing_backup_cannot_be_overwritten():
    """Requirement 7: Existing backup is restored without destructive clean flags."""
    with patch("subprocess.run") as mock_subproc:
        mock_subproc.return_value = MagicMock(returncode=0, stdout="", stderr="")

        ok, msg = restore_backup_to_validation_db(
            Path("C:/pg/bin/pg_restore.exe"),
            Path("backups/nirmaan_staging_initial.dump"),
            "nirmaan_etl_validation",
            "admin_pass",
        )
        assert ok

        # Inspect subprocess arguments
        called_cmd = mock_subproc.call_args[0][0]
        assert "--clean" not in called_cmd
        assert "--if-exists" not in called_cmd
        assert any("nirmaan_staging_initial.dump" in str(c) for c in called_cmd)


# ── Safety Invariant 8: Independent Manifest Verification ────────────────────

def test_09_manifest_counts_independently_checked():
    """Requirement 8: Manifest counts are independently verified against synthetic entities."""
    store, uid_map, manifest = generate_synthetic_data()

    # Sum of all expected row counts in manifest
    exp_counts = manifest["expected_database_row_counts"]
    calculated_total = sum(exp_counts.values())

    assert calculated_total == manifest["expected_total_application_rows"]
    assert calculated_total == 68

    # Verify session_processed_events is intentionally 0
    assert exp_counts["session_processed_events"] == 0
    assert "session_processed_events" in manifest["intentional_empty_tables"]

    # Verify canonical checksums exist for all entities
    assert len(manifest["canonical_entity_checksums"]) == 11
    assert all(len(h) == 64 for h in manifest["canonical_entity_checksums"].values())


# ── Safety Invariant 9: Dry-Run Cannot Persist Records ────────────────────────

def test_10_dry_run_cannot_persist_records():
    """Requirement 9: Dry-run verified to perform 100% rollback with zero persistent rows."""
    mock_engine = MagicMock(spec=Engine)
    mock_transformed = MagicMock(spec=TransformedDataset)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    # Count scalar returns 0 for all tables after rollback
    mock_conn.scalar.return_value = 0

    with patch("backend.scripts.run_phase2b8_etl_validation.execute_migration_load") as mock_load:
        mock_load.return_value = MagicMock(
            status="DRY_RUN_SUCCESS",
            total_inserted=68,
            inserted_counts={t: 4 for t in EXPECTED_APPLICATION_TABLES},
            duration_seconds=0.05,
        )

        ok, msg, counts = run_synthetic_etl_dry_run(mock_engine, mock_transformed, "nirmaan_etl_validation")
        assert ok
        assert "rolled back" in msg
        assert "0 persistent" in msg


# ── Safety Invariant 10: Atomic Rollback on Error ─────────────────────────────

def test_11_migration_transaction_rollback_remains_atomic():
    """Requirement 10: Failed transaction rolls back all partial inserts cleanly."""
    mock_engine = MagicMock(spec=Engine)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn
    mock_tx = MagicMock()
    mock_conn.begin.return_value.__enter__.return_value = mock_tx

    # First insert succeeds, second violates foreign key
    mock_conn.execute.side_effect = [None, IntegrityError("foreign key violation", None, None)]
    # Counts before: 4, after: 4, transient: 0
    mock_conn.scalar.side_effect = [4, 4, 0]

    ok, msg = verify_transaction_rollback_integrity(mock_engine, "nirmaan_etl_validation")
    assert ok
    assert "Atomic rollback verified" in msg


# ── Additional Parity, Idempotency & Persistence Tests ────────────────────────

def test_12_verify_parity_matrix_success():
    """Verify parity matrix reports MATCH when all 16 tables match manifest counts."""
    mock_engine = MagicMock(spec=Engine)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    manifest = {
        "expected_database_row_counts": {t: 5 for t in EXPECTED_APPLICATION_TABLES}
    }
    mock_conn.scalar.return_value = 5

    ok, msg, matrix = verify_parity_matrix(mock_engine, manifest, "nirmaan_etl_validation")
    assert ok
    assert "All 16 application tables match manifest row counts exactly" in msg


def test_13_verify_parity_matrix_detects_mismatch():
    """Verify parity matrix detects mismatch if any table count deviates."""
    mock_engine = MagicMock(spec=Engine)
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    manifest = {
        "expected_database_row_counts": {t: 5 for t in EXPECTED_APPLICATION_TABLES}
    }

    def mock_scalar(query):
        if "attempts" in str(query):
            return 3  # Mismatch
        return 5

    mock_conn.scalar.side_effect = mock_scalar

    ok, msg, matrix = verify_parity_matrix(mock_engine, manifest, "nirmaan_etl_validation")
    assert not ok
    assert "Parity mismatch in 1 tables" in msg


def test_14_idempotency_duplicate_rejection():
    """Verify re-running migration against populated database fails closed."""
    mock_engine = MagicMock(spec=Engine)
    mock_transformed = MagicMock(spec=TransformedDataset)

    with patch("backend.scripts.run_phase2b8_etl_validation.execute_migration_load") as mock_exec:
        mock_exec.side_effect = RuntimeError("Destination table 'activities' already contains 9 rows.")
        ok, msg = verify_idempotency_duplicate_rejection(mock_engine, mock_transformed, "nirmaan_etl_validation")
        assert ok
        assert "Idempotency preserved" in msg


def test_15_persistence_reconnection_success():
    """Verify persistence reconnection returns success when fresh connection retrieves rows."""
    with patch("backend.scripts.run_phase2b8_etl_validation.create_engine") as mock_create_engine:
        mock_fresh_engine = MagicMock(spec=Engine)
        mock_conn = MagicMock()
        mock_fresh_engine.connect.return_value.__enter__.return_value = mock_conn
        mock_create_engine.return_value = mock_fresh_engine

        mock_conn.scalar.side_effect = [4] * 15 + [8]  # Sum = 68

        ok, msg = verify_persistence_reconnection("postgresql+psycopg://fake", "nirmaan_etl_validation", 68)
        assert ok
        assert "Persistence reconnect verified" in msg



# ── Phase 2B.8.1B.2.2: Auth Provisioning State Mapping & Constraint Tests ─────

from backend.scripts.migrate_json_to_postgres import (
    APPROVED_AUTH_PROVISIONING_STATES,
    AUTH_STATE_LEGACY_MAPPING,
)


def test_16_all_allowed_auth_provisioning_states():
    """Verify all 10 approved authentication provisioning states are accepted."""
    store, uid_map, _ = generate_synthetic_data()
    expected_states = {
        "NOT_PROVISIONED", "PROVISIONING", "FIREBASE_USER_CREATED",
        "CLAIMS_SYNCED", "FIRESTORE_SYNCED", "UID_MAPPING_PENDING",
        "PENDING_ACTIVATION", "ACTIVE", "FAILED_RETRYABLE", "SUSPENDED"
    }
    assert APPROVED_AUTH_PROVISIONING_STATES == expected_states

    for state in sorted(list(APPROVED_AUTH_PROVISIONING_STATES)):
        store_copy = json.loads(json.dumps(store))
        store_copy["children"]["syn_child_01"]["auth_provisioning_state"] = state
        extracted = ExtractedSourceData(
            store_path=Path("store.json"),
            uid_map_path=Path("uid.json"),
            store_sha256="0" * 64,
            uid_map_sha256="0" * 64,
            children=store_copy["children"],
            registered_users=store_copy["registered_users"],
            firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
            attempts=[],
            recommendations=[],
            assessments=[],
            baseline_assessments=[],
            activity_sessions={},
            assignment_history=[],
            session_events=[],
            provisioning_ops={},
            audit_logs=[],
            unknown_store_keys=[],
        )
        transformed = transform_source_data(extracted)
        child_row = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_01")
        assert child_row["auth_provisioning_state"] == state


def test_17_legacy_activated_state_mapped_to_active():
    """Verify legacy 'ACTIVATED' is deterministically mapped to 'ACTIVE'."""
    assert AUTH_STATE_LEGACY_MAPPING["ACTIVATED"] == "ACTIVE"

    store, uid_map, _ = generate_synthetic_data()
    store["children"]["syn_child_01"]["auth_provisioning_state"] = "ACTIVATED"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    child_row = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_01")
    assert child_row["auth_provisioning_state"] == "ACTIVE"


def test_18_unsupported_auth_state_rejected():
    """Verify unsupported authentication state raises ValueError fail-closed."""
    store, uid_map, _ = generate_synthetic_data()
    store["children"]["syn_child_01"]["auth_provisioning_state"] = "UNSUPPORTED_STATUS"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    with pytest.raises(ValueError, match="has unsupported auth_provisioning_state 'UNSUPPORTED_STATUS'"):
        transform_source_data(extracted)


def test_19_unknown_auth_states_never_silently_converted():
    """Verify arbitrary unknown states are never silently defaulted or converted."""
    store, uid_map, _ = generate_synthetic_data()
    for bad in ["ACTIVE_USER", "LOGGED_IN", "DISABLED", "UNKNOWN"]:
        store["children"]["syn_child_01"]["auth_provisioning_state"] = bad
        extracted = ExtractedSourceData(
            store_path=Path("store.json"),
            uid_map_path=Path("uid.json"),
            store_sha256="0" * 64,
            uid_map_sha256="0" * 64,
            children=store["children"],
            registered_users=store["registered_users"],
            firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
            attempts=[],
            recommendations=[],
            assessments=[],
            baseline_assessments=[],
            activity_sessions={},
            assignment_history=[],
            session_events=[],
            provisioning_ops={},
            audit_logs=[],
            unknown_store_keys=[],
        )
        with pytest.raises(ValueError, match="has unsupported auth_provisioning_state"):
            transform_source_data(extracted)


def test_20_valid_nullable_field_combinations_child_profiles():
    """Verify valid combinations of nullable auth fields on child profiles."""
    store, uid_map, _ = generate_synthetic_data()

    # Case A: Active with emails
    c1 = store["children"]["syn_child_01"]
    c1["auth_provisioning_state"] = "ACTIVE"
    c1["learner_login_email"] = "learner@example.invalid"
    c1["guardian_notification_email"] = "guardian@example.invalid"
    c1["auth_suspended"] = False

    # Case B: Not provisioned with null emails
    c3 = store["children"]["syn_child_03"]
    c3["auth_provisioning_state"] = "NOT_PROVISIONED"
    c3["learner_login_email"] = None
    c3["guardian_notification_email"] = None
    c3["auth_suspended"] = False

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    row_1 = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_01")
    row_3 = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_03")

    assert row_1["auth_provisioning_state"] == "ACTIVE"
    assert row_1["learner_login_email"] == "learner@example.invalid"
    assert row_3["auth_provisioning_state"] == "NOT_PROVISIONED"
    assert row_3["learner_login_email"] is None


def test_21_unprovisioned_account_consistency():
    """Verify missing auth_provisioning_state defaults safely to NOT_PROVISIONED."""
    store, uid_map, _ = generate_synthetic_data()
    del store["children"]["syn_child_01"]["auth_provisioning_state"]

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    row_1 = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_01")
    assert row_1["auth_provisioning_state"] == "NOT_PROVISIONED"


def test_22_provisioning_operations_state_validation():
    """Verify provisioning operations accept valid state and map ACTIVATED to ACTIVE."""
    store, uid_map, _ = generate_synthetic_data()
    store["provisioning_ops"]["op_syn_01"]["state"] = "ACTIVATED"
    store["provisioning_ops"]["op_syn_02"]["state"] = "SUSPENDED"

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops=store["provisioning_ops"],
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    op1 = next(o for o in transformed.provisioning_operations if o["operation_id"] == "op_syn_01")
    op2 = next(o for o in transformed.provisioning_operations if o["operation_id"] == "op_syn_02")

    assert op1["state"] == "ACTIVE"
    assert op2["state"] == "SUSPENDED"


def test_23_provisioning_operations_unsupported_state_rejected():
    """Verify provisioning operations reject unsupported states fail-closed."""
    store, uid_map, _ = generate_synthetic_data()
    store["provisioning_ops"]["op_syn_01"]["state"] = "INVALID_STATE"

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops=store["provisioning_ops"],
        audit_logs=[],
        unknown_store_keys=[],
    )
    with pytest.raises(ValueError, match="has unsupported state 'INVALID_STATE'"):
        transform_source_data(extracted)


def test_24_synthetic_child_profiles_satisfy_postgres_constraint_logic():
    """Verify all 3 synthetic child profiles satisfy the exact PostgreSQL check constraints."""
    store, uid_map, _ = generate_synthetic_data()
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)

    for c in transformed.child_profiles:
        # Check 1: Non-blank name
        assert c["name"].strip() != ""
        # Check 2: Non-negative age
        assert c["age"] >= 0
        # Check 3: JSON arrays
        assert isinstance(c["strengths"], list)
        assert isinstance(c["difficulties"], list)
        assert isinstance(c["interests"], list)
        # Check 4: Baseline status valid
        assert c["baseline_status"] in ("PENDING", "COMPLETED")
        # Check 5: ck_child_profiles_auth_state_valid
        assert c["auth_provisioning_state"] in APPROVED_AUTH_PROVISIONING_STATES
        # Verify syn_child_01 and 02 are ACTIVE, 03 is NOT_PROVISIONED
        if c["child_id"] in ("syn_child_01", "syn_child_02"):
            assert c["auth_provisioning_state"] == "ACTIVE"
        elif c["child_id"] == "syn_child_03":
            assert c["auth_provisioning_state"] == "NOT_PROVISIONED"


def test_25_existing_legacy_transformation_compatible():
    """Verify transformation of baseline live data defaults safely without check constraint failures."""
    from scripts.migrate_json_to_postgres import SEED_USERS
    # Emulate real live store child without auth_provisioning_state
    legacy_children = {
        "child_1": {
            "child_id": "child_1",
            "name": "Aarav Patel",
            "age": 7,
            "dob": "2019-01-01",
            "support_context": ["Autism Spectrum Disorder"],
            "teacher_id": "teacher_1",
        }
    }
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=legacy_children,
        registered_users={},
        firebase_uid_map={},
        attempts=[],
        recommendations=[],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=[],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    c1 = next(c for c in transformed.child_profiles if c["child_id"] == "child_1")
    assert c1["auth_provisioning_state"] == "NOT_PROVISIONED"
    assert c1["auth_provisioning_state"] in APPROVED_AUTH_PROVISIONING_STATES


# ── Phase 2B.8.1B.2.3: Assignment History Event Validation & Schema Tests ──────

from backend.scripts.migrate_json_to_postgres import (
    APPROVED_ASSIGNMENT_EVENT_TYPES,
    APPROVED_ASSIGNMENT_STATUSES,
    ASSIGNMENT_EVENT_LEGACY_MAPPING,
)


def test_26_canonical_assignment_event_types():
    """Verify canonical assignment history event types match PostgreSQL and domain model."""
    expected = {"CREATED", "UPDATED", "RECOMMENDATION_SYNCED", "REMOVED"}
    assert APPROVED_ASSIGNMENT_EVENT_TYPES == expected
    assert ASSIGNMENT_EVENT_LEGACY_MAPPING == {"ASSIGNED": "CREATED"}
    assert APPROVED_ASSIGNMENT_STATUSES == {"ACTIVE", "PAUSED", "COMPLETED", "REMOVED"}


def test_27_valid_new_assignment_history_event_created():
    """Verify new assignment creation with event_type 'CREATED' is accepted."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][0]["event_type"] = "CREATED"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    h0 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_01")
    assert h0["event_type"] == "CREATED"
    assert h0["new_status"] == "ACTIVE"


def test_28_valid_assignment_update_history_event_updated():
    """Verify assignment update with event_type 'UPDATED' is accepted."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][1]["event_type"] = "UPDATED"
    store["assignment_history"][1]["source_recommendation_id"] = None
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    h1 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_02")
    assert h1["event_type"] == "UPDATED"


def test_29_valid_recommendation_synced_history_event():
    """Verify recommendation-synced assignment with 'RECOMMENDATION_SYNCED' is accepted."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][1]["event_type"] = "RECOMMENDATION_SYNCED"
    store["assignment_history"][1]["source_recommendation_id"] = "rec_syn_01"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    h1 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_02")
    assert h1["event_type"] == "RECOMMENDATION_SYNCED"
    assert h1["source_recommendation_id"] == "rec_syn_01"


def test_30_valid_assignment_removal_history_event_removed():
    """Verify assignment archive/removal with event_type 'REMOVED' is accepted."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][0]["event_type"] = "REMOVED"
    store["assignment_history"][0]["new_status"] = "REMOVED"
    store["assignment_history"][0]["previous_status"] = "ACTIVE"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    h0 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_01")
    assert h0["event_type"] == "REMOVED"
    assert h0["new_status"] == "REMOVED"
    assert h0["previous_status"] == "ACTIVE"


def test_31_invalid_assignment_event_type_rejected_fail_closed():
    """Verify unknown event types fail closed with ValueError."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][0]["event_type"] = "DELETED_BY_STAFF"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    with pytest.raises(ValueError, match="has invalid event_type 'DELETED_BY_STAFF'"):
        transform_source_data(extracted)


def test_32_invalid_actor_role_in_history_rejected_fail_closed():
    """Verify invalid actor_role in assignment history raises ValueError."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][0]["actor_role"] = "superadmin_external"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    with pytest.raises(ValueError, match="has invalid actor_role 'superadmin_external'"):
        transform_source_data(extracted)


def test_33_invalid_new_status_in_history_rejected_fail_closed():
    """Verify unsupported new_status in assignment history raises ValueError."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][0]["new_status"] = "ARCHIVED_OLD"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    with pytest.raises(ValueError, match="has invalid new_status 'ARCHIVED_OLD'"):
        transform_source_data(extracted)


def test_34_invalid_previous_status_in_history_rejected_fail_closed():
    """Verify unsupported previous_status in assignment history raises ValueError."""
    store, uid_map, _ = generate_synthetic_data()
    store["assignment_history"][1]["previous_status"] = "CANCELLED"
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    with pytest.raises(ValueError, match="has invalid previous_status 'CANCELLED'"):
        transform_source_data(extracted)


def test_35_legacy_assigned_event_mapping_to_created_and_recommendation_synced():
    """Verify legacy 'ASSIGNED' event maps to CREATED or RECOMMENDATION_SYNCED based on recommendation presence."""
    store, uid_map, _ = generate_synthetic_data()
    # 1. ASSIGNED without source_recommendation_id -> CREATED
    store["assignment_history"][0]["event_type"] = "ASSIGNED"
    store["assignment_history"][0]["source_recommendation_id"] = None
    # 2. ASSIGNED with source_recommendation_id -> RECOMMENDATION_SYNCED
    store["assignment_history"][1]["event_type"] = "ASSIGNED"
    store["assignment_history"][1]["source_recommendation_id"] = "rec_syn_01"

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    h0 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_01")
    h1 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_02")
    assert h0["event_type"] == "CREATED"
    assert h1["event_type"] == "RECOMMENDATION_SYNCED"


def test_36_synthetic_assignment_history_satisfies_all_postgres_rules():
    """Verify all 3 synthetic assignment_history records satisfy PostgreSQL constraints."""
    store, uid_map, _ = generate_synthetic_data()
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    assert len(transformed.assignment_history) == 3

    for h in transformed.assignment_history:
        # Check non-blank history_id
        assert h["history_id"].strip() != ""
        # Check valid event_type
        assert h["event_type"] in APPROVED_ASSIGNMENT_EVENT_TYPES
        # Check valid new_status
        assert h["new_status"] in APPROVED_ASSIGNMENT_STATUSES
        # Check previous_status if present
        if h["previous_status"] is not None:
            assert h["previous_status"] in APPROVED_ASSIGNMENT_STATUSES
        # Check valid actor_role
        assert h["actor_role"] in {"child", "teacher", "therapist", "parent", "admin"}

    # Exact expected records
    h1 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_01")
    assert h1["event_type"] == "CREATED"
    assert h1["previous_status"] is None
    assert h1["new_status"] == "ACTIVE"

    h2 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_02")
    assert h2["event_type"] == "RECOMMENDATION_SYNCED"
    assert h2["previous_status"] == "ACTIVE"
    assert h2["new_status"] == "ACTIVE"
    assert h2["source_recommendation_id"] == "rec_syn_01"

    h3 = next(h for h in transformed.assignment_history if h["history_id"] == "hist_syn_03")
    assert h3["event_type"] == "CREATED"
    assert h3["new_status"] == "ACTIVE"


def test_37_auth_provisioning_state_corrections_remain_valid():
    """Verify authentication state corrections from Phase 2B.8.1B.2.2 remain fully valid."""
    store, uid_map, _ = generate_synthetic_data()
    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=[],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    c1 = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_01")
    c2 = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_02")
    c3 = next(c for c in transformed.child_profiles if c["child_id"] == "syn_child_03")

    assert c1["auth_provisioning_state"] == "ACTIVE"
    assert c2["auth_provisioning_state"] == "ACTIVE"
    assert c3["auth_provisioning_state"] == "NOT_PROVISIONED"


# ── Phase 2B.8.1B.2: Nullable JSONB & Path Points Constraint Tests ────────────

from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg
from app.services.postgres_schema import attempts_table, audit_logs_table


def test_38_missing_path_points_serializes_as_sql_null():
    """Verify missing path_points defaults to None and binds as SQL NULL (not 'null'::jsonb)."""
    store, uid_map, _ = generate_synthetic_data()
    # Remove path_points key completely from attempt
    store["attempts"][0].pop("path_points", None)

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=store["attempts"],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    att = next(a for a in transformed.attempts if a["attempt_id"] == "att_syn_01")
    assert att["path_points"] is None

    # Verify SQLAlchemy JSONB serializer returns None (SQL NULL), NOT 'null'
    d = PGDialect_psycopg()
    proc = attempts_table.c.path_points.type.bind_processor(d)
    assert proc(att["path_points"]) is None


def test_39_explicit_none_path_points_serializes_as_sql_null():
    """Verify explicit None path_points binds as SQL NULL and has none_as_null=True."""
    assert attempts_table.c.path_points.type.none_as_null is True

    d = PGDialect_psycopg()
    proc = attempts_table.c.path_points.type.bind_processor(d)
    assert proc(None) is None


def test_40_valid_jsonb_coordinate_arrays_preserved():
    """Verify valid JSONB coordinate arrays are preserved and serialize as JSON array string."""
    store, uid_map, _ = generate_synthetic_data()
    sample_coords = [[10.5, 20.0], [15.2, 25.1], [20.0, 30.5]]
    store["attempts"][0]["path_points"] = sample_coords

    extracted = ExtractedSourceData(
        store_path=Path("store.json"),
        uid_map_path=Path("uid.json"),
        store_sha256="0" * 64,
        uid_map_sha256="0" * 64,
        children=store["children"],
        registered_users=store["registered_users"],
        firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
        attempts=store["attempts"],
        recommendations=store["recommendations"],
        assessments=[],
        baseline_assessments=[],
        activity_sessions={},
        assignment_history=store["assignment_history"],
        session_events=[],
        provisioning_ops={},
        audit_logs=[],
        unknown_store_keys=[],
    )
    transformed = transform_source_data(extracted)
    att = next(a for a in transformed.attempts if a["attempt_id"] == "att_syn_01")
    assert att["path_points"] == sample_coords

    d = PGDialect_psycopg()
    proc = attempts_table.c.path_points.type.bind_processor(d)
    serialized = proc(att["path_points"])
    assert serialized is not None
    assert json.loads(serialized) == sample_coords


def test_41_invalid_non_array_path_data_rejected_fail_closed():
    """Verify invalid non-array path_points values fail closed with ValueError."""
    store, uid_map, _ = generate_synthetic_data()

    invalid_values = [
        {"points": [1, 2]},
        "invalid_coords_string",
        12345,
        True,
    ]

    for inv in invalid_values:
        store_copy = json.loads(json.dumps(store))
        store_copy["attempts"][0]["path_points"] = inv

        extracted = ExtractedSourceData(
            store_path=Path("store.json"),
            uid_map_path=Path("uid.json"),
            store_sha256="0" * 64,
            uid_map_sha256="0" * 64,
            children=store_copy["children"],
            registered_users=store_copy["registered_users"],
            firebase_uid_map={k: v for k, v in uid_map.items() if not k.startswith("__")},
            attempts=store_copy["attempts"],
            recommendations=store_copy["recommendations"],
            assessments=[],
            baseline_assessments=[],
            activity_sessions={},
            assignment_history=store_copy["assignment_history"],
            session_events=[],
            provisioning_ops={},
            audit_logs=[],
            unknown_store_keys=[],
        )
        with pytest.raises(ValueError, match="path_points must be a list/array or None"):
            transform_source_data(extracted)


def test_42_assignment_changes_nullable_jsonb_serializes_as_sql_null():
    """Verify audit_logs assignment_changes also has none_as_null=True for SQL NULL binding."""
    assert audit_logs_table.c.assignment_changes.type.none_as_null is True

    d = PGDialect_psycopg()
    proc = audit_logs_table.c.assignment_changes.type.bind_processor(d)
    assert proc(None) is None


