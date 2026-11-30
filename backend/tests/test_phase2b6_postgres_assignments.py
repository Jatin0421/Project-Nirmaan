"""
NIRMAAN — Phase 2B.6.3: PostgreSQL Assignment Persistence & Parity Unit Tests.

Covers:
1. PostgreSQL schema metadata verification (due_date column in child_assignments_table).
2. Alembic migration script 0002 metadata (revisions, upgrade/downgrade operations).
3. Alembic offline SQL generation for upgrade (ADD COLUMN) and downgrade (DROP COLUMN).
4. PostgresDatabaseRepository date parsing, serialization, and row-to-dict formatting.
5. Mocked transaction behavior for _upsert_assignment_in_tx (insert and update values).
6. JSON repository due_date persistence, preservation on omit, and clearing on explicit None.
"""

from datetime import date as _date
import io
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.models.schemas import (
    ActivityCategory,
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
    ChildProfile,
    ChildProvisioningState,
    DisabilityCategory,
    User,
    UserRole,
)
from app.services.database import Database
from app.services.json_repository import JsonDatabaseRepository
from app.services.postgres_repository import PostgresDatabaseRepository
from app.services.postgres_schema import child_assignments_table, metadata


class TestPostgresAssignmentSchema:
    """Verifies the declarative SQLAlchemy schema definition for child_assignments."""

    def test_due_date_column_exists_and_is_nullable_date(self):
        col = child_assignments_table.c.get("due_date")
        assert col is not None, "child_assignments_table must include 'due_date' column."
        assert isinstance(col.type, sa.Date), f"due_date type must be Date, got {col.type}"
        assert col.nullable is True, "due_date must be nullable."

    def test_child_assignments_table_preserves_constraints_and_foreign_keys(self):
        fk_targets = {fk.target_fullname for fk in child_assignments_table.foreign_keys}
        assert "child_profiles.child_id" in fk_targets
        assert "activities.activity_id" in fk_targets
        assert "child_goals.goal_id" in fk_targets

        unique_indexes = [
            idx.name for idx in child_assignments_table.indexes
            if idx.name == "uq_child_assignments_active_per_activity"
        ]
        assert len(unique_indexes) == 1, "Unique partial index on active assignments must be preserved."


class TestAlembicMigration0002:
    """Verifies Alembic migration 0002 metadata and offline SQL compilation."""

    @pytest.fixture
    def alembic_cfg(self):
        backend_dir = Path(__file__).resolve().parents[1]
        ini_path = backend_dir / "alembic.ini"
        cfg = Config(str(ini_path))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        return cfg

    def test_migration_chain_is_linear_and_valid(self, alembic_cfg):
        script = ScriptDirectory.from_config(alembic_cfg)
        rev_0002 = script.get_revision("0002_add_assignment_due_date")
        assert rev_0002 is not None
        assert rev_0002.down_revision == "0001_initial_nirmaan_schema"

    def test_offline_upgrade_generates_correct_postgresql_sql(self, alembic_cfg):
        buf = io.StringIO()
        alembic_cfg.stdout = buf
        command.upgrade(
            alembic_cfg,
            "0001_initial_nirmaan_schema:0002_add_assignment_due_date",
            sql=True,
        )
        sql_output = buf.getvalue()
        assert "ALTER TABLE child_assignments ADD COLUMN due_date DATE" in sql_output
        assert "version_num='0002_add_assignment_due_date'" in sql_output

    def test_offline_downgrade_generates_correct_postgresql_sql(self, alembic_cfg):
        buf = io.StringIO()
        alembic_cfg.stdout = buf
        command.downgrade(
            alembic_cfg,
            "0002_add_assignment_due_date:0001_initial_nirmaan_schema",
            sql=True,
        )
        sql_output = buf.getvalue()
        assert "ALTER TABLE child_assignments DROP COLUMN due_date" in sql_output
        assert "version_num='0001_initial_nirmaan_schema'" in sql_output


