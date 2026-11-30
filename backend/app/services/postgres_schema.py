"""
Authoritative PostgreSQL SQLAlchemy 2.0 Core Schema — Project Nirmaan (Phase 5, Step 2B-2)

Defines the 16 relational tables validated in Phase 5 Step 2A.2 using SQLAlchemy 2.0
Core metadata strictly (no ORM models or lazy-loading relationships).
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    TIMESTAMP,
    text,
)
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB

# Static application config note: content_banks remains Python configuration, not a database table.
APPROVED_TABLE_NAMES = (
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

APPEND_ONLY_FUNCTION_NAME = "nirmaan_prevent_row_mutation"

APPEND_ONLY_FUNCTION_UP_SQL = """
CREATE OR REPLACE FUNCTION nirmaan_prevent_row_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION '% is append-only; UPDATE and DELETE are forbidden.', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql
""".strip()

APPEND_ONLY_FUNCTION_DOWN_SQL = "DROP FUNCTION IF EXISTS nirmaan_prevent_row_mutation()"

ASSIGNMENT_HISTORY_TRIGGER_UP_SQL = """
CREATE TRIGGER trg_assignment_history_append_only
    BEFORE UPDATE OR DELETE ON assignment_history
    FOR EACH ROW EXECUTE FUNCTION nirmaan_prevent_row_mutation()
