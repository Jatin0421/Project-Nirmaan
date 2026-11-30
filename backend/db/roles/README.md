# NIRMAAN PostgreSQL Role Provisioning Templates

These templates prepare least-privilege PostgreSQL role separation for controlled staging and production deployments (Phase 5, Step 2B-2). They have **not** been executed against any live staging or production database in Step 2B-2.

## Roles

1. **`nirmaan_migrator`** (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`):
   - Owns application tables and executes `alembic upgrade` / `alembic downgrade`.
   - Has `USAGE, CREATE ON SCHEMA public`.
2. **`nirmaan_app`** (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`):
   - Used by FastAPI runtime in future Step 2B-3+.
   - Cannot perform DDL (`CREATE`, `ALTER`, `DROP`) or `TRUNCATE`.
   - Cannot `DELETE` historical learner profiles, attempts, assessments, sessions, recommendations, provisioning logs, or `child_assignments` (assignments use soft `status = 'REMOVED'`).
   - Strictly `SELECT, INSERT` only on `audit_logs` and `assignment_history`, reinforced by PostgreSQL triggers (`trg_audit_logs_append_only`, `trg_assignment_history_append_only`).
3. **`nirmaan_readonly`** (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT`):
   - Operational monitoring / read-only diagnostics (`SELECT` only; zero DDL or DML).

## Safe Provisioning Usage (Zero Command-Line Password Exposure)

To protect credentials from process monitoring, task managers, and shell command histories, passwords are **never passed through `psql -v` arguments**.

### Step 1: Provision Roles and Privileges
Execute role and schema privilege provisioning against `nirmaan_staging`:
```bash
psql -h 127.0.0.1 -p 5432 -U postgres -d nirmaan_staging \
  -v target_db="nirmaan_staging" \
  -f backend/db/roles/01_provision_roles.sql
```

### Step 2: Set Role Passwords Interactively
Assign role passwords using interactive, masked terminal prompts:
```bash
psql -h 127.0.0.1 -p 5432 -U postgres -d nirmaan_staging -c "\password nirmaan_migrator"
psql -h 127.0.0.1 -p 5432 -U postgres -d nirmaan_staging -c "\password nirmaan_app"
psql -h 127.0.0.1 -p 5432 -U postgres -d nirmaan_staging -c "\password nirmaan_readonly"
```

### Step 3: Run Alembic Migrations
Run schema migration under `nirmaan_migrator`:
```bash
python -m alembic -c backend/alembic.ini upgrade head
```

### Step 4: Grant Least-Privilege Table Permissions
Apply runtime privileges and verify table ownership:
```bash
psql -h 127.0.0.1 -p 5432 -U postgres -d nirmaan_staging -f backend/db/roles/02_grant_privileges.sql
```


