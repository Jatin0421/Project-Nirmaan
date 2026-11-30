# NIRMAAN — Backup, Restoration & Data-Integrity Incident Runbook

**Applies to:** Single-process JSON persistence (`backend/app/data/nirmaan_store.json`, `backend/app/data/firebase_uid_map.json`) in Development/Pilot mode, plus transition rules toward PostgreSQL backups.

---

## 1. Authoritative Files & Backup Pair Rule

NIRMAAN's local/development persistence relies on **two coupled JSON files** that MUST ALWAYS be backed up and restored **together as a matched snapshot**:
1. `backend/app/data/nirmaan_store.json` — Users, learner profiles (`children`), goals, active assignments, `assignment_history`, `attempts`, `activity_sessions`, `recommendations`, `assessments`, `baseline_assessments`, `provisioning_ops`, and `audit_logs`.
2. `backend/app/data/firebase_uid_map.json` — Immutable 1:1 mappings from Firebase Authentication UIDs to permanent `nirmaan_user_id` / `child_id` identifiers.

Restoring one file without the matching counterpart creates orphaned UID bindings or broken child/staff logins.

---

## 2. Creating a Verified Backup (Windows PowerShell)

**Precondition:** Stop active writes (stop FastAPI server / `start_nirmaan.bat`) so the snapshot represents a quiescent, consistent checkpoint.

```powershell
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BackupDir = "backups\nirmaan_$Stamp"
New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

Copy-Item "backend\app\data\nirmaan_store.json" "$BackupDir\nirmaan_store.json"
Copy-Item "backend\app\data\firebase_uid_map.json" "$BackupDir\firebase_uid_map.json"

Get-FileHash `
  "backend\app\data\nirmaan_store.json", `
  "backend\app\data\firebase_uid_map.json", `
  "$BackupDir\nirmaan_store.json", `
  "$BackupDir\firebase_uid_map.json" `
  -Algorithm SHA256 | Format-Table -AutoSize

Get-FileHash "$BackupDir\nirmaan_store.json", "$BackupDir\firebase_uid_map.json" -Algorithm SHA256 |
  Out-File "$BackupDir\SHA256SUMS.txt" -Encoding utf8