""".strip()

ASSIGNMENT_HISTORY_TRIGGER_DOWN_SQL = (
    "DROP TRIGGER IF EXISTS trg_assignment_history_append_only ON assignment_history"
)

AUDIT_LOGS_TRIGGER_UP_SQL = """
CREATE TRIGGER trg_audit_logs_append_only
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION nirmaan_prevent_row_mutation()
""".strip()

AUDIT_LOGS_TRIGGER_DOWN_SQL = (
    "DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs"
)

metadata = MetaData()

# 1. Users (seed users, approved registered users, and legacy child identity rows)
users_table = Table(
    "users",
    metadata,
    Column("user_id", Text, primary_key=True),
    Column("full_name", Text, nullable=False),
    Column("email", Text, nullable=True),
    Column("role", Text, nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(user_id) <> ''", name="ck_users_user_id_nonblank"),
    CheckConstraint("btrim(full_name) <> ''", name="ck_users_full_name_nonblank"),
    CheckConstraint(
        "role IN ('child', 'teacher', 'therapist', 'parent', 'admin')",
        name="ck_users_role_valid",
    ),
    CheckConstraint(
        "role = 'child' OR (email IS NOT NULL AND btrim(email) <> '')",
        name="chk_users_nonchild_email_required",
    ),
    Index(
        "uq_users_email_lower",
        text("LOWER(btrim(email))"),
        unique=True,
        postgresql_where=text("email IS NOT NULL AND btrim(email) <> ''"),
    ),
    Index("idx_users_role", "role"),
)

# 2. Firebase Identity Bindings (strict 1:1 firebase_uid <-> nirmaan_user_id)
firebase_identities_table = Table(
    "firebase_identities",
    metadata,
    Column("firebase_uid", Text, primary_key=True),
    Column(
        "nirmaan_user_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", onupdate="CASCADE", name="fk_firebase_identities_user"),
        nullable=False,
        unique=True,
    ),
    Column("linked_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(firebase_uid) <> ''", name="ck_firebase_identities_uid_nonblank"),
)

# 3. Activity Catalog (FK target; content_banks remains static application config)
activities_table = Table(
    "activities",
    metadata,
    Column("activity_id", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=text("''")),
    Column("levels", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("sub_levels", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("theme", Text, nullable=True),
    Column("supported_disabilities", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("is_assignable", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("btrim(activity_id) <> ''", name="ck_activities_activity_id_nonblank"),
    CheckConstraint("btrim(title) <> ''", name="ck_activities_title_nonblank"),
    CheckConstraint(
        "category IN ('mathematics', 'literacy', 'motor_control', 'visual_motor', 'memory', 'puzzles')",
        name="ck_activities_category_valid",
    ),
    CheckConstraint("jsonb_typeof(levels) = 'array'", name="ck_activities_levels_array"),
    CheckConstraint("jsonb_typeof(sub_levels) = 'array'", name="ck_activities_sub_levels_array"),
    CheckConstraint(
        "jsonb_typeof(supported_disabilities) = 'array'",
        name="ck_activities_supported_disabilities_array",
    ),
    Index("idx_activities_category_assignable", "category", "is_assignable"),
)

# 4. Child Profiles (preserves all 17 permanent Child IDs and legacy duplicate clusters)
child_profiles_table = Table(
    "child_profiles",
    metadata,
    Column(
        "child_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", onupdate="CASCADE", name="fk_child_profiles_child_user"),
        primary_key=True,
    ),
    Column("name", Text, nullable=False),
    Column("age", SmallInteger, nullable=False),
    Column("dob", Date, nullable=True),
    Column("strengths", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("difficulties", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("interests", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column(
        "teacher_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_teacher"),
        nullable=True,
    ),
    Column(
        "therapist_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_therapist"),
        nullable=True,
    ),
    Column(
        "parent_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_parent"),
        nullable=True,
    ),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("guardian_contact", Text, nullable=True),
    Column("initial_observations", Text, nullable=True),
    Column("baseline_status", Text, nullable=False, server_default=text("'PENDING'")),
    Column(
        "created_by",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_created_by"),
        nullable=True,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=True),
    Column(
        "updated_by",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_updated_by"),
        nullable=True,
    ),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=True),
    Column(
        "deactivated_by",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_deactivated_by"),
        nullable=True,
    ),
    Column("deactivated_at", TIMESTAMP(timezone=True), nullable=True),
    Column(
        "auth_provisioning_state",
        Text,
        nullable=False,
        server_default=text("'NOT_PROVISIONED'"),
    ),
    Column("learner_login_email", Text, nullable=True),
    Column("guardian_notification_email", Text, nullable=True),
    Column("auth_suspended", Boolean, nullable=False, server_default=text("false")),
    Column("auth_suspended_at", TIMESTAMP(timezone=True), nullable=True),
    Column(
        "auth_suspended_by",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_profiles_auth_suspended_by"),
        nullable=True,
    ),
    Column("auth_sync_pending_reason", Text, nullable=True),
    CheckConstraint("btrim(name) <> ''", name="ck_child_profiles_name_nonblank"),
    CheckConstraint("age >= 0", name="ck_child_profiles_age_nonnegative"),
    CheckConstraint("jsonb_typeof(strengths) = 'array'", name="ck_child_profiles_strengths_array"),
    CheckConstraint("jsonb_typeof(difficulties) = 'array'", name="ck_child_profiles_difficulties_array"),
    CheckConstraint("jsonb_typeof(interests) = 'array'", name="ck_child_profiles_interests_array"),
    CheckConstraint(
        "baseline_status IN ('PENDING', 'COMPLETED')",
        name="ck_child_profiles_baseline_status_valid",
    ),
    CheckConstraint(
        "auth_provisioning_state IN ("
        "'NOT_PROVISIONED', 'PROVISIONING', 'FIREBASE_USER_CREATED', "
        "'CLAIMS_SYNCED', 'FIRESTORE_SYNCED', 'UID_MAPPING_PENDING', "
        "'PENDING_ACTIVATION', 'ACTIVE', 'FAILED_RETRYABLE', 'SUSPENDED'"
        ")",
        name="ck_child_profiles_auth_state_valid",
    ),
    Index("idx_child_profiles_norm_name_dob", text("LOWER(btrim(name))"), "dob"),
    Index("idx_child_profiles_teacher_active", "teacher_id", "is_active"),
    Index("idx_child_profiles_therapist_active", "therapist_id", "is_active"),
    Index("idx_child_profiles_parent_active", "parent_id", "is_active"),
    Index(
        "uq_child_profiles_login_email",
        text("LOWER(btrim(learner_login_email))"),
        unique=True,
        postgresql_where=text("learner_login_email IS NOT NULL AND btrim(learner_login_email) <> ''"),
    ),
)

# 5. Child Support Contexts
child_support_contexts_table = Table(
    "child_support_contexts",
    metadata,
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_child_support_contexts_child"),
        nullable=False,
    ),
    Column("category", Text, nullable=False),
    PrimaryKeyConstraint("child_id", "category", name="pk_child_support_contexts"),
    CheckConstraint(
        "category IN ("
        "'Autism Spectrum Disorder', 'ADHD', 'Down Syndrome', "
        "'Dyslexia', 'Dysgraphia', 'Dyscalculia', 'Amblyopia / Visual-Motor'"
        ")",
        name="ck_child_support_contexts_category_valid",
    ),
    Index("idx_child_support_contexts_category", "category"),
)

# 6. Child Goals
child_goals_table = Table(
    "child_goals",
    metadata,
    Column("goal_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_child_goals_child"),
        nullable=False,
    ),
    Column("title", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("target_date", Date, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'IN_PROGRESS'")),
    CheckConstraint("btrim(goal_id) <> ''", name="ck_child_goals_goal_id_nonblank"),
    CheckConstraint("length(btrim(title)) >= 2", name="ck_child_goals_title_minlen"),
    CheckConstraint(
        "category IN ('mathematics', 'literacy', 'motor_control', 'visual_motor', 'memory', 'puzzles')",
        name="ck_child_goals_category_valid",
    ),
    CheckConstraint(
        "status IN ('IN_PROGRESS', 'ACHIEVED', 'ON_HOLD')",
        name="ck_child_goals_status_valid",
    ),
    Index("idx_child_goals_child_status", "child_id", "status"),
)

# 7. Adaptive Recommendations
adaptive_recommendations_table = Table(
    "adaptive_recommendations",
    metadata,
    Column("recommendation_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_adaptive_recommendations_child"),
        nullable=False,
    ),
    Column(
        "activity_id",
        Text,
        ForeignKey("activities.activity_id", ondelete="RESTRICT", name="fk_adaptive_recommendations_activity"),
        nullable=False,
    ),
    Column("skill", Text, nullable=False),
    Column("current_level", Text, nullable=False),
    Column("current_sub_level", Text, nullable=True),
    Column("recommended_action", Text, nullable=False),
    Column("target_level", Text, nullable=False),
    Column("target_sub_level", Text, nullable=True),
    Column("reason", Text, nullable=False),
    Column("metrics_summary", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("status", Text, nullable=False, server_default=text("'PENDING_REVIEW'")),
    Column(
        "reviewed_by",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_adaptive_recommendations_reviewed_by"),
        nullable=True,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("reviewed_at", TIMESTAMP(timezone=True), nullable=True),
    CheckConstraint("btrim(recommendation_id) <> ''", name="ck_adaptive_recs_id_nonblank"),
    CheckConstraint("btrim(skill) <> ''", name="ck_adaptive_recs_skill_nonblank"),
    CheckConstraint("btrim(current_level) <> ''", name="ck_adaptive_recs_current_level_nonblank"),
    CheckConstraint(
        "recommended_action IN ('ADVANCE_LEVEL', 'MAINTAIN_LEVEL', 'BRANCH_SUBLEVEL_EASIER')",
        name="ck_adaptive_recs_recommended_action_valid",
    ),
    CheckConstraint("btrim(target_level) <> ''", name="ck_adaptive_recs_target_level_nonblank"),
    CheckConstraint(
        "jsonb_typeof(metrics_summary) = 'object'",
        name="ck_adaptive_recs_metrics_summary_object",
    ),
    CheckConstraint(
        "status IN ('PENDING_REVIEW', 'APPROVED', 'MODIFIED', 'REJECTED')",
        name="ck_adaptive_recs_status_valid",
    ),
    Index("idx_recommendations_child_status_created", "child_id", "status", text("created_at DESC")),
    Index("idx_recommendations_child_act_created", "child_id", "activity_id", text("created_at DESC")),
)

# 8. Child Assignments (soft-'REMOVED' preserves historical FKs while allowing re-creation)
child_assignments_table = Table(
    "child_assignments",
    metadata,
    Column("assignment_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_child_assignments_child"),
        nullable=False,
    ),
    Column(
        "activity_id",
        Text,
        ForeignKey("activities.activity_id", ondelete="RESTRICT", name="fk_child_assignments_activity"),
        nullable=False,
    ),
    Column("level", Text, nullable=False, server_default=text("'Level 1'")),
    Column("sub_level", Text, nullable=True),
    Column(
        "goal_id",
        Text,
        ForeignKey("child_goals.goal_id", ondelete="SET NULL", name="fk_child_assignments_goal"),
        nullable=True,
    ),
    Column("due_date", Date, nullable=True),
    Column(
        "assigned_by",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_child_assignments_assigned_by"),
        nullable=True,
    ),
    Column("assigned_by_role", Text, nullable=True),
    Column("status", Text, nullable=False, server_default=text("'ACTIVE'")),
    Column("source", Text, nullable=False, server_default=text("'MANUAL'")),
    Column(
        "source_recommendation_id",
        Text,
        ForeignKey(
            "adaptive_recommendations.recommendation_id",
            ondelete="SET NULL",
            name="fk_child_assignments_source_rec",
        ),
        nullable=True,
    ),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(assignment_id) <> ''", name="ck_child_assignments_id_nonblank"),
    CheckConstraint("level IN ('Level 1', 'Level 2', 'Level 3')", name="ck_child_assignments_level_valid"),
    CheckConstraint(
        "status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'REMOVED')",
        name="ck_child_assignments_status_valid",
    ),
    CheckConstraint(
        "source IN ('MANUAL', 'ADAPTIVE_APPROVED', 'LEGACY')",
        name="ck_child_assignments_source_valid",
    ),
    Index(
        "uq_child_assignments_active_per_activity",
        "child_id",
        "activity_id",
        unique=True,
        postgresql_where=text("status <> 'REMOVED'"),
    ),
    Index("idx_child_assignments_child_status", "child_id", "status"),
)

# 9. Assignment History (exact 15 verified columns; append-only trigger enforced)
assignment_history_table = Table(
    "assignment_history",
    metadata,
    Column("history_id", Text, primary_key=True),
    Column(
        "assignment_id",
        Text,
        ForeignKey("child_assignments.assignment_id", ondelete="RESTRICT", name="fk_assignment_history_assignment"),
        nullable=False,
    ),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_assignment_history_child"),
        nullable=False,
    ),
    Column(
        "activity_id",
        Text,
        ForeignKey("activities.activity_id", ondelete="RESTRICT", name="fk_assignment_history_activity"),
        nullable=False,
    ),
    Column("event_type", Text, nullable=False),
    Column("previous_level", Text, nullable=True),
    Column("previous_sub_level", Text, nullable=True),
    Column("previous_status", Text, nullable=True),
    Column("new_level", Text, nullable=True),
    Column("new_sub_level", Text, nullable=True),
    Column("new_status", Text, nullable=False),
    Column(
        "source_recommendation_id",
        Text,
        ForeignKey(
            "adaptive_recommendations.recommendation_id",
            ondelete="SET NULL",
            name="fk_assignment_history_source_rec",
        ),
        nullable=True,
    ),
    Column("actor_user_id", Text, nullable=False),
    Column("actor_role", Text, nullable=False),
    Column("timestamp", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(history_id) <> ''", name="ck_assignment_history_id_nonblank"),
    CheckConstraint(
        "event_type IN ('CREATED', 'UPDATED', 'RECOMMENDATION_SYNCED', 'REMOVED')",
        name="ck_assignment_history_event_type_valid",
    ),
    CheckConstraint(
        "new_status IN ('ACTIVE', 'PAUSED', 'COMPLETED', 'REMOVED')",
        name="ck_assignment_history_new_status_valid",
    ),
    Index("idx_assignment_history_child_ts", "child_id", text("timestamp DESC")),
    Index("idx_assignment_history_asgn_ts", "assignment_id", text("timestamp ASC")),
    Index(
        "idx_assignment_history_source_rec",
        "source_recommendation_id",
        postgresql_where=text("source_recommendation_id IS NOT NULL"),
    ),
)

# 10. Activity Sessions (no circular attempt_id FK; no duplicate processed_event_ids column)
activity_sessions_table = Table(
    "activity_sessions",
    metadata,
    Column("session_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_activity_sessions_child"),
        nullable=False,
    ),
    Column(
        "assignment_id",
        Text,
        ForeignKey("child_assignments.assignment_id", ondelete="RESTRICT", name="fk_activity_sessions_assignment"),
        nullable=True,
    ),
    Column(
        "activity_id",
        Text,
        ForeignKey("activities.activity_id", ondelete="RESTRICT", name="fk_activity_sessions_activity"),
        nullable=False,
    ),
    Column("level", Text, nullable=False, server_default=text("'Level 1'")),
    Column("sub_level", Text, nullable=True),
    Column("status", Text, nullable=False, server_default=text("'STARTED'")),
    Column("started_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("last_activity_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("last_heartbeat_at", TIMESTAMP(timezone=True), nullable=True),
    Column("completed_at", TIMESTAMP(timezone=True), nullable=True),
    Column("duration_seconds", DOUBLE_PRECISION, nullable=False, server_default=text("0.0")),
    Column("elapsed_seconds", DOUBLE_PRECISION, nullable=False, server_default=text("0.0")),
    Column("steps_total", Integer, nullable=False, server_default=text("0")),
    Column("steps_completed", Integer, nullable=False, server_default=text("0")),
    Column("completion_percentage", DOUBLE_PRECISION, nullable=False, server_default=text("0.0")),
    Column("items_attempted", Integer, nullable=False, server_default=text("0")),
    Column("items_correct", Integer, nullable=False, server_default=text("0")),
    Column("items_incorrect", Integer, nullable=False, server_default=text("0")),
    Column("retry_count", Integer, nullable=False, server_default=text("0")),
    Column("score", DOUBLE_PRECISION, nullable=True),
    Column("max_score", DOUBLE_PRECISION, nullable=True),
    Column("accuracy", DOUBLE_PRECISION, nullable=True),
    Column("error_patterns", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("interruption_reason", Text, nullable=True),
    Column(
        "recommendation_id",
        Text,
        ForeignKey(
            "adaptive_recommendations.recommendation_id",
            ondelete="RESTRICT",
            name="fk_activity_sessions_recommendation",
        ),
        nullable=True,
    ),
    Column("activity_metrics", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("idempotency_key", Text, nullable=True),
    CheckConstraint("btrim(session_id) <> ''", name="ck_activity_sessions_id_nonblank"),
    CheckConstraint(
        "status IN ('STARTED', 'IN_PROGRESS', 'COMPLETED', 'ABANDONED', 'INTERRUPTED')",
        name="ck_activity_sessions_status_valid",
    ),
    CheckConstraint("duration_seconds >= 0.0", name="ck_activity_sessions_duration_nonneg"),
    CheckConstraint("elapsed_seconds >= 0.0", name="ck_activity_sessions_elapsed_nonneg"),
    CheckConstraint("steps_total >= 0", name="ck_activity_sessions_steps_total_nonneg"),
    CheckConstraint("steps_completed >= 0", name="ck_activity_sessions_steps_completed_nonneg"),
    CheckConstraint(
        "completion_percentage >= 0.0 AND completion_percentage <= 100.0",
        name="ck_activity_sessions_completion_pct_range",
    ),
    CheckConstraint("items_attempted >= 0", name="ck_activity_sessions_items_attempted_nonneg"),
    CheckConstraint("items_correct >= 0", name="ck_activity_sessions_items_correct_nonneg"),
    CheckConstraint("items_incorrect >= 0", name="ck_activity_sessions_items_incorrect_nonneg"),
    CheckConstraint("retry_count >= 0", name="ck_activity_sessions_retry_nonneg"),
    CheckConstraint("score IS NULL OR score >= 0.0", name="ck_activity_sessions_score_nonneg"),
    CheckConstraint("max_score IS NULL OR max_score >= 0.0", name="ck_activity_sessions_max_score_nonneg"),
    CheckConstraint(
        "accuracy IS NULL OR (accuracy >= 0.0 AND accuracy <= 1.0)",
        name="ck_activity_sessions_accuracy_range",
    ),
    CheckConstraint("jsonb_typeof(error_patterns) = 'array'", name="ck_activity_sessions_error_patterns_array"),
    CheckConstraint("jsonb_typeof(activity_metrics) = 'object'", name="ck_activity_sessions_metrics_object"),
    CheckConstraint("steps_total = 0 OR steps_completed <= steps_total", name="chk_session_steps"),
    CheckConstraint("items_correct + items_incorrect <= items_attempted", name="chk_session_items"),
    CheckConstraint("max_score IS NULL OR score IS NULL OR score <= max_score", name="chk_session_score_cap"),
    CheckConstraint(
        "last_activity_at + INTERVAL '5 milliseconds' >= started_at "
        "AND (completed_at IS NULL OR completed_at + INTERVAL '5 milliseconds' >= started_at) "
        "AND (last_heartbeat_at IS NULL OR last_heartbeat_at + INTERVAL '5 milliseconds' >= started_at) "
        "AND updated_at + INTERVAL '5 milliseconds' >= created_at",
        name="chk_session_times",
    ),
    Index(
        "uq_activity_sessions_idempotency",
        "idempotency_key",
        unique=True,
        postgresql_where=text("idempotency_key IS NOT NULL"),
    ),
    Index("idx_activity_sessions_child_started", "child_id", text("started_at DESC")),
    Index("idx_activity_sessions_child_status", "child_id", "status"),
    Index(
        "idx_activity_sessions_assignment",
        "assignment_id",
        postgresql_where=text("assignment_id IS NOT NULL"),
    ),
)

# 11. Session Processed Events (authoritative deduplication table)
session_processed_events_table = Table(
    "session_processed_events",
    metadata,
    Column(
        "session_id",
        Text,
        ForeignKey("activity_sessions.session_id", ondelete="RESTRICT", name="fk_session_processed_events_session"),
        nullable=False,
    ),
    Column("event_id", Text, nullable=False),
    Column("processed_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    PrimaryKeyConstraint("session_id", "event_id", name="pk_session_processed_events"),
    CheckConstraint("btrim(event_id) <> ''", name="ck_session_processed_events_event_nonblank"),
)

# 12. Attempts (canonical 0..1 FK to activity_sessions via attempts.session_id; no phantom score column)
attempts_table = Table(
    "attempts",
    metadata,
    Column("attempt_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_attempts_child"),
        nullable=False,
    ),
    Column(
        "activity_id",
        Text,
        ForeignKey("activities.activity_id", ondelete="RESTRICT", name="fk_attempts_activity"),
        nullable=False,
    ),
    Column("skill", Text, nullable=False),
    Column("level", Text, nullable=False),
    Column("sub_level", Text, nullable=True),
    Column("accuracy", DOUBLE_PRECISION, nullable=False),
    Column("time_spent_seconds", DOUBLE_PRECISION, nullable=False),
    Column("attempts_count", Integer, nullable=False, server_default=text("1")),
    Column("error_patterns", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("path_points", JSONB(none_as_null=True), nullable=True),
    Column("notes", Text, nullable=True),
    Column("path_accuracy", DOUBLE_PRECISION, nullable=True),
    Column("deviation_score", DOUBLE_PRECISION, nullable=True),
    Column("timestamp", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column(
        "session_id",
        Text,
        ForeignKey("activity_sessions.session_id", ondelete="RESTRICT", name="fk_attempts_session"),
        nullable=True,
    ),
    Column(
        "assignment_id",
        Text,
        ForeignKey("child_assignments.assignment_id", ondelete="RESTRICT", name="fk_attempts_assignment"),
        nullable=True,
    ),
    CheckConstraint("btrim(attempt_id) <> ''", name="ck_attempts_id_nonblank"),
    CheckConstraint("btrim(skill) <> ''", name="ck_attempts_skill_nonblank"),
    CheckConstraint("btrim(level) <> ''", name="ck_attempts_level_nonblank"),
    CheckConstraint("accuracy >= 0.0 AND accuracy <= 1.0", name="ck_attempts_accuracy_range"),
    CheckConstraint("time_spent_seconds >= 0.0", name="ck_attempts_time_nonneg"),
    CheckConstraint("attempts_count >= 1", name="ck_attempts_count_min"),
    CheckConstraint("jsonb_typeof(error_patterns) = 'array'", name="ck_attempts_error_patterns_array"),
    CheckConstraint(
        "path_points IS NULL OR jsonb_typeof(path_points) = 'array'",
        name="ck_attempts_path_points_array",
    ),
    CheckConstraint(
        "path_accuracy IS NULL OR (path_accuracy >= 0.0 AND path_accuracy <= 1.0)",
        name="ck_attempts_path_accuracy_range",
    ),
    CheckConstraint(
        "deviation_score IS NULL OR deviation_score >= 0.0",
        name="ck_attempts_deviation_nonneg",
    ),
    Index(
        "uq_attempts_session_id",
        "session_id",
        unique=True,
        postgresql_where=text("session_id IS NOT NULL"),
    ),
    Index("idx_attempts_child_ts", "child_id", text("timestamp DESC")),
    Index("idx_attempts_child_skill_ts", "child_id", "skill", text("timestamp DESC")),
    Index(
        "idx_attempts_assignment",
        "assignment_id",
        postgresql_where=text("assignment_id IS NOT NULL"),
    ),
)

# 13. Baseline Assessments (preserves assessment_id PK and recommendation_ids JSONB snapshot)
baseline_assessments_table = Table(
    "baseline_assessments",
    metadata,
    Column("assessment_id", Text, primary_key=True),
    Column("status", Text, nullable=False, server_default=text("'success'")),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_baseline_assessments_child"),
        nullable=False,
    ),
    Column(
        "evaluator_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_baseline_assessments_evaluator"),
        nullable=False,
    ),
    Column("evaluator_role", Text, nullable=False),
    Column("math_score", SmallInteger, nullable=False),
    Column("literacy_score", SmallInteger, nullable=False),
    Column("motor_score", SmallInteger, nullable=False),
    Column("visual_motor_score", SmallInteger, nullable=False),
    Column("strengths", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("difficulties", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("recommendation_ids", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("observations", Text, nullable=False, server_default=text("''")),
    Column("timestamp", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(assessment_id) <> ''", name="ck_baseline_assessments_id_nonblank"),
    CheckConstraint(
        "evaluator_role IN ('child', 'teacher', 'therapist', 'parent', 'admin')",
        name="ck_baseline_assessments_role_valid",
    ),
    CheckConstraint("math_score BETWEEN 1 AND 5", name="ck_baseline_assessments_math_range"),
    CheckConstraint("literacy_score BETWEEN 1 AND 5", name="ck_baseline_assessments_literacy_range"),
    CheckConstraint("motor_score BETWEEN 1 AND 5", name="ck_baseline_assessments_motor_range"),
    CheckConstraint("visual_motor_score BETWEEN 1 AND 5", name="ck_baseline_assessments_visual_range"),
    CheckConstraint("jsonb_typeof(strengths) = 'array'", name="ck_baseline_assessments_strengths_array"),
    CheckConstraint("jsonb_typeof(difficulties) = 'array'", name="ck_baseline_assessments_difficulties_array"),
    CheckConstraint("jsonb_typeof(recommendation_ids) = 'array'", name="ck_baseline_assessments_rec_ids_array"),
    Index("idx_baseline_assessments_child_ts", "child_id", text("timestamp DESC")),
)

# 14. Qualitative Professional Assessments
assessments_table = Table(
    "assessments",
    metadata,
    Column("assessment_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_assessments_child"),
        nullable=False,
    ),
    Column(
        "evaluator_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_assessments_evaluator"),
        nullable=False,
    ),
    Column("evaluator_role", Text, nullable=False),
    Column(
        "attempt_id",
        Text,
        ForeignKey("attempts.attempt_id", ondelete="RESTRICT", name="fk_assessments_attempt"),
        nullable=True,
    ),
    Column("skill", Text, nullable=False),
    Column("letter_formation_score", SmallInteger, nullable=True),
    Column("spacing_alignment_score", SmallInteger, nullable=True),
    Column("readability_clarity_score", SmallInteger, nullable=True),
    Column("engagement_focus_score", SmallInteger, nullable=True),
    Column("behavioral_observations", Text, nullable=False, server_default=text("''")),
    Column("intervention_notes", Text, nullable=False, server_default=text("''")),
    Column("timestamp", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(assessment_id) <> ''", name="ck_assessments_id_nonblank"),
    CheckConstraint(
        "evaluator_role IN ('child', 'teacher', 'therapist', 'parent', 'admin')",
        name="ck_assessments_role_valid",
    ),
    CheckConstraint("btrim(skill) <> ''", name="ck_assessments_skill_nonblank"),
    CheckConstraint(
        "letter_formation_score IS NULL OR letter_formation_score BETWEEN 1 AND 5",
        name="ck_assessments_letter_formation_range",
    ),
    CheckConstraint(
        "spacing_alignment_score IS NULL OR spacing_alignment_score BETWEEN 1 AND 5",
        name="ck_assessments_spacing_range",
    ),
    CheckConstraint(
        "readability_clarity_score IS NULL OR readability_clarity_score BETWEEN 1 AND 5",
        name="ck_assessments_readability_range",
    ),
    CheckConstraint(
        "engagement_focus_score IS NULL OR engagement_focus_score BETWEEN 1 AND 5",
        name="ck_assessments_engagement_range",
    ),
    Index("idx_assessments_child_ts", "child_id", text("timestamp DESC")),
    Index(
        "idx_assessments_attempt",
        "attempt_id",
        postgresql_where=text("attempt_id IS NOT NULL"),
    ),
)

# 15. Provisioning Operations Journal
provisioning_operations_table = Table(
    "provisioning_operations",
    metadata,
    Column("operation_id", Text, primary_key=True),
    Column(
        "child_id",
        Text,
        ForeignKey("child_profiles.child_id", ondelete="RESTRICT", name="fk_provisioning_ops_child"),
        nullable=False,
    ),
    Column("learner_login_email", Text, nullable=False),
    Column("firebase_uid", Text, nullable=True),
    Column("state", Text, nullable=False),
    Column("last_completed_step", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False, unique=True),
    Column(
        "actor_user_id",
        Text,
        ForeignKey("users.user_id", ondelete="RESTRICT", name="fk_provisioning_ops_actor"),
        nullable=False,
    ),
    Column("attempt_count", Integer, nullable=False, server_default=text("1")),
    Column("last_error_code", Text, nullable=True),
    Column("sync_pending_reason", Text, nullable=True),
    Column("created_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("updated_at", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    CheckConstraint("btrim(operation_id) <> ''", name="ck_provisioning_ops_id_nonblank"),
    CheckConstraint("btrim(learner_login_email) <> ''", name="ck_provisioning_ops_email_nonblank"),
    CheckConstraint(
        "state IN ("
        "'NOT_PROVISIONED', 'PROVISIONING', 'FIREBASE_USER_CREATED', "
        "'CLAIMS_SYNCED', 'FIRESTORE_SYNCED', 'UID_MAPPING_PENDING', "
        "'PENDING_ACTIVATION', 'ACTIVE', 'FAILED_RETRYABLE', 'SUSPENDED'"
        ")",
        name="ck_provisioning_ops_state_valid",
    ),
    CheckConstraint("attempt_count >= 1", name="ck_provisioning_ops_attempt_count_min"),
    Index("idx_provisioning_ops_child_updated", "child_id", text("updated_at DESC")),
)

# 16. Audit Logs (append-only privacy-safe operational ledger; zero cascade FKs)
audit_logs_table = Table(
    "audit_logs",
    metadata,
    Column("audit_id", Text, primary_key=True),
    Column("timestamp", TIMESTAMP(timezone=True), nullable=False, server_default=text("NOW()")),
    Column("actor_user_id", Text, nullable=False),
    Column("actor_role", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("target_type", Text, nullable=False),
    Column("target_id", Text, nullable=False),
    Column("changed_fields", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("assignment_changes", JSONB(none_as_null=True), nullable=True),
    Column("reason", Text, nullable=True),
    CheckConstraint("btrim(audit_id) <> ''", name="ck_audit_logs_id_nonblank"),
    CheckConstraint("btrim(actor_user_id) <> ''", name="ck_audit_logs_actor_user_nonblank"),
    CheckConstraint("btrim(actor_role) <> ''", name="ck_audit_logs_actor_role_nonblank"),
    CheckConstraint("btrim(action) <> ''", name="ck_audit_logs_action_nonblank"),
    CheckConstraint("btrim(target_type) <> ''", name="ck_audit_logs_target_type_nonblank"),
    CheckConstraint("btrim(target_id) <> ''", name="ck_audit_logs_target_id_nonblank"),
    CheckConstraint("jsonb_typeof(changed_fields) = 'array'", name="ck_audit_logs_changed_fields_array"),
    Index("idx_audit_logs_target_ts", "target_id", text("timestamp DESC")),
    Index("idx_audit_logs_action_ts", "action", text("timestamp DESC")),
)
