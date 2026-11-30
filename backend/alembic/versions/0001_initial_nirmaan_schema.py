"""Initial Nirmaan Step 2A.2 16-table PostgreSQL schema with append-only audit and history triggers.

Revision ID: 0001_initial_nirmaan_schema
Revises:
Create Date: 2026-11-12 02:41:00+00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.services.postgres_schema import (
    APPEND_ONLY_FUNCTION_DOWN_SQL,
    APPEND_ONLY_FUNCTION_UP_SQL,
    ASSIGNMENT_HISTORY_TRIGGER_DOWN_SQL,
    ASSIGNMENT_HISTORY_TRIGGER_UP_SQL,
    AUDIT_LOGS_TRIGGER_DOWN_SQL,
    AUDIT_LOGS_TRIGGER_UP_SQL,
)

revision = "0001_initial_nirmaan_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(APPEND_ONLY_FUNCTION_UP_SQL)

    # 1. users
    op.create_table(
        "users",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_users"),
        sa.CheckConstraint("btrim(user_id) <> ''", name="ck_users_user_id_nonblank"),
        sa.CheckConstraint("btrim(full_name) <> ''", name="ck_users_full_name_nonblank"),
        sa.CheckConstraint(
            "role IN ('child', 'teacher', 'therapist', 'parent', 'admin')",
            name="ck_users_role_valid",
        ),
        sa.CheckConstraint(
            "role = 'child' OR (email IS NOT NULL AND btrim(email) <> '')",
            name="chk_users_nonchild_email_required",
        ),
    )
    op.create_index(
        "uq_users_email_lower",
        "users",
        [sa.text("LOWER(btrim(email))")],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL AND btrim(email) <> ''"),
    )
    op.create_index("idx_users_role", "users", ["role"], unique=False)

    # 2. firebase_identities
    op.create_table(
        "firebase_identities",
        sa.Column("firebase_uid", sa.Text(), nullable=False),
        sa.Column("nirmaan_user_id", sa.Text(), nullable=False),
        sa.Column(
            "linked_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.PrimaryKeyConstraint("firebase_uid", name="pk_firebase_identities"),
        sa.UniqueConstraint("nirmaan_user_id", name="uq_firebase_identities_nirmaan_user_id"),
        sa.ForeignKeyConstraint(
            ["nirmaan_user_id"],
            ["users.user_id"],
            name="fk_firebase_identities_user",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        sa.CheckConstraint("btrim(firebase_uid) <> ''", name="ck_firebase_identities_uid_nonblank"),
    )

    # 3. activities (content_banks remains static application config, not a table)
    op.create_table(
        "activities",
        sa.Column("activity_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "levels",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "sub_levels",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("theme", sa.Text(), nullable=True),
        sa.Column(
            "supported_disabilities",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("is_assignable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.PrimaryKeyConstraint("activity_id", name="pk_activities"),
        sa.CheckConstraint("btrim(activity_id) <> ''", name="ck_activities_activity_id_nonblank"),
        sa.CheckConstraint("btrim(title) <> ''", name="ck_activities_title_nonblank"),
        sa.CheckConstraint(
            "category IN ('mathematics', 'literacy', 'motor_control', 'visual_motor', 'memory', 'puzzles')",
            name="ck_activities_category_valid",
        ),
        sa.CheckConstraint("jsonb_typeof(levels) = 'array'", name="ck_activities_levels_array"),
        sa.CheckConstraint("jsonb_typeof(sub_levels) = 'array'", name="ck_activities_sub_levels_array"),
        sa.CheckConstraint(
            "jsonb_typeof(supported_disabilities) = 'array'",
            name="ck_activities_supported_disabilities_array",
        ),
    )
    op.create_index(
        "idx_activities_category_assignable",
        "activities",
        ["category", "is_assignable"],
        unique=False,
    )

    # 4. child_profiles
    op.create_table(
        "child_profiles",
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("age", sa.SmallInteger(), nullable=False),
        sa.Column("dob", sa.Date(), nullable=True),
        sa.Column(
            "strengths",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "difficulties",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "interests",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("teacher_id", sa.Text(), nullable=True),
        sa.Column("therapist_id", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("guardian_contact", sa.Text(), nullable=True),
        sa.Column("initial_observations", sa.Text(), nullable=True),
        sa.Column(
            "baseline_status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'PENDING'"),
        ),
        sa.Column("created_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("updated_by", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deactivated_by", sa.Text(), nullable=True),
        sa.Column("deactivated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "auth_provisioning_state",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'NOT_PROVISIONED'"),
        ),
        sa.Column("learner_login_email", sa.Text(), nullable=True),
        sa.Column("guardian_notification_email", sa.Text(), nullable=True),
        sa.Column("auth_suspended", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("auth_suspended_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("auth_suspended_by", sa.Text(), nullable=True),
        sa.Column("auth_sync_pending_reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("child_id", name="pk_child_profiles"),
        sa.ForeignKeyConstraint(
            ["child_id"],
            ["users.user_id"],
            name="fk_child_profiles_child_user",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        sa.ForeignKeyConstraint(["teacher_id"], ["users.user_id"], name="fk_child_profiles_teacher", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["therapist_id"], ["users.user_id"], name="fk_child_profiles_therapist", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_id"], ["users.user_id"], name="fk_child_profiles_parent", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.user_id"], name="fk_child_profiles_created_by", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.user_id"], name="fk_child_profiles_updated_by", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["deactivated_by"], ["users.user_id"], name="fk_child_profiles_deactivated_by", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["auth_suspended_by"], ["users.user_id"], name="fk_child_profiles_auth_suspended_by", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_child_profiles_name_nonblank"),
        sa.CheckConstraint("age >= 0", name="ck_child_profiles_age_nonnegative"),
        sa.CheckConstraint("jsonb_typeof(strengths) = 'array'", name="ck_child_profiles_strengths_array"),
        sa.CheckConstraint("jsonb_typeof(difficulties) = 'array'", name="ck_child_profiles_difficulties_array"),
        sa.CheckConstraint("jsonb_typeof(interests) = 'array'", name="ck_child_profiles_interests_array"),
        sa.CheckConstraint("baseline_status IN ('PENDING', 'COMPLETED')", name="ck_child_profiles_baseline_status_valid"),
        sa.CheckConstraint(
            "auth_provisioning_state IN ("
            "'NOT_PROVISIONED', 'PROVISIONING', 'FIREBASE_USER_CREATED', "
            "'CLAIMS_SYNCED', 'FIRESTORE_SYNCED', 'UID_MAPPING_PENDING', "
            "'PENDING_ACTIVATION', 'ACTIVE', 'FAILED_RETRYABLE', 'SUSPENDED'"
            ")",
            name="ck_child_profiles_auth_state_valid",
        ),
    )
    op.create_index(
        "idx_child_profiles_norm_name_dob",
        "child_profiles",
        [sa.text("LOWER(btrim(name))"), "dob"],
        unique=False,
    )
    op.create_index("idx_child_profiles_teacher_active", "child_profiles", ["teacher_id", "is_active"], unique=False)
    op.create_index("idx_child_profiles_therapist_active", "child_profiles", ["therapist_id", "is_active"], unique=False)
    op.create_index("idx_child_profiles_parent_active", "child_profiles", ["parent_id", "is_active"], unique=False)
    op.create_index(
        "uq_child_profiles_login_email",
        "child_profiles",
        [sa.text("LOWER(btrim(learner_login_email))")],
        unique=True,
        postgresql_where=sa.text("learner_login_email IS NOT NULL AND btrim(learner_login_email) <> ''"),
    )

    # 5. child_support_contexts
    op.create_table(
        "child_support_contexts",
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("child_id", "category", name="pk_child_support_contexts"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_child_support_contexts_child", ondelete="RESTRICT"),
        sa.CheckConstraint(
            "category IN ("
            "'Autism Spectrum Disorder', 'ADHD', 'Down Syndrome', "
            "'Dyslexia', 'Dysgraphia', 'Dyscalculia', 'Amblyopia / Visual-Motor'"
            ")",
            name="ck_child_support_contexts_category_valid",
        ),
    )
    op.create_index("idx_child_support_contexts_category", "child_support_contexts", ["category"], unique=False)

    # 6. child_goals
    op.create_table(
        "child_goals",
        sa.Column("goal_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'IN_PROGRESS'")),
        sa.PrimaryKeyConstraint("goal_id", name="pk_child_goals"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_child_goals_child", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(goal_id) <> ''", name="ck_child_goals_goal_id_nonblank"),
        sa.CheckConstraint("length(btrim(title)) >= 2", name="ck_child_goals_title_minlen"),
        sa.CheckConstraint(
            "category IN ('mathematics', 'literacy', 'motor_control', 'visual_motor', 'memory', 'puzzles')",
            name="ck_child_goals_category_valid",
        ),
        sa.CheckConstraint("status IN ('IN_PROGRESS', 'ACHIEVED', 'ON_HOLD')", name="ck_child_goals_status_valid"),
    )
    op.create_index("idx_child_goals_child_status", "child_goals", ["child_id", "status"], unique=False)

    # 7. adaptive_recommendations
    op.create_table(
        "adaptive_recommendations",
        sa.Column("recommendation_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("activity_id", sa.Text(), nullable=False),
        sa.Column("skill", sa.Text(), nullable=False),
        sa.Column("current_level", sa.Text(), nullable=False),
        sa.Column("current_sub_level", sa.Text(), nullable=True),
        sa.Column("recommended_action", sa.Text(), nullable=False),
        sa.Column("target_level", sa.Text(), nullable=False),
        sa.Column("target_sub_level", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "metrics_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PENDING_REVIEW'")),
        sa.Column("reviewed_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("recommendation_id", name="pk_adaptive_recommendations"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_adaptive_recommendations_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.activity_id"], name="fk_adaptive_recommendations_activity", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.user_id"], name="fk_adaptive_recommendations_reviewed_by", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(recommendation_id) <> ''", name="ck_adaptive_recs_id_nonblank"),
        sa.CheckConstraint("btrim(skill) <> ''", name="ck_adaptive_recs_skill_nonblank"),
        sa.CheckConstraint("btrim(current_level) <> ''", name="ck_adaptive_recs_current_level_nonblank"),
        sa.CheckConstraint(
            "recommended_action IN ('ADVANCE_LEVEL', 'MAINTAIN_LEVEL', 'BRANCH_SUBLEVEL_EASIER')",
            name="ck_adaptive_recs_recommended_action_valid",
        ),
        sa.CheckConstraint("btrim(target_level) <> ''", name="ck_adaptive_recs_target_level_nonblank"),
        sa.CheckConstraint("jsonb_typeof(metrics_summary) = 'object'", name="ck_adaptive_recs_metrics_summary_object"),
        sa.CheckConstraint(
            "status IN ('PENDING_REVIEW', 'APPROVED', 'MODIFIED', 'REJECTED')",
            name="ck_adaptive_recs_status_valid",
        ),
    )
    op.create_index(
        "idx_recommendations_child_status_created",
        "adaptive_recommendations",
        ["child_id", "status", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_recommendations_child_act_created",
        "adaptive_recommendations",
        ["child_id", "activity_id", sa.text("created_at DESC")],
        unique=False,
    )

    # 8. child_assignments
    op.create_table(
        "child_assignments",
        sa.Column("assignment_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("activity_id", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False, server_default=sa.text("'Level 1'")),
        sa.Column("sub_level", sa.Text(), nullable=True),
        sa.Column("goal_id", sa.Text(), nullable=True),
        sa.Column("assigned_by", sa.Text(), nullable=True),
        sa.Column("assigned_by_role", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("source", sa.Text(), nullable=False, server_default=sa.text("'MANUAL'")),
        sa.Column("source_recommendation_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("assignment_id", name="pk_child_assignments"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_child_assignments_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.activity_id"], name="fk_child_assignments_activity", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["goal_id"], ["child_goals.goal_id"], name="fk_child_assignments_goal", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assigned_by"], ["users.user_id"], name="fk_child_assignments_assigned_by", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_recommendation_id"],
            ["adaptive_recommendations.recommendation_id"],
            name="fk_child_assignments_source_rec",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("btrim(assignment_id) <> ''", name="ck_child_assignments_id_nonblank"),
        sa.CheckConstraint("level IN ('Level 1', 'Level 2', 'Level 3')", name="ck_child_assignments_level_valid"),
        sa.CheckConstraint("status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'REMOVED')", name="ck_child_assignments_status_valid"),
        sa.CheckConstraint("source IN ('MANUAL', 'ADAPTIVE_APPROVED', 'LEGACY')", name="ck_child_assignments_source_valid"),
    )
    op.create_index(
        "uq_child_assignments_active_per_activity",
        "child_assignments",
        ["child_id", "activity_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'REMOVED'"),
    )
    op.create_index("idx_child_assignments_child_status", "child_assignments", ["child_id", "status"], unique=False)

    # 9. assignment_history
    op.create_table(
        "assignment_history",
        sa.Column("history_id", sa.Text(), nullable=False),
        sa.Column("assignment_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("activity_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("previous_level", sa.Text(), nullable=True),
        sa.Column("previous_sub_level", sa.Text(), nullable=True),
        sa.Column("previous_status", sa.Text(), nullable=True),
        sa.Column("new_level", sa.Text(), nullable=True),
        sa.Column("new_sub_level", sa.Text(), nullable=True),
        sa.Column("new_status", sa.Text(), nullable=False),
        sa.Column("source_recommendation_id", sa.Text(), nullable=True),
        sa.Column("actor_user_id", sa.Text(), nullable=False),
        sa.Column("actor_role", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("history_id", name="pk_assignment_history"),
        sa.ForeignKeyConstraint(["assignment_id"], ["child_assignments.assignment_id"], name="fk_assignment_history_assignment", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_assignment_history_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.activity_id"], name="fk_assignment_history_activity", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["source_recommendation_id"],
            ["adaptive_recommendations.recommendation_id"],
            name="fk_assignment_history_source_rec",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("btrim(history_id) <> ''", name="ck_assignment_history_id_nonblank"),
        sa.CheckConstraint(
            "event_type IN ('CREATED', 'UPDATED', 'RECOMMENDATION_SYNCED', 'REMOVED')",
            name="ck_assignment_history_event_type_valid",
        ),
        sa.CheckConstraint(
            "new_status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'REMOVED')",
            name="ck_assignment_history_new_status_valid",
        ),
    )
    op.create_index("idx_assignment_history_child_ts", "assignment_history", ["child_id", sa.text("timestamp DESC")], unique=False)
    op.create_index("idx_assignment_history_asgn_ts", "assignment_history", ["assignment_id", sa.text("timestamp ASC")], unique=False)
    op.create_index(
        "idx_assignment_history_source_rec",
        "assignment_history",
        ["source_recommendation_id"],
        unique=False,
        postgresql_where=sa.text("source_recommendation_id IS NOT NULL"),
    )
    op.execute(ASSIGNMENT_HISTORY_TRIGGER_UP_SQL)

    # 10. activity_sessions
    op.create_table(
        "activity_sessions",
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("assignment_id", sa.Text(), nullable=True),
        sa.Column("activity_id", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False, server_default=sa.text("'Level 1'")),
        sa.Column("sub_level", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'STARTED'")),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("last_activity_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("last_heartbeat_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("duration_seconds", postgresql.DOUBLE_PRECISION(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("elapsed_seconds", postgresql.DOUBLE_PRECISION(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("steps_total", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("steps_completed", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("completion_percentage", postgresql.DOUBLE_PRECISION(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("items_attempted", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_correct", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("items_incorrect", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("score", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column("max_score", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column("accuracy", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column(
            "error_patterns",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("interruption_reason", sa.Text(), nullable=True),
        sa.Column("recommendation_id", sa.Text(), nullable=True),
        sa.Column(
            "activity_metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("session_id", name="pk_activity_sessions"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_activity_sessions_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assignment_id"], ["child_assignments.assignment_id"], name="fk_activity_sessions_assignment", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.activity_id"], name="fk_activity_sessions_activity", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["recommendation_id"],
            ["adaptive_recommendations.recommendation_id"],
            name="fk_activity_sessions_recommendation",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("btrim(session_id) <> ''", name="ck_activity_sessions_id_nonblank"),
        sa.CheckConstraint(
            "status IN ('STARTED', 'IN_PROGRESS', 'COMPLETED', 'ABANDONED', 'INTERRUPTED')",
            name="ck_activity_sessions_status_valid",
        ),
        sa.CheckConstraint("duration_seconds >= 0.0", name="ck_activity_sessions_duration_nonneg"),
        sa.CheckConstraint("elapsed_seconds >= 0.0", name="ck_activity_sessions_elapsed_nonneg"),
        sa.CheckConstraint("steps_total >= 0", name="ck_activity_sessions_steps_total_nonneg"),
        sa.CheckConstraint("steps_completed >= 0", name="ck_activity_sessions_steps_completed_nonneg"),
        sa.CheckConstraint("completion_percentage >= 0.0 AND completion_percentage <= 100.0", name="ck_activity_sessions_completion_pct_range"),
        sa.CheckConstraint("items_attempted >= 0", name="ck_activity_sessions_items_attempted_nonneg"),
        sa.CheckConstraint("items_correct >= 0", name="ck_activity_sessions_items_correct_nonneg"),
        sa.CheckConstraint("items_incorrect >= 0", name="ck_activity_sessions_items_incorrect_nonneg"),
        sa.CheckConstraint("retry_count >= 0", name="ck_activity_sessions_retry_nonneg"),
        sa.CheckConstraint("score IS NULL OR score >= 0.0", name="ck_activity_sessions_score_nonneg"),
        sa.CheckConstraint("max_score IS NULL OR max_score >= 0.0", name="ck_activity_sessions_max_score_nonneg"),
        sa.CheckConstraint("accuracy IS NULL OR (accuracy >= 0.0 AND accuracy <= 1.0)", name="ck_activity_sessions_accuracy_range"),
        sa.CheckConstraint("jsonb_typeof(error_patterns) = 'array'", name="ck_activity_sessions_error_patterns_array"),
        sa.CheckConstraint("jsonb_typeof(activity_metrics) = 'object'", name="ck_activity_sessions_metrics_object"),
        sa.CheckConstraint("steps_total = 0 OR steps_completed <= steps_total", name="chk_session_steps"),
        sa.CheckConstraint("items_correct + items_incorrect <= items_attempted", name="chk_session_items"),
        sa.CheckConstraint("max_score IS NULL OR score IS NULL OR score <= max_score", name="chk_session_score_cap"),
        sa.CheckConstraint(
            "last_activity_at + INTERVAL '5 milliseconds' >= started_at "
            "AND (completed_at IS NULL OR completed_at + INTERVAL '5 milliseconds' >= started_at) "
            "AND (last_heartbeat_at IS NULL OR last_heartbeat_at + INTERVAL '5 milliseconds' >= started_at) "
            "AND updated_at + INTERVAL '5 milliseconds' >= created_at",
            name="chk_session_times",
        ),
    )
    op.create_index(
        "uq_activity_sessions_idempotency",
        "activity_sessions",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index("idx_activity_sessions_child_started", "activity_sessions", ["child_id", sa.text("started_at DESC")], unique=False)
    op.create_index("idx_activity_sessions_child_status", "activity_sessions", ["child_id", "status"], unique=False)
    op.create_index(
        "idx_activity_sessions_assignment",
        "activity_sessions",
        ["assignment_id"],
        unique=False,
        postgresql_where=sa.text("assignment_id IS NOT NULL"),
    )

    # 11. session_processed_events
    op.create_table(
        "session_processed_events",
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("processed_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("session_id", "event_id", name="pk_session_processed_events"),
        sa.ForeignKeyConstraint(["session_id"], ["activity_sessions.session_id"], name="fk_session_processed_events_session", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(event_id) <> ''", name="ck_session_processed_events_event_nonblank"),
    )

    # 12. attempts (canonical attempts.session_id FK; no phantom score column)
    op.create_table(
        "attempts",
        sa.Column("attempt_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("activity_id", sa.Text(), nullable=False),
        sa.Column("skill", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("sub_level", sa.Text(), nullable=True),
        sa.Column("accuracy", postgresql.DOUBLE_PRECISION(), nullable=False),
        sa.Column("time_spent_seconds", postgresql.DOUBLE_PRECISION(), nullable=False),
        sa.Column("attempts_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "error_patterns",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("path_points", postgresql.JSONB(astext_type=sa.Text(), none_as_null=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("path_accuracy", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column("deviation_score", postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("session_id", sa.Text(), nullable=True),
        sa.Column("assignment_id", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("attempt_id", name="pk_attempts"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_attempts_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.activity_id"], name="fk_attempts_activity", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["session_id"], ["activity_sessions.session_id"], name="fk_attempts_session", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["assignment_id"], ["child_assignments.assignment_id"], name="fk_attempts_assignment", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(attempt_id) <> ''", name="ck_attempts_id_nonblank"),
        sa.CheckConstraint("btrim(skill) <> ''", name="ck_attempts_skill_nonblank"),
        sa.CheckConstraint("btrim(level) <> ''", name="ck_attempts_level_nonblank"),
        sa.CheckConstraint("accuracy >= 0.0 AND accuracy <= 1.0", name="ck_attempts_accuracy_range"),
        sa.CheckConstraint("time_spent_seconds >= 0.0", name="ck_attempts_time_nonneg"),
        sa.CheckConstraint("attempts_count >= 1", name="ck_attempts_count_min"),
        sa.CheckConstraint("jsonb_typeof(error_patterns) = 'array'", name="ck_attempts_error_patterns_array"),
        sa.CheckConstraint("path_points IS NULL OR jsonb_typeof(path_points) = 'array'", name="ck_attempts_path_points_array"),
        sa.CheckConstraint("path_accuracy IS NULL OR (path_accuracy >= 0.0 AND path_accuracy <= 1.0)", name="ck_attempts_path_accuracy_range"),
        sa.CheckConstraint("deviation_score IS NULL OR deviation_score >= 0.0", name="ck_attempts_deviation_nonneg"),
    )
    op.create_index(
        "uq_attempts_session_id",
        "attempts",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("session_id IS NOT NULL"),
    )
    op.create_index("idx_attempts_child_ts", "attempts", ["child_id", sa.text("timestamp DESC")], unique=False)
    op.create_index("idx_attempts_child_skill_ts", "attempts", ["child_id", "skill", sa.text("timestamp DESC")], unique=False)
    op.create_index(
        "idx_attempts_assignment",
        "attempts",
        ["assignment_id"],
        unique=False,
        postgresql_where=sa.text("assignment_id IS NOT NULL"),
    )

    # 13. baseline_assessments
    op.create_table(
        "baseline_assessments",
        sa.Column("assessment_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'success'")),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("evaluator_id", sa.Text(), nullable=False),
        sa.Column("evaluator_role", sa.Text(), nullable=False),
        sa.Column("math_score", sa.SmallInteger(), nullable=False),
        sa.Column("literacy_score", sa.SmallInteger(), nullable=False),
        sa.Column("motor_score", sa.SmallInteger(), nullable=False),
        sa.Column("visual_motor_score", sa.SmallInteger(), nullable=False),
        sa.Column(
            "strengths",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "difficulties",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "recommendation_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("observations", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("assessment_id", name="pk_baseline_assessments"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_baseline_assessments_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluator_id"], ["users.user_id"], name="fk_baseline_assessments_evaluator", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(assessment_id) <> ''", name="ck_baseline_assessments_id_nonblank"),
        sa.CheckConstraint(
            "evaluator_role IN ('child', 'teacher', 'therapist', 'parent', 'admin')",
            name="ck_baseline_assessments_role_valid",
        ),
        sa.CheckConstraint("math_score BETWEEN 1 AND 5", name="ck_baseline_assessments_math_range"),
        sa.CheckConstraint("literacy_score BETWEEN 1 AND 5", name="ck_baseline_assessments_literacy_range"),
        sa.CheckConstraint("motor_score BETWEEN 1 AND 5", name="ck_baseline_assessments_motor_range"),
        sa.CheckConstraint("visual_motor_score BETWEEN 1 AND 5", name="ck_baseline_assessments_visual_range"),
        sa.CheckConstraint("jsonb_typeof(strengths) = 'array'", name="ck_baseline_assessments_strengths_array"),
        sa.CheckConstraint("jsonb_typeof(difficulties) = 'array'", name="ck_baseline_assessments_difficulties_array"),
        sa.CheckConstraint("jsonb_typeof(recommendation_ids) = 'array'", name="ck_baseline_assessments_rec_ids_array"),
    )
    op.create_index("idx_baseline_assessments_child_ts", "baseline_assessments", ["child_id", sa.text("timestamp DESC")], unique=False)

    # 14. assessments
    op.create_table(
        "assessments",
        sa.Column("assessment_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("evaluator_id", sa.Text(), nullable=False),
        sa.Column("evaluator_role", sa.Text(), nullable=False),
        sa.Column("attempt_id", sa.Text(), nullable=True),
        sa.Column("skill", sa.Text(), nullable=False),
        sa.Column("letter_formation_score", sa.SmallInteger(), nullable=True),
        sa.Column("spacing_alignment_score", sa.SmallInteger(), nullable=True),
        sa.Column("readability_clarity_score", sa.SmallInteger(), nullable=True),
        sa.Column("engagement_focus_score", sa.SmallInteger(), nullable=True),
        sa.Column("behavioral_observations", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("intervention_notes", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("assessment_id", name="pk_assessments"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_assessments_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["evaluator_id"], ["users.user_id"], name="fk_assessments_evaluator", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["attempt_id"], ["attempts.attempt_id"], name="fk_assessments_attempt", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(assessment_id) <> ''", name="ck_assessments_id_nonblank"),
        sa.CheckConstraint(
            "evaluator_role IN ('child', 'teacher', 'therapist', 'parent', 'admin')",
            name="ck_assessments_role_valid",
        ),
        sa.CheckConstraint("btrim(skill) <> ''", name="ck_assessments_skill_nonblank"),
        sa.CheckConstraint(
            "letter_formation_score IS NULL OR letter_formation_score BETWEEN 1 AND 5",
            name="ck_assessments_letter_formation_range",
        ),
        sa.CheckConstraint(
            "spacing_alignment_score IS NULL OR spacing_alignment_score BETWEEN 1 AND 5",
            name="ck_assessments_spacing_range",
        ),
        sa.CheckConstraint(
            "readability_clarity_score IS NULL OR readability_clarity_score BETWEEN 1 AND 5",
            name="ck_assessments_readability_range",
        ),
        sa.CheckConstraint(
            "engagement_focus_score IS NULL OR engagement_focus_score BETWEEN 1 AND 5",
            name="ck_assessments_engagement_range",
        ),
    )
    op.create_index("idx_assessments_child_ts", "assessments", ["child_id", sa.text("timestamp DESC")], unique=False)
    op.create_index(
        "idx_assessments_attempt",
        "assessments",
        ["attempt_id"],
        unique=False,
        postgresql_where=sa.text("attempt_id IS NOT NULL"),
    )

    # 15. provisioning_operations
    op.create_table(
        "provisioning_operations",
        sa.Column("operation_id", sa.Text(), nullable=False),
        sa.Column("child_id", sa.Text(), nullable=False),
        sa.Column("learner_login_email", sa.Text(), nullable=False),
        sa.Column("firebase_uid", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("last_completed_step", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("actor_user_id", sa.Text(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("sync_pending_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.PrimaryKeyConstraint("operation_id", name="pk_provisioning_operations"),
        sa.UniqueConstraint("idempotency_key", name="uq_provisioning_operations_idempotency_key"),
        sa.ForeignKeyConstraint(["child_id"], ["child_profiles.child_id"], name="fk_provisioning_ops_child", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.user_id"], name="fk_provisioning_ops_actor", ondelete="RESTRICT"),
        sa.CheckConstraint("btrim(operation_id) <> ''", name="ck_provisioning_ops_id_nonblank"),
        sa.CheckConstraint("btrim(learner_login_email) <> ''", name="ck_provisioning_ops_email_nonblank"),
        sa.CheckConstraint(
            "state IN ("
            "'NOT_PROVISIONED', 'PROVISIONING', 'FIREBASE_USER_CREATED', "
            "'CLAIMS_SYNCED', 'FIRESTORE_SYNCED', 'UID_MAPPING_PENDING', "
            "'PENDING_ACTIVATION', 'ACTIVE', 'FAILED_RETRYABLE', 'SUSPENDED'"
            ")",
            name="ck_provisioning_ops_state_valid",
        ),
        sa.CheckConstraint("attempt_count >= 1", name="ck_provisioning_ops_attempt_count_min"),
    )
    op.create_index("idx_provisioning_ops_child_updated", "provisioning_operations", ["child_id", sa.text("updated_at DESC")], unique=False)

    # 16. audit_logs
    op.create_table(
        "audit_logs",
        sa.Column("audit_id", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("actor_user_id", sa.Text(), nullable=False),
        sa.Column("actor_role", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column(
            "changed_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("assignment_changes", postgresql.JSONB(astext_type=sa.Text(), none_as_null=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("audit_id", name="pk_audit_logs"),
        sa.CheckConstraint("btrim(audit_id) <> ''", name="ck_audit_logs_id_nonblank"),
        sa.CheckConstraint("btrim(actor_user_id) <> ''", name="ck_audit_logs_actor_user_nonblank"),
        sa.CheckConstraint("btrim(actor_role) <> ''", name="ck_audit_logs_actor_role_nonblank"),
        sa.CheckConstraint("btrim(action) <> ''", name="ck_audit_logs_action_nonblank"),
        sa.CheckConstraint("btrim(target_type) <> ''", name="ck_audit_logs_target_type_nonblank"),
        sa.CheckConstraint("btrim(target_id) <> ''", name="ck_audit_logs_target_id_nonblank"),
        sa.CheckConstraint("jsonb_typeof(changed_fields) = 'array'", name="ck_audit_logs_changed_fields_array"),
    )
    op.create_index("idx_audit_logs_target_ts", "audit_logs", ["target_id", sa.text("timestamp DESC")], unique=False)
    op.create_index("idx_audit_logs_action_ts", "audit_logs", ["action", sa.text("timestamp DESC")], unique=False)
    op.execute(AUDIT_LOGS_TRIGGER_UP_SQL)


def downgrade() -> None:
    op.execute(AUDIT_LOGS_TRIGGER_DOWN_SQL)
    op.drop_index("idx_audit_logs_action_ts", table_name="audit_logs")
    op.drop_index("idx_audit_logs_target_ts", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("idx_provisioning_ops_child_updated", table_name="provisioning_operations")
    op.drop_table("provisioning_operations")

    op.drop_index("idx_assessments_attempt", table_name="assessments")
    op.drop_index("idx_assessments_child_ts", table_name="assessments")
    op.drop_table("assessments")

    op.drop_index("idx_baseline_assessments_child_ts", table_name="baseline_assessments")
    op.drop_table("baseline_assessments")

    op.drop_index("idx_attempts_assignment", table_name="attempts")
    op.drop_index("idx_attempts_child_skill_ts", table_name="attempts")
    op.drop_index("idx_attempts_child_ts", table_name="attempts")
    op.drop_index("uq_attempts_session_id", table_name="attempts")
    op.drop_table("attempts")

    op.drop_table("session_processed_events")

    op.drop_index("idx_activity_sessions_assignment", table_name="activity_sessions")
    op.drop_index("idx_activity_sessions_child_status", table_name="activity_sessions")
    op.drop_index("idx_activity_sessions_child_started", table_name="activity_sessions")
    op.drop_index("uq_activity_sessions_idempotency", table_name="activity_sessions")
    op.drop_table("activity_sessions")

    op.execute(ASSIGNMENT_HISTORY_TRIGGER_DOWN_SQL)
    op.drop_index("idx_assignment_history_source_rec", table_name="assignment_history")
    op.drop_index("idx_assignment_history_asgn_ts", table_name="assignment_history")
    op.drop_index("idx_assignment_history_child_ts", table_name="assignment_history")
    op.drop_table("assignment_history")

    op.drop_index("idx_child_assignments_child_status", table_name="child_assignments")
    op.drop_index("uq_child_assignments_active_per_activity", table_name="child_assignments")
    op.drop_table("child_assignments")

    op.drop_index("idx_recommendations_child_act_created", table_name="adaptive_recommendations")
    op.drop_index("idx_recommendations_child_status_created", table_name="adaptive_recommendations")
    op.drop_table("adaptive_recommendations")

    op.drop_index("idx_child_goals_child_status", table_name="child_goals")
    op.drop_table("child_goals")

    op.drop_index("idx_child_support_contexts_category", table_name="child_support_contexts")
    op.drop_table("child_support_contexts")

    op.drop_index("uq_child_profiles_login_email", table_name="child_profiles")
    op.drop_index("idx_child_profiles_parent_active", table_name="child_profiles")
    op.drop_index("idx_child_profiles_therapist_active", table_name="child_profiles")
    op.drop_index("idx_child_profiles_teacher_active", table_name="child_profiles")
    op.drop_index("idx_child_profiles_norm_name_dob", table_name="child_profiles")
    op.drop_table("child_profiles")

    op.drop_index("idx_activities_category_assignable", table_name="activities")
    op.drop_table("activities")

    op.drop_table("firebase_identities")

    op.drop_index("idx_users_role", table_name="users")
    op.drop_index("uq_users_email_lower", table_name="users")
    op.drop_table("users")

    op.execute(APPEND_ONLY_FUNCTION_DOWN_SQL)

