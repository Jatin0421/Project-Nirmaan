"""
Phase 2B.1 Backend Content API & Catalog Alignment Regression Suite.

Covers:
1. All 13 canonical supported difficulty combinations.
2. Unsupported main levels, sub-levels, and level/sub-level combinations (HTTP 404).
3. Unknown activity IDs (HTTP 404).
4. Missing / malformed catalog handling (HTTP 500).
5. Response envelope validation (activity_id, level, sub_level, content, source, content_version).
6. Activity-specific content schema structures.
7. Parity with verified gameplay baselines (Phonics 3 questions, Counting 3 items, Tracing 14px/60%).
8. Deterministic content generation and versioning.
9. Authentication requirement (HTTP 401 when unauthenticated).
"""

from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app.api.routes as routes_mod  # noqa: E402
import app.services.catalog as catalog_mod  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.schemas import User, UserRole  # noqa: E402


class _FakeFirebaseAuth:
    @staticmethod
    def verify_id_token(id_token: str, check_revoked: bool = True):
        if id_token == "tok_auth_user":
            return {"uid": "fb_user_1", "email": "tester@syn.test"}
        raise ValueError("Invalid token")


@pytest.fixture
def content_api_client(monkeypatch):
    """Provide authenticated TestClient with fake Firebase Admin and user mapping."""
    fake_auth = _FakeFirebaseAuth()
    monkeypatch.setattr(routes_mod, "firebase_admin", SimpleNamespace(_apps={"default": True}))
    monkeypatch.setattr(routes_mod, "firebase_auth", fake_auth)

    fake_user = User(
        user_id="user_1",
        full_name="Tester",
        email="tester@syn.test",
        role=UserRole.TEACHER,
    )
    fake_repo = SimpleNamespace(
        get_nirmaan_user_id_by_firebase_uid=lambda uid: "user_1" if uid == "fb_user_1" else None,
        get_user_by_id=lambda uid: fake_user if uid == "user_1" else None,
        verify_connectivity=lambda: True,
    )
    monkeypatch.setattr(routes_mod, "get_repository", lambda *a, **kw: fake_repo)

    app = create_app()
    with TestClient(app) as client:
        yield client


_CANONICAL_13_COMBINATIONS = [
    ("math_counting", "Level 1", None),
    ("math_counting", "Level 1", "A"),
    ("math_counting", "Level 2", None),
    ("math_money", "Level 1", None),
    ("math_money", "Level 1", "A"),
    ("math_money", "Level 2", None),
    ("lit_phonics", "Level 1", None),
    ("lit_phonics", "Level 2", None),
    ("motor_trace", "Level 1", None),
    ("vm_fish_tap", "Level 1", None),
    ("vm_fish_tap", "Level 1", "A"),
    ("vm_fish_tap", "Level 2", None),
    ("mem_cards", "Level 1", None),
]


def test_content_api_requires_authentication():
    """Unauthenticated access must be rejected with HTTP 401."""
    app = create_app()
    with TestClient(app) as client:
        r = client.get("/api/activities/math_counting/content?level=Level 1")
        assert r.status_code == 401


@pytest.mark.parametrize("act_id, lvl, sub_lvl", _CANONICAL_13_COMBINATIONS)
def test_all_13_canonical_combinations_return_200_and_envelope(content_api_client, act_id, lvl, sub_lvl):
    """Every one of the 13 canonical combinations must return HTTP 200 with complete envelope."""
    headers = {"Authorization": "Bearer tok_auth_user"}
    url = f"/api/activities/{act_id}/content?level={lvl}"
    if sub_lvl is not None:
        url += f"&sub_level={sub_lvl}"

    resp = content_api_client.get(url, headers=headers)
    assert resp.status_code == 200, f"Failed for ({act_id}, {lvl}, {sub_lvl}): {resp.text}"

    data = resp.json()
    assert data["activity_id"] == act_id
    assert data["level"] == lvl
    assert data["sub_level"] == sub_lvl
    assert data["source"] == "CATALOG_STATIC"
    assert data["content_version"] == "1.0.0"
    assert isinstance(data["content"], dict)
    assert len(data["content"]) > 0


