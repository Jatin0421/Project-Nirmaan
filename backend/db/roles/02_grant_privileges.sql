-- ============================================================================
-- NIRMAAN PostgreSQL Least-Privilege Table Grants Template (Phase 5, Step 2B-2)
-- ============================================================================
-- Execute AFTER Alembic migration 0001_initial_nirmaan_schema has been applied
-- by `nirmaan_migrator`.
-- ============================================================================

\set ON_ERROR_STOP on

-- Prevent privilege leakage through PUBLIC or runtime DDL
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC, nirmaan_app, nirmaan_readonly;
REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM PUBLIC, nirmaan_app, nirmaan_readonly;

-- Transfer table ownership to the migrator role so runtime cannot ALTER/DROP objects
-- (Optional when tables were initially created by a bootstrap superuser.)
ALTER TABLE alembic_version OWNER TO nirmaan_migrator;
ALTER TABLE users OWNER TO nirmaan_migrator;
ALTER TABLE firebase_identities OWNER TO nirmaan_migrator;
ALTER TABLE activities OWNER TO nirmaan_migrator;
ALTER TABLE child_profiles OWNER TO nirmaan_migrator;
ALTER TABLE child_support_contexts OWNER TO nirmaan_migrator;
ALTER TABLE child_goals OWNER TO nirmaan_migrator;
ALTER TABLE adaptive_recommendations OWNER TO nirmaan_migrator;
ALTER TABLE child_assignments OWNER TO nirmaan_migrator;
ALTER TABLE assignment_history OWNER TO nirmaan_migrator;
ALTER TABLE activity_sessions OWNER TO nirmaan_migrator;
ALTER TABLE session_processed_events OWNER TO nirmaan_migrator;
ALTER TABLE attempts OWNER TO nirmaan_migrator;
ALTER TABLE baseline_assessments OWNER TO nirmaan_migrator;
ALTER TABLE assessments OWNER TO nirmaan_migrator;
ALTER TABLE provisioning_operations OWNER TO nirmaan_migrator;
ALTER TABLE audit_logs OWNER TO nirmaan_migrator;

-- Append-only ledger tables: INSERT + SELECT only (UPDATE/DELETE also blocked by triggers)
GRANT SELECT, INSERT ON audit_logs, assignment_history TO nirmaan_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs, assignment_history FROM PUBLIC, nirmaan_app, nirmaan_readonly;

-- Longitudinal clinical/session/attempt records: SELECT, INSERT, UPDATE where required (NEVER DELETE/TRUNCATE)
GRANT SELECT, INSERT, UPDATE ON
    users,
    firebase_identities,
    activities,
    child_profiles,
    child_goals,
    adaptive_recommendations,
    child_assignments,
    activity_sessions,
    provisioning_operations
TO nirmaan_app;

-- Immutable event/rubric/attempt tables (only INSERT + SELECT - no UPDATE/DELETE on clinical attempts/baselines)
GRANT SELECT, INSERT ON
    session_processed_events,
    attempts,
    baseline_assessments,
    assessments
TO nirmaan_app;

-- Child support context junction tags (mutable when admin edits support_context list, zero TRUNCATE)
GRANT SELECT, INSERT, DELETE ON child_support_contexts TO nirmaan_app;

-- Alembic version table read-only visibility for startup diagnostics
GRANT SELECT ON alembic_version TO nirmaan_app, nirmaan_readonly;

-- Read-only operational role (strictly SELECT)
GRANT SELECT ON
    users,
    firebase_identities,
    activities,
    child_profiles,
    child_support_contexts,
    child_goals,
    adaptive_recommendations,
    child_assignments,
    assignment_history,
    activity_sessions,
    session_processed_events,
    attempts,
    baseline_assessments,
    assessments,
    provisioning_operations,
    audit_logs
TO nirmaan_readonly;

