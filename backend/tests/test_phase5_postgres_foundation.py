"""
Phase 5, Step 2B-2 Verification Suite: PostgreSQL Config, SQLAlchemy 2.0 Core Schema,
Alembic Migration Static Parity, Role Templates, and Disposable PostgreSQL Integration
(Skipped cleanly as BLOCKED when no local PostgreSQL server is available).
"""

from __future__ import annotations

from io import StringIO
import logging
import os
from pathlib import Path
import re
import sys

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, InternalError, DBAPIError, ProgrammingError
from sqlalchemy.schema import CreateIndex, CreateTable

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.db_factory import get_active_backend_name, get_repository  # noqa: E402
from app.services.json_repository import JsonDatabaseRepository  # noqa: E402
from app.services.postgres_config import (  # noqa: E402
    PostgresConfigurationError,
    create_postgres_engine,
    dispose_postgres_engine,
    is_postgres_configured,
    resolve_postgres_config,
    sanitize_postgres_url,
    verify_postgres_connectivity,
)
from app.services.postgres_schema import APPROVED_TABLE_NAMES, metadata  # noqa: E402

ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
ROLE_TEMPLATE_DIR = BACKEND_DIR / "db" / "roles"


def _get_live_test_postgres_url() -> str | None:
    raw = (os.environ.get("NIRMAAN_TEST_POSTGRES_URL") or "").strip()
    return raw or None


def _get_optional_role_test_urls() -> tuple[str | None, str | None, str | None]:
    migrator = (os.environ.get("NIRMAAN_TEST_MIGRATOR_URL") or "").strip() or None
    app_url = (os.environ.get("NIRMAAN_TEST_APP_URL") or "").strip() or None
    readonly_url = (os.environ.get("NIRMAAN_TEST_READONLY_URL") or "").strip() or None
    return migrator, app_url, readonly_url


