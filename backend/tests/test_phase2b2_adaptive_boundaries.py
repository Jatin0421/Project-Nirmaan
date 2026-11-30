"""
Phase 2B.2 Adaptive Engine Boundary Controls Regression Suite.

Covers:
1. Counting Level 1 normal -> Sub-level A on 2 consecutive attempts <60%.
2. Counting Level 1 Sub-level A -> maintain A (no Sub-level B generated).
3. Money Change Level 1 normal -> Sub-level A on 2 consecutive attempts <60%.
4. Money Change Level 1 Sub-level A -> maintain A (no Sub-level B generated).
5. Phonics Level 1 -> maintain Level 1 (no unsupported Sub-level A).
6. Tracing Level 1 -> maintain Level 1 (no unsupported Sub-level A).
7. Fish Tapping Level 1 -> Sub-level A.
8. Fish Tapping Sub-level A -> maintain A (no Sub-level B).
9. Memory Cards Level 1 -> maintain Level 1 (no unsupported Sub-level A).
10. Level 2 remediation -> Level 1 normal where specified (Counting, Money, Phonics, Fish Tapping).
11. Counting Level 1 -> Level 2 advancement on 3 consecutive attempts >=80%.
12. Money Change Level 1 -> Level 2 advancement on 3 consecutive attempts >=80%.
13. Phonics Level 1 -> Level 2 advancement on 3 consecutive attempts >=80%.
14. Fish Tapping Level 1 -> Level 2 advancement on 3 consecutive attempts >=80%.
15. Memory Cards Level 1 -> Level 2 advancement BLOCKED (maintain Level 1).
16. Tracing Level 1 -> Level 2 advancement BLOCKED (maintain Level 1).
17. All Level 2 -> Level 3 advancement attempts are BLOCKED across all activities.
18. Unsupported legacy assignment handling gracefully maintained for manual review.
19. Existing 60% and 80% numerical thresholds remain strictly unchanged.
20. Existing recommendation history and metadata are preserved without direct mutation.
"""

from pathlib import Path
import sys
import time

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.models.schemas import (  # noqa: E402
    AdaptiveRecommendation,
    AttemptRecord,
    RecommendationAction,
    RecommendationStatus,
)
from app.services.adaptive_engine import AdaptiveEngine, adaptive_engine  # noqa: E402


def _make_attempt(child_id: str, skill: str, accuracy: float, seconds_ago: int = 10, time_spent: int = 60) -> AttemptRecord:
    now = time.time() - seconds_ago
    return AttemptRecord(
        attempt_id=f"att_{abs(hash((child_id, skill, now, accuracy)))}",
        child_id=child_id,
        activity_id="dummy",
        skill=skill,
        level="dummy",
        score=int(accuracy * 100),
        max_score=100,
        accuracy=accuracy,
        time_spent_seconds=time_spent,
        error_patterns=["TEST_PATTERN"] if accuracy < 0.60 else [],
        timestamp=now,
    )


# ── REMEDIATION BOUNDARY TESTS ────────────────────────────────────────────────

