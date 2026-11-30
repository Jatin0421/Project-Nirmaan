"""
Rule-Based Adaptive Recommendation Engine for Project Nirmaan.
Strictly adheres to:
- Approved Thresholds (Decision 3A):
    * Advance: >= 80% accuracy over last 3 consecutive attempts.
    * Maintain: 60% - 79% accuracy (serve new content variations).
    * Remedial Sub-level: < 60% accuracy on 2 consecutive attempts.
- Explainability: Plain language reasoning for educators and therapists.
- Human-in-the-loop: Pending professional review (Approve / Modify / Reject).
- Pure transparent rule-based logic (NO machine learning claims).
"""

import uuid
from typing import List, Optional
from app.models.schemas import (
    AttemptRecord,
    AdaptiveRecommendation,
    RecommendationAction,
    RecommendationStatus
)
from app.services.catalog import is_difficulty_combination_supported


class AdaptiveEngine:
    def __init__(self, advance_threshold: float = 0.80, remediate_threshold: float = 0.60):
        self.advance_threshold = advance_threshold
        self.remediate_threshold = remediate_threshold

    def evaluate_attempts(
        self,
        child_id: str,
        activity_id: str,
        skill: str,
        current_level: str,
        current_sub_level: Optional[str],
        attempts_history: List[AttemptRecord]
    ) -> Optional[AdaptiveRecommendation]:
        """
        Evaluates recent attempt history for a specific skill and generates an explainable recommendation.
        """
        # Filter attempts for this child and skill while preserving insertion index
        indexed_attempts = [
            (idx, a) for idx, a in enumerate(attempts_history)
            if a.child_id == child_id and a.skill == skill
        ]

        if not indexed_attempts:
            return None

        # Sort by timestamp descending, using insertion index descending as tie-breaker
        # so newer append-ordered attempts precede older ones when timestamps match.
        sorted_attempts = [
            a for _, a in sorted(
                indexed_attempts,
                key=lambda item: (item[1].timestamp, item[0]),
                reverse=True,
            )
        ]
        recent_attempt = sorted_attempts[0]

        # Extract levels list for standard progression
        # e.g., Level 1 -> Level 2 -> Level 3
        # Sublevels: 1A -> 1B -> 1C etc.
        parsed_level = 1
        try:
            parsed_level = int(''.join(filter(str.isdigit, current_level)) or 1)
        except Exception:
            parsed_level = 1

        # Check Condition 1: Remediate (Branch to easier sub-level or return to foundational level)
        # Condition: < 60% accuracy on the 2 most recent consecutive attempts
        if len(sorted_attempts) >= 2:
            last_two = sorted_attempts[:2]
            avg_acc_two = sum(a.accuracy for a in last_two) / 2.0
            if all(a.accuracy < self.remediate_threshold for a in last_two):
                # 1A. Level 1 Normal -> Recommend Sub-level A if supported; else maintain Level 1 with educator review
                if current_level == "Level 1" and not current_sub_level:
                    if is_difficulty_combination_supported(activity_id, "Level 1", "A"):
                        return AdaptiveRecommendation(
                            recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                            child_id=child_id,
                            activity_id=activity_id,
                            skill=skill,
                            current_level=current_level,
                            current_sub_level=current_sub_level,
                            recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                            target_level="Level 1",
                            target_sub_level="A",
                            reason=(
                                f"Accuracy over the last 2 consecutive attempts averaged {round(avg_acc_two * 100)}% "
                                f"(below {int(self.remediate_threshold * 100)}% threshold). "
                                f"Recommending supportive sub-level A with enhanced visual guides and fewer distractors."
                            ),
                            metrics_summary={
                                "window_size": 2,
                                "average_accuracy": round(avg_acc_two, 2),
                                "latest_time_seconds": recent_attempt.time_spent_seconds,
                                "error_patterns": recent_attempt.error_patterns
                            },
                            status=RecommendationStatus.PENDING
                        )
                    else:
                        # Sub-level A unsupported for this activity: maintain Level 1 with teacher review note
                        return AdaptiveRecommendation(
                            recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                            child_id=child_id,
                            activity_id=activity_id,
                            skill=skill,
                            current_level=current_level,
                            current_sub_level=current_sub_level,
                            recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                            target_level="Level 1",
                            target_sub_level=None,
                            reason=(
                                f"Accuracy over the last 2 consecutive attempts averaged {round(avg_acc_two * 100)}% "
                                f"(below {int(self.remediate_threshold * 100)}% threshold). "
                                f"Supportive sub-levels are not defined for this activity; maintaining Level 1 for 1-on-1 teacher/therapist guidance."
                            ),
                            metrics_summary={
                                "window_size": 2,
                                "average_accuracy": round(avg_acc_two, 2),
                                "latest_time_seconds": recent_attempt.time_spent_seconds,
                                "error_patterns": recent_attempt.error_patterns
                            },
                            status=RecommendationStatus.PENDING
                        )

                # 1B. Level 1 Sub-level A -> Never generate Sub-level B; maintain Sub-level A with professional review
                if current_level == "Level 1" and current_sub_level == "A":
                    return AdaptiveRecommendation(
                        recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                        child_id=child_id,
                        activity_id=activity_id,
                        skill=skill,
                        current_level=current_level,
                        current_sub_level=current_sub_level,
                        recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                        target_level="Level 1",
                        target_sub_level="A",
                        reason=(
                            f"Accuracy over the last 2 consecutive attempts at Sub-level A averaged {round(avg_acc_two * 100)}% "
                            f"(below {int(self.remediate_threshold * 100)}% threshold). "
                            f"Maintaining supportive Sub-level A. Recommending direct teacher/therapist review before further practice."
                        ),
                        metrics_summary={
                            "window_size": 2,
                            "average_accuracy": round(avg_acc_two, 2),
                            "latest_time_seconds": recent_attempt.time_spent_seconds,
                            "error_patterns": recent_attempt.error_patterns
                        },
                        status=RecommendationStatus.PENDING
                    )

                # 1C. Level 2 Normal -> Return to Level 1 Normal as specified
                if current_level == "Level 2":
                    return AdaptiveRecommendation(
                        recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                        child_id=child_id,
                        activity_id=activity_id,
                        skill=skill,
                        current_level=current_level,
                        current_sub_level=current_sub_level,
                        recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                        target_level="Level 1",
                        target_sub_level=None,
                        reason=(
                            f"Accuracy over the last 2 consecutive attempts at Level 2 averaged {round(avg_acc_two * 100)}% "
                            f"(below {int(self.remediate_threshold * 100)}% threshold). "
                            f"Recommending return to Level 1 to rebuild foundational mastery."
                        ),
                        metrics_summary={
                            "window_size": 2,
                            "average_accuracy": round(avg_acc_two, 2),
                            "latest_time_seconds": recent_attempt.time_spent_seconds,
                            "error_patterns": recent_attempt.error_patterns
                        },
                        status=RecommendationStatus.PENDING
                    )

                # 1D. Unsupported or legacy combinations -> Maintain current with review
                return AdaptiveRecommendation(
                    recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                    child_id=child_id,
                    activity_id=activity_id,
                    skill=skill,
                    current_level=current_level,
                    current_sub_level=current_sub_level,
                    recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                    target_level=current_level,
                    target_sub_level=current_sub_level,
                    reason=(
                        f"Accuracy over the last 2 consecutive attempts averaged {round(avg_acc_two * 100)}% "
                        f"(below {int(self.remediate_threshold * 100)}% threshold). "
                        f"Current assignment '{current_level}' (sub-level: {current_sub_level}) requires manual teacher/therapist review."
                    ),
                    metrics_summary={
                        "window_size": 2,
                        "average_accuracy": round(avg_acc_two, 2),
                        "latest_time_seconds": recent_attempt.time_spent_seconds,
                        "error_patterns": recent_attempt.error_patterns
                    },
                    status=RecommendationStatus.PENDING
                )

        # Check Condition 2: Advance Level
        # Condition: >= 80% accuracy over 3 consecutive attempts
        if len(sorted_attempts) >= 3:
            last_three = sorted_attempts[:3]
            avg_acc_three = sum(a.accuracy for a in last_three) / 3.0
            if all(a.accuracy >= self.advance_threshold for a in last_three):
                next_level_num = parsed_level + 1
                candidate_target_lvl = f"Level {next_level_num}"

                # Verify candidate next level is canonically supported
                if is_difficulty_combination_supported(activity_id, candidate_target_lvl, None):
                    return AdaptiveRecommendation(
                        recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                        child_id=child_id,
                        activity_id=activity_id,
                        skill=skill,
                        current_level=current_level,
                        current_sub_level=current_sub_level,
                        recommended_action=RecommendationAction.ADVANCE_LEVEL,
                        target_level=candidate_target_lvl,
                        target_sub_level=None,
                        reason=(
                            f"Consistently high accuracy averaging {round(avg_acc_three * 100)}% "
                            f"over the last 3 consecutive sessions (meeting the {int(self.advance_threshold * 100)}% mastery threshold). "
                            f"Ready to advance to {candidate_target_lvl} with next complexity tier."
                        ),
                        metrics_summary={
                            "window_size": 3,
                            "average_accuracy": round(avg_acc_three, 2),
                            "latest_time_seconds": recent_attempt.time_spent_seconds
                        },
                        status=RecommendationStatus.PENDING
                    )
                else:
                    # Next level unsupported or highest approved level reached: maintain current level
                    return AdaptiveRecommendation(
                        recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
                        child_id=child_id,
                        activity_id=activity_id,
                        skill=skill,
                        current_level=current_level,
                        current_sub_level=current_sub_level,
                        recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                        target_level=current_level,
                        target_sub_level=current_sub_level,
                        reason=(
                            f"Consistently high accuracy averaging {round(avg_acc_three * 100)}% "
                            f"over the last 3 consecutive sessions (meeting the {int(self.advance_threshold * 100)}% mastery threshold). "
                            f"Highest approved content level reached for this activity. Maintaining current level to reinforce mastery."
                        ),
                        metrics_summary={
                            "window_size": 3,
                            "average_accuracy": round(avg_acc_three, 2),
                            "latest_time_seconds": recent_attempt.time_spent_seconds
                        },
                        status=RecommendationStatus.PENDING
                    )

        # Check Condition 3: Maintain Level (Accuracy between 60% and 79%)
        avg_acc = recent_attempt.accuracy
        reason = (
            f"Recent session accuracy was {round(avg_acc * 100)}% (within steady practice corridor 60%–79%). "
            f"Continuing practice on {current_level} with fresh content variations from the item bank to reinforce fluency."
        )

        return AdaptiveRecommendation(
            recommendation_id=f"rec_{uuid.uuid4().hex[:8]}",
            child_id=child_id,
            activity_id=activity_id,
            skill=skill,
            current_level=current_level,
            current_sub_level=current_sub_level,
            recommended_action=RecommendationAction.MAINTAIN_LEVEL,
            target_level=current_level,
            target_sub_level=current_sub_level,
            reason=reason,
            metrics_summary={
                "window_size": 1,
                "average_accuracy": round(avg_acc, 2),
                "latest_time_seconds": recent_attempt.time_spent_seconds
            },
            status=RecommendationStatus.PENDING
        )

# Global singleton instance
adaptive_engine = AdaptiveEngine()