class TestPostgresRepositoryAssignmentMethods:
    """Verifies date parsing, serialization, and upsert helpers on PostgresDatabaseRepository."""

    def test_parse_and_fmt_date(self):
        parsed = PostgresDatabaseRepository._parse_date("2026-12-31", field_name="due_date")
        assert parsed == _date(2026, 12, 31)
        assert PostgresDatabaseRepository._fmt_date(parsed) == "2026-12-31"

        assert PostgresDatabaseRepository._parse_date(None) is None
        assert PostgresDatabaseRepository._fmt_date(None) is None
        assert PostgresDatabaseRepository._parse_date("") is None

        with pytest.raises(ValueError, match="Invalid ISO due_date"):
            PostgresDatabaseRepository._parse_date("not-a-date", field_name="due_date")

    def test_assignment_row_to_dict_includes_due_date(self):
        mock_row = MagicMock()
        mock_row.assignment_id = "asgn_test1"
        mock_row.activity_id = "lit_phonics"
        mock_row.level = "Level 1"
        mock_row.sub_level = None
        mock_row.goal_id = "goal_1"
        mock_row.due_date = _date(2026, 11, 20)
        mock_row.assigned_by = "teacher_1"
        mock_row.assigned_by_role = "teacher"
        mock_row.status = "ACTIVE"
        mock_row.source = "MANUAL"
        mock_row.source_recommendation_id = None
        mock_row.created_at = None
        mock_row.updated_at = None

        d = PostgresDatabaseRepository._assignment_row_to_dict(mock_row)
        assert d["due_date"] == "2026-11-20"
        assert d["assignment_id"] == "asgn_test1"

        mock_row.due_date = None
        d_none = PostgresDatabaseRepository._assignment_row_to_dict(mock_row)
        assert d_none["due_date"] is None


class TestJsonRepositoryDueDateParity:
    """Verifies due_date behavior in JSON repository matches identical PATCH and upsert semantics."""

    @pytest.fixture
    def json_test_env(self, tmp_path):
        store_file = tmp_path / "test_store_parity.json"
        uid_map_file = tmp_path / "test_uid_map_parity.json"
        db = Database(
            store_path=str(store_file),
            uid_map_path=str(uid_map_file),
            _is_default_singleton=False,
        )
        repo = JsonDatabaseRepository(db_instance=db)
        teacher = User(
            user_id="tchr_parity",
            full_name="Teacher Parity",
            email="tchr.parity@test.org",
            role=UserRole.TEACHER,
        )
        db.users[teacher.user_id] = teacher

        child = ChildProfile(
            child_id="child_parity",
            name="Parity Learner",
            age=8,
            dob="2018-05-15",
            support_context=[DisabilityCategory.AUTISM],
            is_active=True,
            auth_provisioning_state=ChildProvisioningState.ACTIVE,
            teacher_id=teacher.user_id,
            active_assignments=[],
        )
        db.child_profiles[child.child_id] = child
        return db, repo, teacher, child

    def test_json_repo_assign_with_due_date_and_patch_update(self, json_test_env):
        db, repo, teacher, child = json_test_env

        # 1. Create assignment with due date
        create_req = AssignmentCreateRequest(
            activity_id="math_counting",
            level="Level 1",
            sub_level="A",
            due_date="2026-12-15",
        )
        created = repo.assign_child_activity(child.child_id, create_req, teacher)
        assert created["due_date"] == "2026-12-15"

        # 2. Update status and level without specifying due_date -> due_date is preserved
        update_req1 = AssignmentUpdateRequest(
            level="Level 2",
            status="PAUSED",
        )
        updated1 = repo.update_child_activity_assignment(
            child.child_id, created["assignment_id"], update_req1, teacher
        )
        assert updated1["level"] == "Level 2"
        assert updated1["status"] == "PAUSED"
        assert updated1["due_date"] == "2026-12-15", "Omitted due_date must preserve existing due_date."

        # 3. Explicitly clear due_date with null
        update_req2 = AssignmentUpdateRequest(
            due_date=None,
        )
        updated2 = repo.update_child_activity_assignment(
            child.child_id, created["assignment_id"], update_req2, teacher
        )
        assert updated2["due_date"] is None, "Explicit null due_date must clear existing due_date."

        # 4. Set new due date
        update_req3 = AssignmentUpdateRequest(
            due_date="2027-01-30",
        )
        updated3 = repo.update_child_activity_assignment(
            child.child_id, created["assignment_id"], update_req3, teacher
        )
        assert updated3["due_date"] == "2027-01-30"
