"""
Phase 1B Regression Tests — Firebase UID Mapping Integrity.

Uses isolated temporary directories and synthetic identity data only.
Never accesses or modifies live learner or production identity files.
"""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Optional

import pytest

from app.models.schemas import ChildCreateRequest, DisabilityCategory, User, UserRole
from app.services.database import Database
from app.services.json_repository import JsonDatabaseRepository
from app.services.postgres_repository import PostgresDatabaseRepository

ADMIN_ACTOR = User(
    user_id="syn_admin_1b",
    full_name="Synthetic Admin",
    email="syn.admin.1b@example.org",
    role=UserRole.ADMIN,
)


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_repo(tmp_path: Path) -> tuple[JsonDatabaseRepository, Path, Path]:
    store_path = tmp_path / "store.json"
    uid_map_path = tmp_path / "uid_map.json"
    db = Database(store_path=str(store_path), uid_map_path=str(uid_map_path))
    repo = JsonDatabaseRepository(db)
    return repo, store_path, uid_map_path


def _seed_two_users(repo: JsonDatabaseRepository) -> tuple[User, User]:
    u1 = repo.create_registered_user(
        User(
            user_id="syn_user_alpha",
            full_name="Alpha Teacher",
            email="alpha@example.org",
            role=UserRole.TEACHER,
        )
    )
    u2 = repo.create_registered_user(
        User(
            user_id="syn_user_beta",
            full_name="Beta Teacher",
            email="beta@example.org",
            role=UserRole.TEACHER,
        )
    )
    return u1, u2


class _FakeResult:
    def __init__(self, *, scalar: Optional[str] = None, row_exists: bool = False):
        self._scalar = scalar
        self._row_exists = row_exists

    def scalar_one_or_none(self):
        return self._scalar

    def first(self):
        return (self._scalar,) if self._row_exists else None


class _FakePgConnection:
    """Minimal in-memory SQLAlchemy-like connection for testing PG UID logic without a live server."""

    def __init__(self, users: set[str], identities: Dict[str, str]):
        self.users = users
        self.identities = identities
        self.update_executed = False

    @contextmanager
    def begin_nested(self):
        snapshot = dict(self.identities)
        try:
            yield
        except Exception:
            self.identities.clear()
            self.identities.update(snapshot)
            raise

    def execute(self, stmt, params=None):
        sql = str(stmt)
        compiled_params = stmt.compile().params if hasattr(stmt, "compile") else (params or {})
        if "pg_advisory_xact_lock" in sql:
            return _FakeResult()
        if "FROM users" in sql:
            uid_val = next(iter(compiled_params.values()))
            return _FakeResult(scalar=uid_val, row_exists=uid_val in self.users)
        if "SELECT firebase_identities.nirmaan_user_id" in sql:
            fb_uid = next(iter(compiled_params.values()))
            return _FakeResult(scalar=self.identities.get(fb_uid))
        if "SELECT firebase_identities.firebase_uid" in sql:
            n_uid = next(iter(compiled_params.values()))
            found = next((k for k, v in self.identities.items() if v == n_uid), None)
            return _FakeResult(scalar=found)
        sql_upper = sql.lstrip().upper()
        if sql_upper.startswith("UPDATE FIREBASE_IDENTITIES"):
            self.update_executed = True
            raise AssertionError("UPDATE on firebase_identities must never be executed")
        if sql_upper.startswith("INSERT INTO FIREBASE_IDENTITIES"):
            fb_uid = compiled_params["firebase_uid"]
            n_uid = compiled_params["nirmaan_user_id"]
            self.identities[fb_uid] = n_uid
            return _FakeResult()
        raise AssertionError(f"Unexpected statement in fake PG connection: {sql}")


class _FakePgEngine:
    def __init__(self, users: set[str], identities: Optional[Dict[str, str]] = None):
        self.users = set(users)
        self.identities: Dict[str, str] = dict(identities or {})
        self.last_conn: Optional[_FakePgConnection] = None

    @contextmanager
    def begin(self):
        snapshot = dict(self.identities)
        conn = _FakePgConnection(self.users, self.identities)
        self.last_conn = conn
        try:
            yield conn
        except Exception:
            self.identities.clear()
            self.identities.update(snapshot)
            raise

    @contextmanager
    def connect(self):
        yield _FakePgConnection(self.users, self.identities)


def _make_fake_pg_repo(users: set[str], identities: Optional[Dict[str, str]] = None) -> tuple[PostgresDatabaseRepository, _FakePgEngine]:
    engine = _FakePgEngine(users, identities)
    repo = PostgresDatabaseRepository.__new__(PostgresDatabaseRepository)
    repo._engine = engine
    return repo, engine


