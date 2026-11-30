"""
Pytest configuration and session fixtures for NIRMAAN backend test suite.

Preserves real Firebase verification logic in application code while ensuring
unit and mock-isolated tests run efficiently without external network dependencies
and guaranteeing that live repository JSON files are never modified during tests.
"""

import hashlib
import os
import sys
import pytest

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services import database as db_mod


def _sha256_or_none(path: str):
    """Return hex SHA-256 digest for path if it exists, otherwise None."""
    if not os.path.exists(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.fixture(autouse=True, scope="session")
def configure_test_environment():
    """Ensure consistent environment configuration for backend test execution."""
    os.environ["ALLOWED_ORIGINS"] = "http://localhost:5173,http://127.0.0.1:5173"
    yield


@pytest.fixture(autouse=True)
def verify_live_database_files_untouched():
    """Assert before and after every test that live JSON files are never altered."""
    live_store = db_mod._DEFAULT_DATA_FILE_PATH
    live_uid_map = db_mod._DEFAULT_UID_MAP_FILE_PATH
    before_store = _sha256_or_none(live_store)
    before_uid_map = _sha256_or_none(live_uid_map)

    yield

    after_store = _sha256_or_none(live_store)
    after_uid_map = _sha256_or_none(live_uid_map)
    assert after_store == before_store, (
        f"Live store file was modified during test! before={before_store}, after={after_store}"
    )
    assert after_uid_map == before_uid_map, (
        f"Live UID map file was modified during test! before={before_uid_map}, after={after_uid_map}"
    )


@pytest.fixture
def isolated_db_paths(tmp_path, monkeypatch):
    """Provide isolated tmp_path store and UID map paths without touching live files."""
    store_path = str(tmp_path / "isolated_nirmaan_store.json")
    uid_map_path = str(tmp_path / "isolated_firebase_uid_map.json")
    monkeypatch.setenv("NIRMAAN_STORE_PATH", store_path)
    monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", uid_map_path)
    return {"store_path": store_path, "uid_map_path": uid_map_path}