class TestPostgresConfigSecurity:
    """Verify environment-based PostgreSQL config, TLS enforcement, pool bounds, and redaction."""

    def test_json_startup_remains_independent_of_database_url(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("POSTGRES_DSN", raising=False)
        monkeypatch.delenv("NIRMAAN_DB_BACKEND", raising=False)

        assert is_postgres_configured() is False
        assert get_active_backend_name() == "json"
        repo = get_repository()
        assert isinstance(repo, JsonDatabaseRepository)

    def test_postgresql_backend_remains_fail_closed(self, monkeypatch):
        monkeypatch.setenv("NIRMAAN_DB_BACKEND", "postgresql")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("POSTGRES_DSN", raising=False)
        with pytest.raises(PostgresConfigurationError, match="not configured"):
            get_repository()

    def test_missing_database_credentials_fail_closed(self, monkeypatch):
        monkeypatch.setenv("NIRMAAN_ENV", "development")
        with pytest.raises(PostgresConfigurationError, match="not configured"):
            resolve_postgres_config(database_url="")

        with pytest.raises(PostgresConfigurationError, match="missing required username"):
            resolve_postgres_config(database_url="postgresql://localhost:5432/nirmaan")

        with pytest.raises(PostgresConfigurationError, match="missing required password"):
            resolve_postgres_config(database_url="postgresql://nirmaan_app@localhost:5432/nirmaan")

        with pytest.raises(PostgresConfigurationError, match="missing required password"):
            resolve_postgres_config(database_url="postgresql://nirmaan_app:@localhost:5432/nirmaan")

    @pytest.mark.parametrize(
        "bad_url",
        [
            "sqlite:///tmp/test.db",
            "mysql://user:StrongP4ss!@db.example.org:3306/nirmaan",
            "postgresql://user:StrongP4ss!@:5432/nirmaan",
            "postgresql://user:StrongP4ss!@localhost:99999/nirmaan",
            "postgresql://user:StrongP4ss!@localhost:5432/",
            "postgresql://user:StrongP4ss!@localhost:5432/a/b",
        ],
    )
    def test_invalid_database_urls_rejected(self, bad_url: str):
        with pytest.raises(PostgresConfigurationError):
            resolve_postgres_config(database_url=bad_url, app_env="development")

    def test_invalid_pool_parameters_rejected(self, monkeypatch):
        valid_url = "postgresql://nirmaan_app:StrongP4ss99!@localhost:5432/nirmaan"
        bad_env_cases = [
            ("NIRMAAN_PG_POOL_SIZE", "0"),
            ("NIRMAAN_PG_POOL_SIZE", "101"),
            ("NIRMAAN_PG_POOL_SIZE", "abc"),
            ("NIRMAAN_PG_MAX_OVERFLOW", "-1"),
            ("NIRMAAN_PG_POOL_TIMEOUT", "0"),
            ("NIRMAAN_PG_POOL_RECYCLE", "15"),
            ("NIRMAAN_PG_POOL_PRE_PING", "maybe"),
            ("NIRMAAN_PG_CONNECT_TIMEOUT", "120"),
            ("NIRMAAN_PG_STATEMENT_TIMEOUT_MS", "50"),
        ]
        for key, value in bad_env_cases:
            monkeypatch.setenv(key, value)
            with pytest.raises(PostgresConfigurationError):
                resolve_postgres_config(database_url=valid_url, app_env="development")
            monkeypatch.delenv(key, raising=False)

    def test_staging_and_production_enforce_tls_and_strong_credentials(self):
        # Production rejects missing sslmode, insecure sslmode, and weak passwords
        with pytest.raises(PostgresConfigurationError, match="encrypted TLS"):
            resolve_postgres_config(
                database_url="postgresql://nirmaan_app:RealStrongSecret_2026!@pg.centre.org:5432/nirmaan",
                app_env="production",
            )
        with pytest.raises(PostgresConfigurationError, match="encrypted TLS"):
            resolve_postgres_config(
                database_url="postgresql://nirmaan_app:RealStrongSecret_2026!@pg.centre.org:5432/nirmaan?sslmode=prefer",
                app_env="production",
            )
        with pytest.raises(PostgresConfigurationError, match="placeholder"):
            resolve_postgres_config(
                database_url="postgresql://nirmaan_app:postgres@pg.centre.org:5432/nirmaan?sslmode=verify-full",
                app_env="production",
            )

        # Remote staging requires TLS and forbids sslmode=disable even locally
        with pytest.raises(PostgresConfigurationError, match="encrypted TLS"):
            resolve_postgres_config(
                database_url="postgresql://nirmaan_app:StagingSecret_2026!@staging-pg.centre.org:5432/nirmaan_stg",
                app_env="staging",
            )
        with pytest.raises(PostgresConfigurationError, match="sslmode=disable"):
            resolve_postgres_config(
                database_url="postgresql://nirmaan_app:StagingSecret_2026!@localhost:5432/nirmaan_stg?sslmode=disable",
                app_env="staging",
            )

        # Valid TLS production config succeeds (including percent-encoded special chars) and uses postgresql+psycopg
        prod_cfg = resolve_postgres_config(
            database_url="postgres://nirmaan_app:RealStrongSecret%232026@pg.centre.org:5432/nirmaan?sslmode=verify-full",
            app_env="production",
        )
        assert prod_cfg.sqlalchemy_url.startswith("postgresql+psycopg://")
        assert prod_cfg.sslmode == "verify-full"
        assert prod_cfg.is_remote_host is True

    def test_credentials_are_never_logged_or_exposed_in_repr(self, caplog):
        secret_pw = "UltraSecretPass!8842"
        raw_url = f"postgresql://nirmaan_app:{secret_pw}@db.example.org:5432/nirmaan?sslmode=require&sslpassword=hidden"

        redacted = sanitize_postgres_url(raw_url)
        assert secret_pw not in redacted
        assert "hidden" not in redacted
        assert "db.example.org" in redacted

        cfg = resolve_postgres_config(database_url=raw_url, app_env="production")
        assert secret_pw not in repr(cfg)
        assert secret_pw not in str(cfg)
        assert secret_pw not in str(cfg.safe_summary)

        with caplog.at_level(logging.INFO, logger="nirmaan.postgres"):
            engine = create_postgres_engine(cfg)
            try:
                assert str(engine.url.drivername) == "postgresql+psycopg"
                assert engine.hide_parameters is True
            finally:
                dispose_postgres_engine(engine)

        combined_logs = "\n".join(f"{rec.getMessage()} {rec.__dict__}" for rec in caplog.records)
        assert secret_pw not in combined_logs

    def test_failed_connectivity_probe_sanitizes_credentials(self, monkeypatch):
        secret_pw = "SanitizeMeProbe_2026!"
        monkeypatch.setenv("NIRMAAN_PG_CONNECT_TIMEOUT", "1")
        cfg = resolve_postgres_config(
            database_url=f"postgresql://nirmaan_app:{secret_pw}@127.0.0.1:59999/nirmaan",
            app_env="development",
        )
        engine = create_postgres_engine(cfg)
        try:
            with pytest.raises(RuntimeError, match="PostgreSQL connectivity check failed") as exc_info:
                verify_postgres_connectivity(engine)
            assert secret_pw not in str(exc_info.value)
        finally:
            dispose_postgres_engine(engine)


class TestStaticSchemaAndAlembicMigration:
    """Validate SQLAlchemy 2.0 Core metadata, Alembic DDL rendering, and Step 2A.2 rules."""

    def test_exact_16_tables_and_step_2a2_invariants(self):
        assert tuple(metadata.tables.keys()) == APPROVED_TABLE_NAMES
        assert len(metadata.tables) == 16
        assert "content_banks" not in metadata.tables

        # No circular attempt_id FK on activity_sessions; canonical attempts.session_id FK instead
        assert "attempt_id" not in metadata.tables["activity_sessions"].c
        assert "processed_event_ids" not in metadata.tables["activity_sessions"].c
        assert "score" not in metadata.tables["attempts"].c
        assert "session_id" in metadata.tables["attempts"].c

        # Preserve exact field names from existing JSON/Pydantic models
        assert "assessment_id" in metadata.tables["baseline_assessments"].primary_key.columns
        assert "recommendation_ids" in metadata.tables["baseline_assessments"].c
        assert "recommended_action" in metadata.tables["adaptive_recommendations"].c
        assert "session_id" not in metadata.tables["adaptive_recommendations"].c
        assert "baseline_id" not in metadata.tables["adaptive_recommendations"].c

        # Duplicate learner preservation: idx_child_profiles_norm_name_dob must NOT be unique
        child_indexes = {idx.name: idx for idx in metadata.tables["child_profiles"].indexes}
        assert child_indexes["idx_child_profiles_norm_name_dob"].unique is False

        # Every FK targeting child_profiles or historical tables uses RESTRICT (never CASCADE on learners)
        for tbl in metadata.tables.values():
            for fk in tbl.foreign_keys:
                assert (fk.ondelete or "").upper() != "CASCADE", f"Unexpected ON DELETE CASCADE on {tbl.name}.{fk.parent.name}"

        # Verify SQLAlchemy Core compiles all 16 CREATE TABLE statements for PostgreSQL dialect
        dialect = postgresql.dialect()
        for tbl in metadata.sorted_tables:
            ddl = str(CreateTable(tbl).compile(dialect=dialect))
            assert f"CREATE TABLE {tbl.name}" in ddl
            for idx in tbl.indexes:
                idx_sql = str(CreateIndex(idx).compile(dialect=dialect))
                assert idx.name in idx_sql

    def test_alembic_offline_upgrade_and_downgrade_sql(self, monkeypatch):
        monkeypatch.delenv("NIRMAAN_PG_MIGRATION_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("POSTGRES_DSN", raising=False)

        assert ALEMBIC_INI_PATH.exists()

        up_buf = StringIO()
        up_cfg = AlembicConfig(str(ALEMBIC_INI_PATH), stdout=up_buf)
        up_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_command.upgrade(up_cfg, "head", sql=True)
        upgrade_sql = up_buf.getvalue()

        for table_name in APPROVED_TABLE_NAMES:
            assert re.search(rf"CREATE TABLE\s+{re.escape(table_name)}\b", upgrade_sql), (
                f"Missing CREATE TABLE {table_name} in Alembic upgrade SQL"
            )
            for col in metadata.tables[table_name].columns:
                assert re.search(rf"\b{re.escape(col.name)}\b", upgrade_sql), (
                    f"Missing column {table_name}.{col.name} in Alembic upgrade SQL"
                )
            for idx in metadata.tables[table_name].indexes:
                assert idx.name in upgrade_sql, f"Missing index {idx.name} on {table_name}"
        assert "CREATE TABLE content_banks" not in upgrade_sql
        assert "CREATE OR REPLACE FUNCTION nirmaan_prevent_row_mutation()" in upgrade_sql
        assert "trg_assignment_history_append_only" in upgrade_sql
        assert "trg_audit_logs_append_only" in upgrade_sql

        for idx_name in (
            "uq_users_email_lower",
            "idx_child_profiles_norm_name_dob",
            "uq_child_profiles_login_email",
            "uq_child_assignments_active_per_activity",
            "uq_activity_sessions_idempotency",
            "uq_attempts_session_id",
        ):
            assert idx_name in upgrade_sql

        down_buf = StringIO()
        down_cfg = AlembicConfig(str(ALEMBIC_INI_PATH), stdout=down_buf)
        down_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_command.downgrade(down_cfg, "0001_initial_nirmaan_schema:base", sql=True)
        downgrade_sql = down_buf.getvalue()

        for table_name in APPROVED_TABLE_NAMES:
            assert re.search(rf"DROP TABLE\s+{re.escape(table_name)}\b", downgrade_sql), (
                f"Missing DROP TABLE {table_name} in Alembic downgrade SQL"
            )
        assert "DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs" in downgrade_sql
        assert "DROP TRIGGER IF EXISTS trg_assignment_history_append_only ON assignment_history" in downgrade_sql
        assert "DROP FUNCTION IF EXISTS nirmaan_prevent_row_mutation()" in downgrade_sql

    def test_role_provisioning_templates_enforce_least_privilege_without_secrets(self):
        prov_sql = (ROLE_TEMPLATE_DIR / "01_provision_roles.sql").read_text(encoding="utf-8")
        grants_sql = (ROLE_TEMPLATE_DIR / "02_grant_privileges.sql").read_text(encoding="utf-8")

        for role in ("nirmaan_migrator", "nirmaan_app", "nirmaan_readonly"):
            assert role in prov_sql
            assert role in grants_sql

        assert "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT" in prov_sql
        assert ":'migrator_password'" in prov_sql
        assert ":'app_password'" in prov_sql
        assert ":'readonly_password'" in prov_sql
        assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC, nirmaan_app, nirmaan_readonly;" in grants_sql
        assert "REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs, assignment_history FROM PUBLIC, nirmaan_app, nirmaan_readonly;" in grants_sql


@pytest.mark.skipif(
    _get_live_test_postgres_url() is None,
    reason="BLOCKED: NIRMAAN_TEST_POSTGRES_URL not set; no live PostgreSQL server available (SQLite never substituted).",
)
class TestDisposablePostgresMigrationIntegration:
    """Live PostgreSQL execution tests covering Step 2B-2 / 2B-2.2 catalog, relational, trigger & role checks."""

    def test_database_roles_least_privilege_and_non_superuser_triggers(self, monkeypatch):
        migrator_url, app_url, readonly_url = _get_optional_role_test_urls()
        if not (migrator_url and app_url and readonly_url):
            pytest.skip("Role test URLs (NIRMAAN_TEST_MIGRATOR_URL / _APP_URL / _READONLY_URL) not provided.")

        mig_cfg = resolve_postgres_config(database_url=migrator_url, app_env="development")
        app_cfg = resolve_postgres_config(database_url=app_url, app_env="development")
        ro_cfg = resolve_postgres_config(database_url=readonly_url, app_env="development")

        mig_engine = create_postgres_engine(mig_cfg)
        app_engine = create_postgres_engine(app_cfg)
        ro_engine = create_postgres_engine(ro_cfg)

        try:
            # Verify all three roles are non-superuser
            with mig_engine.connect() as conn:
                roles = {
                    r[0]: r[1]
                    for r in conn.execute(
                        text(
                            "SELECT rolname, rolsuper FROM pg_roles "
                            "WHERE rolname IN ('nirmaan_migrator', 'nirmaan_app', 'nirmaan_readonly')"
                        )
                    )
                }
                assert roles == {"nirmaan_migrator": False, "nirmaan_app": False, "nirmaan_readonly": False}

            # 1. Application role: authorized inserts/updates work
            with app_engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO users (user_id, full_name, email, role) VALUES "
                    "('app_t1', 'App Teacher', 'appteacher@nirmaan.example', 'teacher'),"
                    "('app_c1', 'App Child', NULL, 'child')"
                ))
                conn.execute(text(
                    "INSERT INTO activities (activity_id, title, category, is_assignable) VALUES "
                    "('app_act', 'Count', 'mathematics', true)"
                ))
                conn.execute(text(
                    "INSERT INTO child_profiles (child_id, name, age) VALUES ('app_c1', 'App Child', 7)"
                ))
                conn.execute(text(
                    "INSERT INTO child_assignments (assignment_id, child_id, activity_id, status) "
                    "VALUES ('app_asgn', 'app_c1', 'app_act', 'ACTIVE')"
                ))
                conn.execute(text(
                    "INSERT INTO assignment_history "
                    "(history_id, assignment_id, child_id, activity_id, event_type, new_status, actor_user_id, actor_role) "
                    "VALUES ('app_ah', 'app_asgn', 'app_c1', 'app_act', 'CREATED', 'ACTIVE', 'app_t1', 'teacher')"
                ))
                conn.execute(text(
                    "INSERT INTO attempts (attempt_id, child_id, activity_id, skill, level, accuracy, time_spent_seconds) "
                    "VALUES ('app_att', 'app_c1', 'app_act', 'Counting', 'Level 1', 0.8, 12.0)"
                ))
                conn.execute(text(
                    "INSERT INTO audit_logs (audit_id, actor_user_id, actor_role, action, target_type, target_id) "
                    "VALUES ('app_aud', 'app_t1', 'teacher', 'ASSIGNMENT_CREATED', 'ChildProfile', 'app_c1')"
                ))

            # 2. Application role: forbidden DDL, TRUNCATE, history DELETE, audit/assignment_history mutation
            for forbidden_sql in (
                "CREATE TABLE unauthorized_table (id INT)",
                "ALTER TABLE users ADD COLUMN bad_col TEXT",
                "TRUNCATE attempts",
                "TRUNCATE audit_logs",
                "DELETE FROM child_profiles WHERE child_id = 'app_c1'",
                "DELETE FROM attempts WHERE attempt_id = 'app_att'",
                "UPDATE audit_logs SET reason = 'CORRECTION' WHERE audit_id = 'app_aud'",
                "DELETE FROM audit_logs WHERE audit_id = 'app_aud'",
                "UPDATE assignment_history SET actor_role = 'admin' WHERE history_id = 'app_ah'",
                "DELETE FROM assignment_history WHERE history_id = 'app_ah'",
            ):
                with pytest.raises((ProgrammingError, InternalError, DBAPIError)):
                    with app_engine.begin() as conn:
                        conn.execute(text(forbidden_sql))

            # 3. Non-superuser table owner (`nirmaan_migrator`) also blocked directly by append-only PL/pgSQL triggers
            for trigger_stmt in (
                "UPDATE audit_logs SET reason = 'CORRECTION' WHERE audit_id = 'app_aud'",
                "DELETE FROM audit_logs WHERE audit_id = 'app_aud'",
                "UPDATE assignment_history SET actor_role = 'admin' WHERE history_id = 'app_ah'",
                "DELETE FROM assignment_history WHERE history_id = 'app_ah'",
            ):
                with pytest.raises((InternalError, DBAPIError)) as exc_info:
                    with mig_engine.begin() as conn:
                        conn.execute(text(trigger_stmt))
                assert "append-only" in str(exc_info.value).lower()

            # 4. Read-only role: SELECT works; every write / DDL rejected
            with ro_engine.connect() as conn:
                cnt = conn.execute(text("SELECT COUNT(*) FROM child_profiles WHERE child_id = 'app_c1'")).scalar_one()
                assert cnt == 1

            for ro_forbidden in (
                "INSERT INTO users (user_id, full_name, email, role) VALUES ('ro_u', 'Bad', 'bad@nirmaan.example', 'teacher')",
                "UPDATE child_profiles SET name = 'Tampered' WHERE child_id = 'app_c1'",
                "DELETE FROM child_profiles WHERE child_id = 'app_c1'",
                "CREATE TABLE ro_bad (id INT)",
            ):
                with pytest.raises((ProgrammingError, DBAPIError)):
                    with ro_engine.begin() as conn:
                        conn.execute(text(ro_forbidden))
        finally:
            dispose_postgres_engine(ro_engine)
            dispose_postgres_engine(app_engine)
            dispose_postgres_engine(mig_engine)

    def test_alembic_catalog_structure_constraints_indexes_triggers_and_roundtrip(self, monkeypatch):
        dsn = _get_live_test_postgres_url()
        assert dsn is not None
        monkeypatch.setenv("NIRMAAN_PG_MIGRATION_URL", dsn)
        cfg = resolve_postgres_config(database_url=dsn, app_env="development")

        alembic_cfg = AlembicConfig(str(ALEMBIC_INI_PATH))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))

        # Clean baseline -> current empty -> upgrade head -> idempotent upgrade head
        alembic_command.downgrade(alembic_cfg, "base")

        curr_buf_before = StringIO()
        curr_cfg_before = AlembicConfig(str(ALEMBIC_INI_PATH), stdout=curr_buf_before)
        curr_cfg_before.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_command.current(curr_cfg_before)
        assert curr_buf_before.getvalue().strip() == ""

        alembic_command.upgrade(alembic_cfg, "head")
        alembic_command.upgrade(alembic_cfg, "head")

        curr_buf_after = StringIO()
        curr_cfg_after = AlembicConfig(str(ALEMBIC_INI_PATH), stdout=curr_buf_after)
        curr_cfg_after.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_command.current(curr_cfg_after)
        assert "0002_add_assignment_due_date (head)" in curr_buf_after.getvalue()

        engine = create_postgres_engine(cfg)
        try:
            with engine.connect() as conn:
                # 16 expected tables + alembic_version; content_banks must not exist
                tables = {
                    row[0]
                    for row in conn.execute(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                        )
                    )
                }
                assert set(APPROVED_TABLE_NAMES).issubset(tables)
                assert "alembic_version" in tables
                assert "content_banks" not in tables

                # Verify exact migration revision
                version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert version == "0002_add_assignment_due_date"

                # Verify Primary Keys on all 16 tables in pg_constraint
                pk_tables = {
                    row[0]
                    for row in conn.execute(
                        text(
                            "SELECT c.relname FROM pg_constraint con "
                            "JOIN pg_class c ON c.oid = con.conrelid "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = 'public' AND con.contype = 'p'"
                        )
                    )
                }
                assert set(APPROVED_TABLE_NAMES).issubset(pk_tables)

                # Verify Foreign Keys have zero ON DELETE CASCADE on learner tables
                fk_rows = conn.execute(
                    text(
                        "SELECT c.relname, con.conname, con.confdeltype "
                        "FROM pg_constraint con "
                        "JOIN pg_class c ON c.oid = con.conrelid "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' AND con.contype = 'f'"
                    )
                ).all()
                assert len(fk_rows) >= 24
                for tbl_name, conname, del_type in fk_rows:
                    assert del_type in ("r", "n"), f"Unexpected FK delete rule '{del_type}' on {tbl_name}.{conname}"

                # Verify CHECK constraints exist
                ck_count = conn.execute(
                    text(
                        "SELECT COUNT(*) FROM pg_constraint con "
                        "JOIN pg_namespace n ON n.oid = con.connamespace "
                        "WHERE n.nspname = 'public' AND con.contype = 'c'"
                    )
                ).scalar_one()
                assert ck_count >= 50

                # Verify Partial Unique Indexes and non-unique child duplicate index
                idx_rows = {
                    row[0]: (row[1], row[2])
                    for row in conn.execute(
                        text(
                            "SELECT ic.relname, ix.indisunique, pg_get_expr(ix.indpred, ix.indrelid) "
                            "FROM pg_index ix "
                            "JOIN pg_class ic ON ic.oid = ix.indexrelid "
                            "JOIN pg_namespace n ON n.oid = ic.relnamespace "
                            "WHERE n.nspname = 'public'"
                        )
                    )
                }
                for partial_uq in (
                    "uq_users_email_lower",
                    "uq_child_profiles_login_email",
                    "uq_child_assignments_active_per_activity",
                    "uq_activity_sessions_idempotency",
                    "uq_attempts_session_id",
                ):
                    assert idx_rows[partial_uq][0] is True
                    assert idx_rows[partial_uq][1] is not None
                assert idx_rows["idx_child_profiles_norm_name_dob"][0] is False

                # Verify JSONB and TIMESTAMPTZ types
                col_types = {
                    (r[0], r[1]): r[2]
                    for r in conn.execute(
                        text(
                            "SELECT table_name, column_name, data_type "
                            "FROM information_schema.columns WHERE table_schema = 'public'"
                        )
                    )
                }
                assert col_types[("baseline_assessments", "recommendation_ids")] == "jsonb"
                assert col_types[("activity_sessions", "activity_metrics")] == "jsonb"
                assert col_types[("audit_logs", "changed_fields")] == "jsonb"
                assert col_types[("activity_sessions", "started_at")] == "timestamp with time zone"
                assert col_types[("audit_logs", "timestamp")] == "timestamp with time zone"

                # Verify append-only triggers in pg_trigger
                triggers = {
                    r[0]
                    for r in conn.execute(
                        text(
                            "SELECT t.tgname FROM pg_trigger t "
                            "JOIN pg_class c ON c.oid = t.tgrelid "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = 'public' AND NOT t.tgisinternal"
                        )
                    )
                }
                assert {"trg_audit_logs_append_only", "trg_assignment_history_append_only"}.issubset(triggers)

            # Downgrade cleanly drops all 16 tables, triggers, and function
            alembic_command.downgrade(alembic_cfg, "base")
            with engine.connect() as conn:
                remaining = {
                    r[0]
                    for r in conn.execute(
                        text(
                            "SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                        )
                    )
                }
                assert remaining.intersection(APPROVED_TABLE_NAMES) == set()
                fn_exists = conn.execute(
                    text("SELECT COUNT(*) FROM pg_proc WHERE proname = 'nirmaan_prevent_row_mutation'")
                ).scalar_one()
                assert fn_exists == 0

            # Re-upgrade cleanly succeeds
            alembic_command.upgrade(alembic_cfg, "head")
        finally:
            dispose_postgres_engine(engine)

    def test_relational_integrity_session_events_history_and_atomic_rollback(self, monkeypatch):
        dsn = _get_live_test_postgres_url()
        assert dsn is not None
        monkeypatch.setenv("NIRMAAN_PG_MIGRATION_URL", dsn)
        cfg = resolve_postgres_config(database_url=dsn, app_env="development")

        alembic_cfg = AlembicConfig(str(ALEMBIC_INI_PATH))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_command.downgrade(alembic_cfg, "base")
        alembic_command.upgrade(alembic_cfg, "head")

        engine = create_postgres_engine(cfg)
        try:
            with engine.begin() as conn:
                conn.execute(text(
                    "INSERT INTO users (user_id, full_name, email, role) VALUES "
                    "('staff_1', 'Teacher One', 'Teacher@nirmaan.example', 'teacher'),"
                    "('c1', 'Aarav', NULL, 'child'),"
                    "('c2', 'Aarav', NULL, 'child'),"
                    "('c3', 'Maya', NULL, 'child')"
                ))
                conn.execute(text(
                    "INSERT INTO firebase_identities (firebase_uid, nirmaan_user_id) VALUES "
                    "('fb_uid_1', 'staff_1')"
                ))
                conn.execute(text(
                    "INSERT INTO activities (activity_id, title, category, is_assignable) VALUES "
                    "('math_counting', 'Count', 'mathematics', true)"
                ))
                # Preserve duplicate learner names/DOBs cleanly
                conn.execute(text(
                    "INSERT INTO child_profiles (child_id, name, age, dob) VALUES "
                    "('c1', 'Aarav', 8, NULL), ('c2', 'Aarav', 8, NULL), ('c3', 'Maya', 9, '2017-05-01')"
                ))
                # Soft-REMOVED assignment + re-created ACTIVE assignment on same (c1, math_counting)
                conn.execute(text(
                    "INSERT INTO child_assignments (assignment_id, child_id, activity_id, status) VALUES "
                    "('asgn_removed', 'c1', 'math_counting', 'REMOVED'),"
                    "('asgn_active', 'c1', 'math_counting', 'ACTIVE')"
                ))
                conn.execute(text(
                    "INSERT INTO assignment_history "
                    "(history_id, assignment_id, child_id, activity_id, event_type, new_status, actor_user_id, actor_role) "
                    "VALUES ('ah_1', 'asgn_active', 'c1', 'math_counting', 'CREATED', 'ACTIVE', 'staff_1', 'teacher')"
                ))
                # Sessions linked both to active and historical REMOVED assignment + distinct/global idempotency
                conn.execute(text(
                    "INSERT INTO activity_sessions "
                    "(session_id, child_id, assignment_id, activity_id, status, accuracy, completion_percentage, idempotency_key) "
                    "VALUES "
                    "('sess_hist', 'c1', 'asgn_removed', 'math_counting', 'COMPLETED', 0.9, 100.0, 'idem_1'),"
                    "('sess_active', 'c1', 'asgn_active', 'math_counting', 'COMPLETED', 0.8, 100.0, NULL),"
                    "('sess_null_idem_2', 'c2', NULL, 'math_counting', 'STARTED', NULL, 0.0, NULL)"
                ))
                # Session processed events (distinct events allowed)
                conn.execute(text(
                    "INSERT INTO session_processed_events (session_id, event_id) VALUES "
                    "('sess_hist', 'evt_1'), ('sess_hist', 'evt_2')"
                ))
                # Session-linked attempt + multiple sessionless legacy attempts + nullable rubric assessment + dangling baseline recs
                conn.execute(text(
                    "INSERT INTO attempts (attempt_id, child_id, activity_id, skill, level, accuracy, time_spent_seconds, session_id) VALUES "
                    "('att_sess', 'c1', 'math_counting', 'Counting', 'Level 1', 0.9, 25.0, 'sess_hist'),"
                    "('att_leg_1', 'c1', 'math_counting', 'Counting', 'Level 1', 0.7, 30.0, NULL),"
                    "('att_leg_2', 'c2', 'math_counting', 'Counting', 'Level 1', 0.85, 20.0, NULL)"
                ))
                conn.execute(text(
                    "INSERT INTO assessments (assessment_id, child_id, evaluator_id, evaluator_role, attempt_id, skill, behavioral_observations) VALUES "
                    "('asmt_notes_only', 'c1', 'staff_1', 'teacher', 'att_leg_1', 'Counting', 'Notes-only nullable scores')"
                ))
                conn.execute(text(
                    "INSERT INTO baseline_assessments "
                    "(assessment_id, child_id, evaluator_id, evaluator_role, math_score, literacy_score, motor_score, visual_motor_score, recommendation_ids) "
                    "VALUES ('base_1', 'c1', 'staff_1', 'teacher', 3, 3, 4, 4, '[\"missing_rec_1\", \"missing_rec_2\"]'::jsonb)"
                ))
                conn.execute(text(
                    "INSERT INTO audit_logs (audit_id, actor_user_id, actor_role, action, target_type, target_id) VALUES "
                    "('aud_1', 'staff_1', 'teacher', 'ASSIGNMENT_CREATED', 'ChildProfile', 'c1')"
                ))

            # Every relational / check / uniqueness violation rejects cleanly:
            bad_statements = [
                # Child profile without corresponding user row
                "INSERT INTO child_profiles (child_id, name, age) VALUES ('no_such_user', 'Ghost', 8)",
                # Firebase UID already mapped or user mapped twice
                "INSERT INTO firebase_identities (firebase_uid, nirmaan_user_id) VALUES ('fb_uid_1', 'c1')",
                "INSERT INTO firebase_identities (firebase_uid, nirmaan_user_id) VALUES ('fb_uid_2', 'staff_1')",
                # Case-insensitive duplicate non-child email
                "INSERT INTO users (user_id, full_name, email, role) VALUES ('staff_dup', 'Dup', 'teacher@nirmaan.example', 'teacher')",
                # Duplicate active assignment for same (child_id, activity_id)
                "INSERT INTO child_assignments (assignment_id, child_id, activity_id, status) VALUES ('asgn_dup', 'c1', 'math_counting', 'ACTIVE')",
                # Duplicate session_id or duplicate idempotency_key
                "INSERT INTO activity_sessions (session_id, child_id, activity_id) VALUES ('sess_hist', 'c1', 'math_counting')",
                "INSERT INTO activity_sessions (session_id, child_id, activity_id, idempotency_key) VALUES ('sess_dup_idem', 'c2', 'math_counting', 'idem_1')",
                # Duplicate attempt for same completed session
                "INSERT INTO attempts (attempt_id, child_id, activity_id, skill, level, accuracy, time_spent_seconds, session_id) VALUES ('att_dup_sess', 'c1', 'math_counting', 'Counting', 'Level 1', 0.9, 10.0, 'sess_hist')",
                # Duplicate (session_id, event_id)
                "INSERT INTO session_processed_events (session_id, event_id) VALUES ('sess_hist', 'evt_1')",
                # Invalid status, invalid activity category, accuracy out of 0..1, completion_percentage out of 0..100, invalid FK
                "INSERT INTO activity_sessions (session_id, child_id, activity_id, status) VALUES ('sess_bad_st', 'c1', 'math_counting', 'BOGUS')",
                "INSERT INTO activities (activity_id, title, category) VALUES ('act_bad', 'Bad', 'quantum_physics')",
                "INSERT INTO attempts (attempt_id, child_id, activity_id, skill, level, accuracy, time_spent_seconds) VALUES ('att_bad_acc', 'c1', 'math_counting', 'Counting', 'Level 1', 1.25, 10.0)",
                "INSERT INTO activity_sessions (session_id, child_id, activity_id, accuracy) VALUES ('sess_bad_acc', 'c1', 'math_counting', -0.1)",
                "INSERT INTO activity_sessions (session_id, child_id, activity_id, completion_percentage) VALUES ('sess_bad_pct', 'c1', 'math_counting', 105.0)",
                "INSERT INTO attempts (attempt_id, child_id, activity_id, skill, level, accuracy, time_spent_seconds) VALUES ('att_bad_fk', 'c1', 'nonexistent_activity', 'Counting', 'Level 1', 0.5, 10.0)",
            ]
            for bad_sql in bad_statements:
                with pytest.raises(IntegrityError):
                    with engine.begin() as conn:
                        conn.execute(text(bad_sql))

            # Atomic rollback test: valid insert followed by constraint failure leaves zero orphan rows
            with pytest.raises(IntegrityError):
                with engine.begin() as conn:
                    conn.execute(text(
                        "INSERT INTO activity_sessions (session_id, child_id, activity_id) "
                        "VALUES ('sess_rollback_orphan_check', 'c1', 'math_counting')"
                    ))
                    conn.execute(text(
                        "INSERT INTO attempts (attempt_id, child_id, activity_id, skill, level, accuracy, time_spent_seconds, session_id) "
                        "VALUES ('att_rollback', 'c1', 'math_counting', 'Counting', 'Level 1', 1.9, 5.0, 'sess_rollback_orphan_check')"
                    ))

            with engine.connect() as conn:
                orphan_count = conn.execute(
                    text("SELECT COUNT(*) FROM activity_sessions WHERE session_id = 'sess_rollback_orphan_check'")
                ).scalar_one()
                assert orphan_count == 0
        finally:
            dispose_postgres_engine(engine)

        # Clean downgrade verification on populated synthetic database
        alembic_command.downgrade(alembic_cfg, "base")
        alembic_command.upgrade(alembic_cfg, "head")