# 1. Creating a new valid UID-to-user mapping
def test_create_valid_uid_to_user_mapping(tmp_path):
    repo, _, uid_map_path = _make_repo(tmp_path)
    u1, _ = _seed_two_users(repo)

    repo.register_firebase_uid("fb_valid_alpha_1", u1.user_id)
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_valid_alpha_1") == u1.user_id
    assert repo.get_firebase_uid_for_user(u1.user_id) == "fb_valid_alpha_1"
    persisted = json.loads(uid_map_path.read_text(encoding="utf-8"))
    assert persisted["fb_valid_alpha_1"] == u1.user_id


# 2 & 4. One Firebase UID cannot be assigned to two users / reassigned
def test_reject_one_firebase_uid_assigned_or_reassigned_to_different_user_json_and_pg(tmp_path):
    repo, _, _ = _make_repo(tmp_path)
    u1, u2 = _seed_two_users(repo)
    repo.register_firebase_uid("fb_shared_uid", u1.user_id)

    with pytest.raises(ValueError, match="CONFLICT:") as exc_info:
        repo.register_firebase_uid("fb_shared_uid", u2.user_id)
    assert "fb_shared_uid" not in str(exc_info.value)
    assert u1.user_id not in str(exc_info.value)
    assert u2.user_id not in str(exc_info.value)
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_shared_uid") == u1.user_id

    # Verify identical rejection in PostgresDatabaseRepository (no UPDATE allowed)
    pg_repo, pg_engine = _make_fake_pg_repo({u1.user_id, u2.user_id})
    pg_repo.register_firebase_uid("fb_shared_uid", u1.user_id)
    with pytest.raises(ValueError, match="CONFLICT:") as pg_exc:
        pg_repo.register_firebase_uid("fb_shared_uid", u2.user_id)
    assert "fb_shared_uid" not in str(pg_exc.value)
    assert pg_engine.identities["fb_shared_uid"] == u1.user_id
    assert pg_engine.last_conn is not None and pg_engine.last_conn.update_executed is False


# 3 & 5. One internal user cannot have two Firebase UIDs / replace existing user's UID
def test_reject_two_firebase_uids_or_replacing_user_uid_json_and_pg(tmp_path):
    repo, _, _ = _make_repo(tmp_path)
    u1, _ = _seed_two_users(repo)
    repo.register_firebase_uid("fb_first_uid", u1.user_id)

    with pytest.raises(ValueError, match="CONFLICT:") as exc_info:
        repo.register_firebase_uid("fb_replacement_uid", u1.user_id)
    assert "fb_first_uid" not in str(exc_info.value)
    assert "fb_replacement_uid" not in str(exc_info.value)
    assert u1.user_id not in str(exc_info.value)
    assert repo.get_firebase_uid_for_user(u1.user_id) == "fb_first_uid"
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_replacement_uid") is None

    # Child binding path parity
    child = repo.create_child_profile(
        ChildCreateRequest(
            full_name="Synthetic Child 1B",
            dob="2018-04-10",
            support_context=[DisabilityCategory.DYSLEXIA],
            teacher_id=u1.user_id,
        ),
        actor=ADMIN_ACTOR,
    )
    repo.bind_child_firebase_uid("fb_child_1", child.child_id)
    with pytest.raises(ValueError, match="CONFLICT:"):
        repo.bind_child_firebase_uid("fb_child_2", child.child_id)

    # PostgresDatabaseRepository parity
    pg_repo, pg_engine = _make_fake_pg_repo({u1.user_id})
    pg_repo.register_firebase_uid("fb_first_uid", u1.user_id)
    with pytest.raises(ValueError, match="CONFLICT:"):
        pg_repo.register_firebase_uid("fb_replacement_uid", u1.user_id)
    assert pg_engine.identities == {"fb_first_uid": u1.user_id}


# 6. Repeated identical mapping requests are idempotent
def test_repeated_identical_mapping_is_idempotent(tmp_path):
    repo, _, uid_map_path = _make_repo(tmp_path)
    u1, _ = _seed_two_users(repo)
    repo.register_firebase_uid("fb_idem_1", u1.user_id)
    before_hash = _sha256_bytes(uid_map_path)

    repo.register_firebase_uid("fb_idem_1", u1.user_id)
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_idem_1") == u1.user_id
    assert _sha256_bytes(uid_map_path) == before_hash

    pg_repo, pg_engine = _make_fake_pg_repo({u1.user_id})
    pg_repo.register_firebase_uid("fb_idem_1", u1.user_id)
    pg_repo.register_firebase_uid("fb_idem_1", u1.user_id)
    assert pg_engine.identities == {"fb_idem_1": u1.user_id}