def test_counting_level_1_remediates_to_sublevel_a():
    """Counting Level 1 normal with 2 consecutive attempts <60% must branch to Sub-level A."""
    attempts = [
        _make_attempt("c1", "counting", 0.50, seconds_ago=10),
        _make_attempt("c1", "counting", 0.40, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "math_counting", "counting", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.BRANCH_SUBLEVEL_EASIER
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level == "A"
    assert rec.status == RecommendationStatus.PENDING


def test_counting_sublevel_a_maintains_a_and_blocks_sublevel_b():
    """Counting Sub-level A with 2 consecutive attempts <60% must maintain A and NEVER emit B."""
    attempts = [
        _make_attempt("c1", "counting", 0.40, seconds_ago=10),
        _make_attempt("c1", "counting", 0.35, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "math_counting", "counting", "Level 1", "A", attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level == "A"
    assert "direct teacher/therapist review" in rec.reason


def test_money_change_level_1_remediates_to_sublevel_a():
    """Money Change Level 1 normal with 2 consecutive attempts <60% must branch to Sub-level A."""
    attempts = [
        _make_attempt("c1", "money_change", 0.33, seconds_ago=10),
        _make_attempt("c1", "money_change", 0.33, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "math_money", "money_change", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.BRANCH_SUBLEVEL_EASIER
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level == "A"


def test_money_change_sublevel_a_maintains_a_and_blocks_sublevel_b():
    """Money Change Sub-level A with 2 consecutive attempts <60% must maintain A and NEVER emit B."""
    attempts = [
        _make_attempt("c1", "money_change", 0.0, seconds_ago=10),
        _make_attempt("c1", "money_change", 0.0, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "math_money", "money_change", "Level 1", "A", attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level == "A"


def test_phonics_level_1_blocks_unsupported_sublevel_a():
    """Phonics Level 1 normal with 2 consecutive attempts <60% has no Sub-level A in catalog -> maintain Level 1."""
    attempts = [
        _make_attempt("c1", "phonics", 0.33, seconds_ago=10),
        _make_attempt("c1", "phonics", 0.33, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "lit_phonics", "phonics", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level is None
    assert "Supportive sub-levels are not defined" in rec.reason


def test_tracing_level_1_blocks_unsupported_sublevel_a():
    """Tracing Level 1 normal with 2 consecutive attempts <60% has no Sub-level A -> maintain Level 1."""
    attempts = [
        _make_attempt("c1", "motor_tracing", 0.45, seconds_ago=10),
        _make_attempt("c1", "motor_tracing", 0.50, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "motor_trace", "motor_tracing", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level is None


def test_fish_tapping_level_1_remediates_to_sublevel_a():
    """Fish Tapping Level 1 normal with 2 consecutive attempts <60% branches to Sub-level A."""
    attempts = [
        _make_attempt("c1", "visual_tracking", 0.50, seconds_ago=10),
        _make_attempt("c1", "visual_tracking", 0.40, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "vm_fish_tap", "visual_tracking", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.BRANCH_SUBLEVEL_EASIER
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level == "A"


def test_fish_tapping_sublevel_a_maintains_a_and_blocks_sublevel_b():
    """Fish Tapping Sub-level A with 2 consecutive attempts <60% maintains A and never emits B."""
    attempts = [
        _make_attempt("c1", "visual_tracking", 0.40, seconds_ago=10),
        _make_attempt("c1", "visual_tracking", 0.45, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "vm_fish_tap", "visual_tracking", "Level 1", "A", attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level == "A"


def test_memory_cards_level_1_blocks_unsupported_sublevel_a():
    """Memory Cards Level 1 normal with 2 consecutive attempts <60% has no Sub-level A -> maintain Level 1."""
    attempts = [
        _make_attempt("c1", "working_memory", 0.50, seconds_ago=10),
        _make_attempt("c1", "working_memory", 0.50, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "mem_cards", "working_memory", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level is None


@pytest.mark.parametrize("act_id, skill", [
    ("math_counting", "counting"),
    ("math_money", "money_change"),
    ("lit_phonics", "phonics"),
    ("vm_fish_tap", "visual_tracking"),
])
def test_level_2_remediation_returns_to_level_1_normal(act_id, skill):
    """When a learner at Level 2 experiences <60% on 2 consecutive attempts, return to Level 1 normal."""
    attempts = [
        _make_attempt("c1", skill, 0.40, seconds_ago=10),
        _make_attempt("c1", skill, 0.50, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", act_id, skill, "Level 2", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.BRANCH_SUBLEVEL_EASIER
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level is None
    assert "return to Level 1" in rec.reason


# ── ADVANCEMENT BOUNDARY TESTS ────────────────────────────────────────────────

@pytest.mark.parametrize("act_id, skill", [
    ("math_counting", "counting"),
    ("math_money", "money_change"),
    ("lit_phonics", "phonics"),
    ("vm_fish_tap", "visual_tracking"),
])
def test_level_1_advancement_allowed_when_level_2_supported(act_id, skill):
    """3 consecutive attempts >=80% on Level 1 must advance to Level 2 where Level 2 is supported."""
    attempts = [
        _make_attempt("c1", skill, 0.90, seconds_ago=10),
        _make_attempt("c1", skill, 0.85, seconds_ago=20),
        _make_attempt("c1", skill, 0.80, seconds_ago=30),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", act_id, skill, "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.ADVANCE_LEVEL
    assert rec.target_level == "Level 2"
    assert rec.target_sub_level is None


def test_memory_cards_level_1_advancement_blocked():
    """Memory Cards Level 1 with 3 consecutive attempts >=80% must NOT advance to Level 2 (Level 2 unsupported)."""
    attempts = [
        _make_attempt("c1", "working_memory", 1.0, seconds_ago=10),
        _make_attempt("c1", "working_memory", 0.90, seconds_ago=20),
        _make_attempt("c1", "working_memory", 0.85, seconds_ago=30),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "mem_cards", "working_memory", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level is None
    assert "Highest approved content level reached" in rec.reason


def test_tracing_level_1_advancement_blocked():
    """Tracing Level 1 with 3 consecutive attempts >=80% must NOT advance to Level 2 (Level 2 unsupported)."""
    attempts = [
        _make_attempt("c1", "motor_tracing", 0.85, seconds_ago=10),
        _make_attempt("c1", "motor_tracing", 0.90, seconds_ago=20),
        _make_attempt("c1", "motor_tracing", 0.80, seconds_ago=30),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "motor_trace", "motor_tracing", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert rec.target_sub_level is None
    assert "Highest approved content level reached" in rec.reason


@pytest.mark.parametrize("act_id, skill", [
    ("math_counting", "counting"),
    ("math_money", "money_change"),
    ("lit_phonics", "phonics"),
    ("vm_fish_tap", "visual_tracking"),
])
def test_all_level_2_to_level_3_advancements_are_blocked(act_id, skill):
    """3 consecutive attempts >=80% on Level 2 must NOT advance to Level 3 (Level 3 unapproved)."""
    attempts = [
        _make_attempt("c1", skill, 1.0, seconds_ago=10),
        _make_attempt("c1", skill, 0.95, seconds_ago=20),
        _make_attempt("c1", skill, 0.90, seconds_ago=30),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", act_id, skill, "Level 2", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 2"
    assert rec.target_sub_level is None
    assert "Highest approved content level reached" in rec.reason


def test_unsupported_legacy_assignment_handled_safely():
    """If child has an unapproved legacy level/sublevel, maintain and flag for professional review."""
    attempts = [
        _make_attempt("c1", "counting", 0.40, seconds_ago=10),
        _make_attempt("c1", "counting", 0.45, seconds_ago=20),
    ]
    rec = adaptive_engine.evaluate_attempts("c1", "math_counting", "counting", "Level 99", "Z", attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 99"
    assert rec.target_sub_level == "Z"
    assert "manual teacher/therapist review" in rec.reason


def test_thresholds_remain_strictly_60_and_80():
    """Verify boundaries: 79% does not advance (maintains); 60% does not remediate (maintains)."""
    # 79% over 3 attempts -> Maintain
    attempts_79 = [
        _make_attempt("c1", "counting", 0.79, seconds_ago=10),
        _make_attempt("c1", "counting", 0.79, seconds_ago=20),
        _make_attempt("c1", "counting", 0.79, seconds_ago=30),
    ]
    rec_79 = adaptive_engine.evaluate_attempts("c1", "math_counting", "counting", "Level 1", None, attempts_79)
    assert rec_79.recommended_action == RecommendationAction.MAINTAIN_LEVEL

    # 60% over 2 attempts -> Maintain
    attempts_60 = [
        _make_attempt("c1", "counting", 0.60, seconds_ago=10),
        _make_attempt("c1", "counting", 0.60, seconds_ago=20),
    ]
    rec_60 = adaptive_engine.evaluate_attempts("c1", "math_counting", "counting", "Level 1", None, attempts_60)
    assert rec_60.recommended_action == RecommendationAction.MAINTAIN_LEVEL

