-- ============================================================================
-- NIRMAAN PostgreSQL Role Provisioning (Phase 2B.8.1B.1.6 Hardened)
-- ============================================================================
-- SECURE ROLE PROVISIONING:
-- 1. Creates roles idempotently with least privilege (NOSUPERUSER, NOCREATEDB, NOCREATEROLE).
-- 2. Configures database and schema privileges.
-- 3. DOES NOT accept or embed passwords in SQL variables or CLI arguments.
--
-- Password Assignment:
-- After executing this script, set passwords interactively via psql:
--   \password nirmaan_migrator
--   \password nirmaan_app
--   \password nirmaan_readonly
-- Or manage credentials securely via local %APPDATA%\postgresql\pgpass.conf
--
-- Usage:
--   psql -h 127.0.0.1 -p 5432 -U postgres -d nirmaan_staging \
--        -v ON_ERROR_STOP=1 \
--        -v target_db="nirmaan_staging" \
--        -f backend/db/roles/01_provision_roles.sql
-- ============================================================================

\set ON_ERROR_STOP on

-- Ensure public schema does not leak default privileges
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- 1. Schema migration role (runs Alembic upgrade/downgrade ONLY; no SUPERUSER)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nirmaan_migrator') THEN
        CREATE ROLE nirmaan_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

-- 2. Application runtime role (least-privilege DML; zero DDL, zero history DELETE/TRUNCATE)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nirmaan_app') THEN
        CREATE ROLE nirmaan_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

-- 3. Read-only operational role (diagnostics/monitoring/read replicas; zero write/DDL)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nirmaan_readonly') THEN
        CREATE ROLE nirmaan_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

-- Configure database connection rights
GRANT CONNECT ON DATABASE :"target_db" TO nirmaan_migrator, nirmaan_app, nirmaan_readonly;

-- Configure schema creation/usage rights
GRANT USAGE, CREATE ON SCHEMA public TO nirmaan_migrator;
GRANT USAGE ON SCHEMA public TO nirmaan_app, nirmaan_readonly;
REVOKE CREATE ON SCHEMA public FROM nirmaan_app, nirmaan_readonly;

-- 4. Interactive Password Assignment
-- Passwords must NOT be passed through visible CLI variables in interactive staging.
-- To assign role passwords interactively in psql without exposing them on the command line:
--   \password nirmaan_migrator
--   \password nirmaan_app
--   \password nirmaan_readonly
-- (Automated Secret Manager pipeline template references: :'migrator_password', :'app_password', :'readonly_password')