# 7. Invalid, empty, or malformed identity inputs rejected
@pytest.mark.parametrize(
    ("bad_uid", "bad_user"),
    [
        ("", "syn_user_alpha"),
        ("   ", "syn_user_alpha"),
        ("fb_valid", ""),
        ("fb_valid", "   "),
        (None, "syn_user_alpha"),
        ("fb_valid", None),
        (123, "syn_user_alpha"),
        ("__EXAMPLE__", "syn_user_alpha"),
    ],
)
def test_invalid_empty_or_malformed_identity_inputs_rejected(tmp_path, bad_uid, bad_user):
    repo, _, _ = _make_repo(tmp_path)
    _seed_two_users(repo)

    with pytest.raises(ValueError):
        repo.register_firebase_uid(bad_uid, bad_user)  # type: ignore[arg-type]

    if bad_uid != "__EXAMPLE__":
        pg_repo, _ = _make_fake_pg_repo({"syn_user_alpha"})
        with pytest.raises(ValueError):
            pg_repo.register_firebase_uid(bad_uid, bad_user)  # type: ignore[arg-type]


# 8. Failure during persistence rolls back without partial data corruption
def test_persistence_failure_rolls_back_without_partial_corruption(tmp_path, monkeypatch):
    repo, _, uid_map_path = _make_repo(tmp_path)
    u1, u2 = _seed_two_users(repo)
    repo.register_firebase_uid("fb_existing", u1.user_id)
    before_hash = _sha256_bytes(uid_map_path)

    def _boom():
        raise OSError("Simulated disk failure")

    monkeypatch.setattr(repo._db, "save_uid_map", _boom)

    with pytest.raises(OSError, match="Simulated disk failure"):
        repo.register_firebase_uid("fb_should_rollback", u2.user_id)

    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_should_rollback") is None
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_existing") == u1.user_id
    assert _sha256_bytes(uid_map_path) == before_hash


# 9. Loading existing valid mapping data (including __EXAMPLE__ doc key)
def test_load_existing_valid_uid_map_with_example_entry(tmp_path):
    store_path = tmp_path / "store.json"
    uid_map_path = tmp_path / "uid_map.json"
    uid_map_path.write_text(
        json.dumps(
            {
                "__EXAMPLE__": {"sample_uid": "sample_user"},
                "fb_loaded_1": "syn_loaded_user_1",
                "fb_loaded_2": "syn_loaded_user_2",
            }
        ),
        encoding="utf-8",
    )
    db = Database(store_path=str(store_path), uid_map_path=str(uid_map_path))
    repo = JsonDatabaseRepository(db)
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_loaded_1") == "syn_loaded_user_1"
    assert repo.get_nirmaan_user_id_by_firebase_uid("__EXAMPLE__") is None


# 10. Detecting existing conflicting mappings without silently repairing or replacing them
@pytest.mark.parametrize(
    "corrupt_map",
    [
        {"fb_dup_1": "syn_same_user", "fb_dup_2": "syn_same_user"},
        {"fb_blank": "   "},
        {"": "syn_user"},
    ],
)
def test_detect_conflicting_uid_map_without_silent_repair(tmp_path, corrupt_map):
    store_path = tmp_path / "store.json"
    uid_map_path = tmp_path / "uid_map.json"
    uid_map_path.write_text(json.dumps(corrupt_map), encoding="utf-8")
    before_hash = _sha256_bytes(uid_map_path)

    with pytest.raises(ValueError):
        Database(store_path=str(store_path), uid_map_path=str(uid_map_path))

    assert _sha256_bytes(uid_map_path) == before_hash


# 11. Concurrent mapping attempts preserve strict 1:1 uniqueness
def test_concurrent_mapping_attempts_enforce_uniqueness(tmp_path):
    repo, _, uid_map_path = _make_repo(tmp_path)
    u1, _ = _seed_two_users(repo)

    def _attempt(idx: int) -> str:
        try:
            repo.register_firebase_uid(f"fb_race_{idx}", u1.user_id)
            return "OK"
        except ValueError as exc:
            if str(exc).startswith("CONFLICT:"):
                return "CONFLICT"
            raise

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_attempt, range(8)))

    assert results.count("OK") == 1
    assert results.count("CONFLICT") == 7

    persisted = json.loads(uid_map_path.read_text(encoding="utf-8"))
    bound_uids = [k for k, v in persisted.items() if v == u1.user_id]
    assert len(bound_uids) == 1
