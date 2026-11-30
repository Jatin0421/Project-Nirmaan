"""
Canonical static activity catalog and content banks for Project Nirmaan.

Decoupled from disk-backed JSON persistence so both JsonDatabaseRepository and
PostgresDatabaseRepository (plus offline/startup tooling) share identical
activity metadata and content banks without triggering JSON file I/O.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from app.models.schemas import ActivityCategory

# Decision 2 / Stage 8: Only the 6 implemented and tested frontend games are assignable
PHASE3_ASSIGNABLE_ACTIVITY_IDS = frozenset({
    "math_counting",
    "math_money",
    "lit_phonics",
    "motor_trace",
    "vm_fish_tap",
    "mem_cards",
})

INITIAL_ACTIVITIES: Dict[str, Dict[str, Any]] = {
    "math_counting": {
        "activity_id": "math_counting",
        "title": "Count with Friendly Animals",
        "category": ActivityCategory.MATHEMATICS,
        "description": "Touch and count friendly animals to build one-to-one correspondence.",
        "levels": ["Level 1", "Level 2", "Level 3"],
        "sub_levels": ["A", "B"],
        "theme": "Animals & Nature",
        "supported_disabilities": ["Dyscalculia", "Autism", "Down Syndrome"],
    },
    "math_money": {
        "activity_id": "math_money",
        "title": "Market Store & Money Change",
        "category": ActivityCategory.MATHEMATICS,
        "description": "Recognize coins and bills, calculate total price, and provide exact change.",
        "levels": ["Level 1", "Level 2", "Level 3"],
        "sub_levels": ["A", "B"],
        "theme": "Everyday Life",
        "supported_disabilities": ["Dyscalculia", "Down Syndrome"],
    },
    "math_clock": {
        "activity_id": "math_clock",
        "title": "Clock Time Match",
        "category": ActivityCategory.MATHEMATICS,
        "description": "Match analog clock faces with digital times for daily routines.",
        "levels": ["Level 1", "Level 2"],
        "sub_levels": ["A"],
        "theme": "Daily Routines",
        "supported_disabilities": ["Dyscalculia", "Autism"],
    },
    "lit_phonics": {
        "activity_id": "lit_phonics",
        "title": "Phonics & Sound Explorer",
        "category": ActivityCategory.LITERACY,
        "description": "Associate spoken phoneme sounds with letters and pictures.",
        "levels": ["Level 1", "Level 2", "Level 3"],
        "sub_levels": ["A"],
        "theme": "Everyday Objects",
        "supported_disabilities": ["Dyslexia", "Autism", "ADHD"],
    },
    "lit_word_match": {
        "activity_id": "lit_word_match",
        "title": "Word to Picture Matching",
        "category": ActivityCategory.LITERACY,
        "description": "Connect written words with clear visual pictures.",
        "levels": ["Level 1", "Level 2"],
        "sub_levels": ["A"],
        "theme": "Vehicles & Animals",
        "supported_disabilities": ["Dyslexia", "Down Syndrome"],
    },
    "motor_trace": {
        "activity_id": "motor_trace",
        "title": "Finger Path & Shape Tracing",
        "category": ActivityCategory.MOTOR_CONTROL,
        "description": "Follow lines, geometric shapes, and letters on tablet using finger touch. Analyzed with OpenCV contour metrics.",
        "levels": ["Level 1", "Level 2", "Level 3"],
        "sub_levels": ["A", "B"],
        "theme": "Lines & Shapes",
        "supported_disabilities": ["Dysgraphia", "Autism", "Visual-Motor"],
    },
    "motor_draw": {
        "activity_id": "motor_draw",
        "title": "Free Drawing & Scribble Board",
        "category": ActivityCategory.MOTOR_CONTROL,
        "description": "Open canvas for fine-motor exploration, scribbling, and expression.",
        "levels": ["Level 1"],
        "sub_levels": [],
        "theme": "Creative Arts",
        "supported_disabilities": ["Dysgraphia", "Fine-Motor"],
    },
    "vm_fish_tap": {
        "activity_id": "vm_fish_tap",
        "title": "Supportive Visual Tracking: Fish Tapping",
        "category": ActivityCategory.VISUAL_MOTOR,
        "description": "Supportive visual-motor practice: tap moving fish with adaptable speeds and sizes. Under therapist guidance.",
        "levels": ["Level 1", "Level 2", "Level 3"],
        "sub_levels": ["A"],
        "theme": "Underwater World",
        "supported_disabilities": ["Amblyopia / Visual-Motor"],
    },
    "mem_cards": {
        "activity_id": "mem_cards",
        "title": "Animal & Vehicle Memory Match",
        "category": ActivityCategory.MEMORY,
        "description": "Flip and match pairs of friendly cards to stimulate working memory.",
        "levels": ["Level 1", "Level 2"],
        "sub_levels": ["A"],
        "theme": "Animals & Vehicles",
        "supported_disabilities": ["Autism", "ADHD", "Down Syndrome"],
    },
}

INITIAL_CONTENT_BANKS: Dict[str, Dict[str, Any]] = {
    "math_counting": {
        "Level 1": [
            {"target": 3, "item": "🦁", "name": "lions", "options": [2, 3, 4], "audio": "Count the three lions."},
            {"target": 4, "item": "🐘", "name": "elephants", "options": [3, 4, 5], "audio": "Count the four elephants."},
            {"target": 2, "item": "🦒", "name": "giraffes", "options": [1, 2, 3], "audio": "Count the two giraffes."},
        ],
        "Level 2": [
            {"target": 6, "item": "🚗", "name": "cars", "options": [5, 6, 7], "audio": "Count the six cars."},
            {"target": 7, "item": "🚂", "name": "trains", "options": [6, 7, 8], "audio": "Count the seven trains."},
        ],
        "sub_level_A": [
            {"target": 2, "item": "🐶", "name": "puppies", "options": [1, 2], "audio": "Count the two puppies.", "scaffold": "Tap each puppy one by one."}
        ],
    },
    "math_money": {
        "Level 1": [
            {"item_name": "Apple", "emoji": "🍎", "price": 5, "given": 10, "change_options": [3, 5, 2], "correct_change": 5, "currency": "₹"},
            {"item_name": "Pencil", "emoji": "✏️", "price": 2, "given": 5, "change_options": [2, 3, 4], "correct_change": 3, "currency": "₹"},
            {"item_name": "Toy Bus", "emoji": "🚌", "price": 10, "given": 20, "change_options": [5, 10, 15], "correct_change": 10, "currency": "₹"},
        ],
        "Level 2": [
            {"item_name": "Book", "emoji": "📖", "price": 15, "given": 20, "change_options": [3, 5, 7], "correct_change": 5, "currency": "₹"},
            {"item_name": "Crayons", "emoji": "🖍️", "price": 25, "given": 50, "change_options": [15, 25, 30], "correct_change": 25, "currency": "₹"},
        ],
        "sub_level_A": [
            {"item_name": "Toffee", "emoji": "🍬", "price": 1, "given": 2, "change_options": [1, 2], "correct_change": 1, "currency": "₹", "visual_hint": "2 minus 1 leaves 1 coin."}
        ],
    },
    "lit_phonics": {
        "Level 1": [
            {
                "letter": "A",
                "sound": "ah",
                "spoken_prompt": "A makes the sound Ah. Which word begins with Ah?",
                "correct_word": "Apple",
                "correct_emoji": "🍎",
                "options": [
                    {"word": "Apple", "emoji": "🍎"},
                    {"word": "Ball", "emoji": "⚽"},
                    {"word": "Cat", "emoji": "🐱"},
                ],
            },
            {
                "letter": "B",
                "sound": "buh",
                "spoken_prompt": "B makes the sound Buh. Which word begins with Buh?",
                "correct_word": "Ball",
                "correct_emoji": "⚽",
                "options": [
                    {"word": "Dog", "emoji": "🐶"},
                    {"word": "Ball", "emoji": "⚽"},
                    {"word": "Duck", "emoji": "🦆"},
                ],
            },
            {
                "letter": "C",
                "sound": "kuh",
                "spoken_prompt": "C makes the sound Kuh. Which word begins with Kuh?",
                "correct_word": "Cat",
                "correct_emoji": "🐱",
                "options": [
                    {"word": "Apple", "emoji": "🍎"},
                    {"word": "Fish", "emoji": "🐟"},
                    {"word": "Cat", "emoji": "🐱"},
                ],
            },
        ],
        "Level 2": [
            {
                "letter": "S",
                "sound": "sss",
                "spoken_prompt": "S makes the sound Sss. Which word begins with Sss?",
                "correct_word": "Sun",
                "correct_emoji": "☀️",
                "options": [
                    {"word": "Sun", "emoji": "☀️"},
                    {"word": "Moon", "emoji": "🌙"},
                    {"word": "Star", "emoji": "⭐"},
                ],
            },
            {
                "letter": "T",
                "sound": "tuh",
                "spoken_prompt": "T makes the sound Tuh. Which word begins with Tuh?",
                "correct_word": "Tree",
                "correct_emoji": "🌳",
                "options": [
                    {"word": "Tree", "emoji": "🌳"},
                    {"word": "Bird", "emoji": "🐦"},
                    {"word": "Flower", "emoji": "🌸"},
                ],
            },
        ],
    },
    "motor_trace": {
        "Level 1": {
            "templates": [
                {"id": "circle", "name": "Circle", "prompt": "Trace smoothly along the circle with your finger."},
                {"id": "square", "name": "Square", "prompt": "Trace the four sides of the square."},
                {"id": "letter_A", "name": "Letter A", "prompt": "Trace letter A from top to bottom."},
            ],
            "guide_width": 14,
            "stroke_width": 10,
            "min_accuracy_threshold": 0.60,
            "line_dash": [12, 12],
        },
    },
    "vm_fish_tap": {
        "Level 1": {
            "speed": 0.9,
            "target_size": 70,
            "fish_count": 3,
            "distractor_count": 5,
            "distractor_type": "bubbles",
            "duration_seconds": 25,
            "tick_interval_ms": 1000,
        },
        "Level 2": {
            "speed": 1.3,
            "target_size": 70,
            "fish_count": 4,
            "distractor_count": 5,
            "distractor_type": "bubbles",
            "duration_seconds": 25,
            "tick_interval_ms": 1000,
        },
        "sub_level_A": {
            "speed": 0.6,
            "target_size": 85,
            "fish_count": 3,
            "distractor_count": 5,
            "distractor_type": "bubbles",
            "duration_seconds": 25,
            "tick_interval_ms": 1000,
        },
    },
    "mem_cards": {
        "Level 1": {
            "cards": [
                {"id": "c1", "pair_id": "p1", "label": "Cat", "emoji": "🐱"},
                {"id": "c2", "pair_id": "p1", "label": "Cat", "emoji": "🐱"},
                {"id": "c3", "pair_id": "p2", "label": "Dog", "emoji": "🐶"},
                {"id": "c4", "pair_id": "p2", "label": "Dog", "emoji": "🐶"},
                {"id": "c5", "pair_id": "p3", "label": "Car", "emoji": "🚗"},
                {"id": "c6", "pair_id": "p3", "label": "Car", "emoji": "🚗"},
            ],
            "total_pairs": 3,
            "mismatch_delay_ms": 900,
            "ideal_flips_baseline": 6,
        },
    },
}


def get_initial_activities() -> Dict[str, Dict[str, Any]]:
    """Return a deep copy of initial activity metadata indexed by activity_id."""
    return copy.deepcopy(INITIAL_ACTIVITIES)


def get_initial_content_banks() -> Dict[str, Dict[str, Any]]:
    """Return a deep copy of static activity content banks."""
    return copy.deepcopy(INITIAL_CONTENT_BANKS)


def get_catalog_content_bank(activity_id: str) -> Optional[Dict[str, Any]]:
    """Return a deep copy of the content bank for a single activity, if defined."""
    bank = INITIAL_CONTENT_BANKS.get(activity_id)
    return copy.deepcopy(bank) if bank is not None else None


def get_catalog_activity_metadata(activity_id: str) -> Optional[Dict[str, Any]]:
    """Return a deep copy of activity metadata from the canonical catalog."""
    meta = INITIAL_ACTIVITIES.get(activity_id)
    return copy.deepcopy(meta) if meta is not None else None


def get_catalog_activity_seed_rows() -> List[Dict[str, Any]]:
    """Return SQL-ready rows matching `activities_table` columns for synthetic/seed loading."""
    rows: List[Dict[str, Any]] = []
    for aid, meta in INITIAL_ACTIVITIES.items():
        cat = meta["category"]
        cat_val = cat.value if hasattr(cat, "value") else str(cat)
        rows.append(
            {
                "activity_id": aid,
                "title": meta["title"],
                "category": cat_val,
                "description": meta.get("description", ""),
                "levels": list(meta.get("levels", [])),
                "sub_levels": list(meta.get("sub_levels", [])),
                "theme": meta.get("theme"),
                "supported_disabilities": list(meta.get("supported_disabilities", [])),
                "is_assignable": aid in PHASE3_ASSIGNABLE_ACTIVITY_IDS,
            }
        )
    return rows


# Canonical supported (activity_id, level, sub_level) difficulty combinations
CANONICAL_SUPPORTED_COMBINATIONS: frozenset[tuple[str, str, Optional[str]]] = frozenset({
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
})


def is_difficulty_combination_supported(
    activity_id: str,
    level: str,
    sub_level: Optional[str] = None
) -> bool:
    """
    Validate whether a 3-tuple (activity_id, level, sub_level) is canonically supported
    with a verified catalog content definition.
    """
    cleaned_aid = (activity_id or "").strip()
    cleaned_lvl = (level or "").strip()
    cleaned_sub = sub_level.strip() if sub_level and sub_level.strip() else None
    return (cleaned_aid, cleaned_lvl, cleaned_sub) in CANONICAL_SUPPORTED_COMBINATIONS


def get_supported_difficulty_combinations() -> frozenset[tuple[str, str, Optional[str]]]:
    """Return an immutable set of the 13 canonically supported difficulty combinations."""
    return CANONICAL_SUPPORTED_COMBINATIONS