```

Confirm both live and backup hashes match byte-for-byte before moving `backups\nirmaan_$Stamp` to encrypted offline/off-host storage. Never commit backups containing real learner PII or Firebase UID mappings to Git.

---

## 3. Isolated Restoration & Pre-Cutover Verification Procedure

Never overwrite corrupted files blindly in place without first verifying the backup and archiving any damaged state for forensics:

1. **Halt the Application:** Confirm no `uvicorn` / Python backend process is running against `backend/app/data/`.
2. **Quarantine Current Damaged Files (Do Not Discard Immediately):**
   ```powershell
   $IncidentDir = "backups\quarantine_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
   New-Item -ItemType Directory -Force -Path $IncidentDir | Out-Null
   Copy-Item "backend\app\data\*.json" $IncidentDir\ -ErrorAction SilentlyContinue
   ```
3. **Verify Backup Integrity Before Restore:**
   Compare `Get-FileHash $BackupDir\nirmaan_store.json -Algorithm SHA256` and `Get-FileHash $BackupDir\firebase_uid_map.json -Algorithm SHA256` against `$BackupDir\SHA256SUMS.txt`, and verify valid JSON parsing in a dry-run isolated directory:
   ```powershell
   python -c "import json; json.load(open(r'$BackupDir\nirmaan_store.json', encoding='utf-8')); json.load(open(r'$BackupDir\firebase_uid_map.json', encoding='utf-8')); print('BACKUP_JSON_OK')"
   ```
4. **Dry-Run Load via `Database` Class Into Temporary Directory (Never Live Dir First):**
   ```powershell
   python -c "import os, tempfile, shutil; d=tempfile.mkdtemp(); shutil.copy2(r'$BackupDir\nirmaan_store.json', os.path.join(d,'s.json')); shutil.copy2(r'$BackupDir\firebase_uid_map.json', os.path.join(d,'u.json')); from backend.app.services.database import Database; db=Database(store_path=os.path.join(d,'s.json'), uid_map_path=os.path.join(d,'u.json')); print('children=', len(db.child_profiles), 'sessions=', len(db.activity_sessions), 'attempts=', len(db.attempts), 'uid_map=', len(db.firebase_uid_map))"
   ```
5. **Restore Matched Snapshot:** Copy verified `$BackupDir\nirmaan_store.json` and `$BackupDir\firebase_uid_map.json` into `backend\app\data\` (or custom `NIRMAAN_STORE_PATH` / `NIRMAAN_UID_MAP_PATH`), then re-check SHA-256 hashes match `$BackupDir\SHA256SUMS.txt`.

---

## 4. Post-Restore Integrity Checklist

After starting the backend against restored data (or verifying in dry-run):
- [ ] SHA-256 hashes of `nirmaan_store.json` and `firebase_uid_map.json` match the verified `SHA256SUMS.txt`.
- [ ] `Database` starts cleanly without JSON decode warnings (`[Nirmaan DB] Loaded X Firebase UID mappings.`).
- [ ] Child count, active/inactive learner flags, and teacher/therapist/parent assignments match expected roster.
- [ ] Every `ActivitySessionRecord` with `status == 'COMPLETED'` resolves its `attempt_id` inside `attempts`, and vice versa.
- [ ] Reporting endpoints (`/api/reports/admin/overview` and `/api/reports/child/{child_id}`) return consistent counts.
- [ ] All Firebase UIDs in `firebase_uid_map.json` map to existing `users` / `child_profiles` records.

Automated proof of this full flow (synthetic populate -> SHA-256 backup -> simulated corruption/deletion -> isolated restore -> relational & report verification) is implemented in `backend/tests/test_phase4_step6_qa_validation.py::test_backup_creation_corruption_recovery_and_full_integrity_verification`.

---

## 5. Historical Data-Integrity Incident Postmortem & Permanent Safeguards

During earlier Phase 4 development, automated pytest runs exposed that module-level path bindings in `backend/app/services/database.py` could write to the repository's live JSON files if tests modified `NIRMAAN_STORE_PATH` or module constants after import. Following recovery from `.bak` / `.backup.json` snapshots (`backend/app/data/nirmaan_store.json.bak` and `backend/app/data/firebase_uid_map.backup.json`), permanent multi-layer safeguards were implemented and verified:

1. **Dynamic Environment Path Resolution:** `Database._resolve_data_file_path()` and `_resolve_uid_map_path()` evaluate constructor arguments -> init-time env -> monkeypatched constants -> runtime env (`NIRMAAN_STORE_PATH`, `NIRMAAN_UID_MAP_PATH`).
2. **Pytest Live-Write Blocker:** `_assert_safe_write_path()` resolves canonical realpaths (`os.path.realpath`, case-normalized) and raises `LiveDatabaseWriteBlockedError` whenever pytest is loaded (`"pytest" in sys.modules` / `_pytest` / `PYTEST_CURRENT_TEST`) and a target resolves into `_PROTECTED_LIVE_DATA_DIR`.
3. **Unique Temp Files + Atomic Replace + Stale-Epoch Guard:** `_atomic_write_json()` acquires a canonical path `threading.RLock`, validates `_ACTIVE_WRITE_EPOCHS` (`ConcurrentDatabaseWriteError`), writes to `tempfile.NamedTemporaryFile(..., suffix=".<pid>.<tid>.tmp")`, flushes + `os.fsync()`, and commits via `os.replace()` with memory rollback on any exception.
4. **Before/After Test Integrity Fixture:** `backend/tests/conftest.py::verify_live_database_files_untouched` runs automatically around every pytest case and fails immediately if the SHA-256 digest of live `nirmaan_store.json` or `firebase_uid_map.json` changes.
5. **Pre-Release Automated Gate Verification:** Any future storage engine (including PostgreSQL) MUST enforce isolated test schemas/databases and retain pre/post dataset checksum verification in CI.

