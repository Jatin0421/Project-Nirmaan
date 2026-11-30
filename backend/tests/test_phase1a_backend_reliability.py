"""
Phase 1A Regression Tests — Backend Reliability.

Uses isolated temporary directories and synthetic JSON files only.
Never accesses or modifies live learner data.
"""

from __future__ import annotations

import hashlib
import logging
from io import StringIO
from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

from app.models.schemas import User, UserRole
from app.services.database import CorruptedStoreError, Database

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"

APPLICATION_LOGGERS = (
    "nirmaan.api",
    "nirmaan.app",
    "nirmaan.admin_approval",
    "nirmaan.db",
    "nirmaan.postgres",
    "nirmaan.postgres.repo",
)


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_valid_json_loads_and_persists_with_missing_file_init(tmp_path):
    store_path = tmp_path / "synthetic_store.json"
    uid_map_path = tmp_path / "synthetic_uid_map.json"

    # Missing store file initializes seeded defaults cleanly without failing
    db = Database(store_path=str(store_path), uid_map_path=str(uid_map_path))
    assert "teacher_1" in db.users
    assert uid_map_path.exists()

    synthetic_user = User(
        user_id="syn_phase1a_teacher",
        full_name="Synthetic Teacher",
        email="syn.phase1a@example.org",
        role=UserRole.TEACHER,
    )
    db.create_registered_user(synthetic_user)
    assert store_path.exists()

    reloaded = Database(store_path=str(store_path), uid_map_path=str(uid_map_path))
    assert "syn_phase1a_teacher" in reloaded.registered_users
    assert reloaded.registered_users["syn_phase1a_teacher"].email == "syn.phase1a@example.org"


@pytest.mark.parametrize(
    "payload",
    [
        "{CORRUPTED_TRUNCATED_JSON",
        "[]",
        '{"attempts": [{"bad_field": "missing_required"}]}',
    ],
)
def test_corrupted_json_fails_closed_and_preserves_original_file(tmp_path, payload):
    store_path = tmp_path / "corrupt_store.json"
    uid_map_path = tmp_path / "uid_map.json"
    store_path.write_text(payload, encoding="utf-8")
    before_hash = _sha256_bytes(store_path)

    with pytest.raises(CorruptedStoreError, match="Refusing to start"):
        Database(store_path=str(store_path), uid_map_path=str(uid_map_path))

    assert _sha256_bytes(store_path) == before_hash
    assert store_path.read_text(encoding="utf-8") == payload


def test_subsequent_write_after_failed_load_cannot_overwrite_corrupted_file(tmp_path):
    store_path = tmp_path / "corrupt_store.json"
    uid_map_path = tmp_path / "uid_map.json"
    original_corrupt = "{broken_json_historical_data"
    store_path.write_text(original_corrupt, encoding="utf-8")
    before_hash = _sha256_bytes(store_path)

    # Start with a clean store instance, then simulate a reload failure on the corrupt path
    db = Database(
        store_path=str(tmp_path / "initial_clean.json"),
        uid_map_path=str(uid_map_path),
    )
    db._explicit_store_path = str(store_path)

    with pytest.raises(CorruptedStoreError):
        db._load_from_disk()

    with pytest.raises(CorruptedStoreError, match="Refusing to overwrite"):
        db._save_to_disk()

    assert _sha256_bytes(store_path) == before_hash
    assert store_path.read_text(encoding="utf-8") == original_corrupt


def test_unreadable_existing_json_store_fails_safely(tmp_path):
    # A directory at store_path exists on disk and raises PermissionError/IsADirectoryError on open()
    unreadable_store_dir = tmp_path / "unreadable_store.json"
    unreadable_store_dir.mkdir()
    uid_map_path = tmp_path / "uid_map.json"

    with pytest.raises(CorruptedStoreError, match="Refusing to start"):
        Database(store_path=str(unreadable_store_dir), uid_map_path=str(uid_map_path))

    assert unreadable_store_dir.is_dir()


def test_alembic_configuration_preserves_application_loggers(monkeypatch):
    monkeypatch.delenv("NIRMAAN_PG_MIGRATION_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_DSN", raising=False)

    preexisting = [logging.getLogger(name) for name in APPLICATION_LOGGERS]
    for lg in preexisting:
        lg.disabled = False

    buf = StringIO()
    cfg = AlembicConfig(str(ALEMBIC_INI_PATH), stdout=buf)
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_command.upgrade(cfg, "head", sql=True)

    for lg in preexisting:
        assert lg.disabled is False, f"Alembic disabled logger {lg.name}"