def test_activity_specific_schemas_and_baseline_parity(content_api_client):
    """Validate activity-specific schema shapes and parity with verified Level 1 gameplay."""
    headers = {"Authorization": "Bearer tok_auth_user"}

    # 1. Counting Level 1 (3 items: Lions 3, Elephants 4, Giraffes 2)
    r_count = content_api_client.get("/api/activities/math_counting/content?level=Level 1", headers=headers)
    c_count = r_count.json()["content"]
    assert "items" in c_count
    assert len(c_count["items"]) == 3
    assert c_count["items"][0]["item"] == "🦁" and c_count["items"][0]["target"] == 3
    assert c_count["items"][1]["item"] == "🐘" and c_count["items"][1]["target"] == 4
    assert c_count["items"][2]["item"] == "🦒" and c_count["items"][2]["target"] == 2
    assert c_count["touch_guidance"] == "TAP_AUDIO_COUNT"

    # 2. Money Change Level 1 (3 scenarios: Apple 5/10, Pencil 2/5, Toy Bus 10/20)
    r_money = content_api_client.get("/api/activities/math_money/content?level=Level 1", headers=headers)
    c_money = r_money.json()["content"]
    assert "scenarios" in c_money
    assert len(c_money["scenarios"]) == 3
    assert c_money["scenarios"][0]["price"] == 5 and c_money["scenarios"][0]["given"] == 10
    assert c_money["scenarios"][1]["price"] == 2 and c_money["scenarios"][1]["given"] == 5
    assert c_money["scenarios"][2]["price"] == 10 and c_money["scenarios"][2]["given"] == 20
    assert c_money["scenarios"][2]["item_name"] == "Toy Bus" and c_money["scenarios"][2]["emoji"] == "🚌"
    assert c_money["currency_symbol"] == "₹"

    # 3. Phonics Level 1 (EXACTLY 3 questions: A, B, C; Apple, Ball, Cat)
    r_phonics = content_api_client.get("/api/activities/lit_phonics/content?level=Level 1", headers=headers)
    c_phonics = r_phonics.json()["content"]
    assert "questions" in c_phonics
    assert len(c_phonics["questions"]) == 3  # Parity with PhonicsActivity.jsx
    assert c_phonics["questions"][0]["letter"] == "A" and c_phonics["questions"][0]["correct_word"] == "Apple"
    assert c_phonics["questions"][1]["letter"] == "B" and c_phonics["questions"][1]["correct_word"] == "Ball"
    assert c_phonics["questions"][2]["letter"] == "C" and c_phonics["questions"][2]["correct_word"] == "Cat"

    # 4. Tracing Level 1 (Templates Circle, Square, Letter A; guide_width 14, stroke_width 10, min_accuracy 0.60)
    r_trace = content_api_client.get("/api/activities/motor_trace/content?level=Level 1", headers=headers)
    c_trace = r_trace.json()["content"]
    assert "templates" in c_trace
    t_ids = [t["id"] for t in c_trace["templates"]]
    assert t_ids == ["circle", "square", "letter_A"]
    assert c_trace["guide_width"] == 14
    assert c_trace["stroke_width"] == 10
    assert c_trace["min_accuracy_threshold"] == 0.60

    # 5. Fish Tapping Level 1, Sub-level A, and Level 2 (Speed, size, fish count parity)
    r_fish_l1 = content_api_client.get("/api/activities/vm_fish_tap/content?level=Level 1", headers=headers)
    c_fish_l1 = r_fish_l1.json()["content"]
    assert c_fish_l1["speed"] == 0.9 and c_fish_l1["target_size"] == 70 and c_fish_l1["fish_count"] == 3
    assert c_fish_l1["duration_seconds"] == 25

    r_fish_suba = content_api_client.get("/api/activities/vm_fish_tap/content?level=Level 1&sub_level=A", headers=headers)
    c_fish_suba = r_fish_suba.json()["content"]
    assert c_fish_suba["speed"] == 0.6 and c_fish_suba["target_size"] == 85 and c_fish_suba["fish_count"] == 3

    r_fish_l2 = content_api_client.get("/api/activities/vm_fish_tap/content?level=Level 2", headers=headers)
    c_fish_l2 = r_fish_l2.json()["content"]
    assert c_fish_l2["speed"] == 1.3 and c_fish_l2["target_size"] == 70 and c_fish_l2["fish_count"] == 4

    # 6. Memory Cards Level 1 (3 pairs: Cat, Dog, Car; mismatch delay 900ms, ideal flips 6)
    r_mem = content_api_client.get("/api/activities/mem_cards/content?level=Level 1", headers=headers)
    c_mem = r_mem.json()["content"]
    assert "cards" in c_mem
    assert len(c_mem["cards"]) == 6
    assert c_mem["total_pairs"] == 3
    assert c_mem["mismatch_delay_ms"] == 900
    assert c_mem["ideal_flips_baseline"] == 6


@pytest.mark.parametrize(
    "act_id, lvl, sub_lvl",
    [
        ("math_counting", "Level 3", None),     # Level 3 unapproved
        ("math_counting", "Level 1", "B"),      # Sub-level B unapproved
        ("math_counting", "Level 2", "A"),      # Level 2 Sub A unsupported
        ("math_money", "Level 3", None),        # Level 3 unapproved
        ("math_money", "Level 1", "B"),         # Sub-level B unapproved
        ("lit_phonics", "Level 3", None),       # Level 3 unapproved
        ("lit_phonics", "Level 1", "A"),        # Phonics Sub A unapproved
        ("motor_trace", "Level 2", None),       # Tracing Level 2 unapproved
        ("motor_trace", "Level 1", "A"),        # Tracing Sub A unapproved
        ("vm_fish_tap", "Level 3", None),       # Fish Level 3 unapproved
        ("vm_fish_tap", "Level 2", "A"),        # Fish Level 2 Sub A unapproved
        ("mem_cards", "Level 2", None),         # Memory Level 2 unapproved
        ("mem_cards", "Level 3", None),         # Memory Level 3 outside catalog
        ("mem_cards", "Level 1", "A"),          # Memory Sub A unapproved
    ],
)
def test_unsupported_combinations_fail_with_404_and_no_silent_fallback(content_api_client, act_id, lvl, sub_lvl):
    """Unsupported combinations must be rejected with HTTP 404, never silently downgraded."""
    headers = {"Authorization": "Bearer tok_auth_user"}
    url = f"/api/activities/{act_id}/content?level={lvl}"
    if sub_lvl is not None:
        url += f"&sub_level={sub_lvl}"

    resp = content_api_client.get(url, headers=headers)
    assert resp.status_code == 404
    assert "not" in resp.json()["detail"].lower() or "no content" in resp.json()["detail"].lower()


def test_unknown_activity_returns_404(content_api_client):
    """Unknown activity ID must return HTTP 404."""
    headers = {"Authorization": "Bearer tok_auth_user"}
    resp = content_api_client.get("/api/activities/non_existent_game/content?level=Level 1", headers=headers)
    assert resp.status_code == 404
    assert "not found in canonical catalog" in resp.json()["detail"]


def test_missing_or_corrupt_content_bank_returns_500(content_api_client, monkeypatch):
    """Missing or corrupted catalog bank must fail safely with HTTP 500 without crashing."""
    headers = {"Authorization": "Bearer tok_auth_user"}

    # Simulate catalog returning None
    monkeypatch.setattr(routes_mod, "get_catalog_content_bank", lambda _aid: None)
    resp = content_api_client.get("/api/activities/math_counting/content?level=Level 1", headers=headers)
    assert resp.status_code == 500
    assert "missing" in resp.json()["detail"].lower()

    # Simulate catalog returning dict without requested slice
    monkeypatch.setattr(routes_mod, "get_catalog_content_bank", lambda _aid: {"other_key": []})
    resp2 = content_api_client.get("/api/activities/math_counting/content?level=Level 1", headers=headers)
    assert resp2.status_code == 500
    assert "missing or malformed" in resp2.json()["detail"].lower()


def test_content_determinism_and_immutability(content_api_client):
    """Repeated calls for the same difficulty must return identical canonical data."""
    headers = {"Authorization": "Bearer tok_auth_user"}
    r1 = content_api_client.get("/api/activities/math_counting/content?level=Level 1", headers=headers).json()
    r2 = content_api_client.get("/api/activities/math_counting/content?level=Level 1", headers=headers).json()
    assert r1 == r2

    # Verify mutating the response in memory does not mutate subsequent API calls
    r1["content"]["items"].clear()
    r3 = content_api_client.get("/api/activities/math_counting/content?level=Level 1", headers=headers).json()
    assert len(r3["content"]["items"]) == 3

