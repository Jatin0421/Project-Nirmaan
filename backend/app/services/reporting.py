"""
Centralized Progress Reporting Service for Project Nirmaan (Phase 4 Step 5).

Single authoritative calculation layer supplying Admin, Teacher, Therapist,
Parent, and Child dashboards from persisted ActivitySessionRecord,
AttemptRecord, ChildProfile, Assignment, Goal, Assessment, and Recommendation
entities.

Strict Invariants:
- Only completed AttemptRecords contribute to attempt_count and average_accuracy.
- STARTED / IN_PROGRESS / ABANDONED / INTERRUPTED sessions NEVER inflate
  completed attempt counts or adaptive learning calculations.
- Active practice duration (authoritative bounded session duration_seconds) is
  never double-counted with session-linked AttemptRecord.time_spent_seconds.
- When no valid data exists for a ratio/average (accuracy, completion_rate,
  score ratio, avg session duration), return None instead of fabricating 0%.
- All language and labels remain non-diagnostic and supportive.
"""

from datetime import date as _date, datetime, time as _time, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

from app.models.schemas import (
    ActivitySessionRecord,
    ActivitySessionStatus,
    AttemptRecord,
    ChildProfile,
    UserRole,
)
from app.services.database import Database
from app.services.db_factory import get_repository
from app.services.repository import DatabaseRepository


ACTIVITY_LABELS: Dict[str, str] = {
    "math_counting": "Count Friendly Animals",
    "math_money": "Market Store & Money",
    "lit_phonics": "Phonics Sound Explorer",
    "motor_trace": "Finger Path Tracing",
    "vm_fish_tap": "Fish Tapping Explorer",
    "mem_cards": "Animal & Car Memory Match",
}


def parse_date_range(
    date_from: Optional[str],
    date_to: Optional[str],
) -> Tuple[Optional[float], Optional[float], Optional[str], Optional[str]]:
    """Parse optional YYYY-MM-DD bounds into UTC epoch inclusive range [start_ts, end_ts]."""
    clean_from = date_from.strip() if isinstance(date_from, str) and date_from.strip() else None
    clean_to = date_to.strip() if isinstance(date_to, str) and date_to.strip() else None

    start_ts: Optional[float] = None
    end_ts: Optional[float] = None

    if clean_from is not None:
        try:
            d_from = _date.fromisoformat(clean_from)
        except ValueError as exc:
            raise ValueError(f"INVALID_DATE: Invalid date_from '{clean_from}'. Expected YYYY-MM-DD.") from exc
        start_ts = datetime.combine(d_from, _time.min, tzinfo=timezone.utc).timestamp()

    if clean_to is not None:
        try:
            d_to = _date.fromisoformat(clean_to)
        except ValueError as exc:
            raise ValueError(f"INVALID_DATE: Invalid date_to '{clean_to}'. Expected YYYY-MM-DD.") from exc
        end_ts = datetime.combine(d_to, _time.max, tzinfo=timezone.utc).timestamp()

    if start_ts is not None and end_ts is not None and start_ts > end_ts:
        raise ValueError("INVALID_DATE: date_from cannot be after date_to.")

    return start_ts, end_ts, clean_from, clean_to


def _in_date_range(ts: float, start_ts: Optional[float], end_ts: Optional[float]) -> bool:
    if start_ts is not None and ts < start_ts:
        return False
    if end_ts is not None and ts > end_ts:
        return False
    return True


def _utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


def serialize_session_public(session: ActivitySessionRecord) -> Dict[str, Any]:
    """Public session dictionary stripping internal dedup/idempotency tokens."""
    return {
        "session_id": session.session_id,
        "child_id": session.child_id,
        "assignment_id": session.assignment_id,
        "activity_id": session.activity_id,
        "activity_label": ACTIVITY_LABELS.get(session.activity_id, session.activity_id),
        "level": session.level,
        "sub_level": session.sub_level,
        "status": session.status.value,
        "started_at": session.started_at,
        "last_activity_at": session.last_activity_at,
        "last_heartbeat_at": session.last_heartbeat_at,
        "completed_at": session.completed_at,
        "duration_seconds": session.duration_seconds,
        "elapsed_seconds": session.elapsed_seconds,
        "steps_total": session.steps_total,
        "steps_completed": session.steps_completed,
        "completion_percentage": session.completion_percentage,
        "items_attempted": session.items_attempted,
        "items_correct": session.items_correct,
        "items_incorrect": session.items_incorrect,
        "retry_count": session.retry_count,
        "score": session.score,
        "max_score": session.max_score,
        "accuracy": session.accuracy,
        "error_patterns": list(session.error_patterns),
        "interruption_reason": session.interruption_reason,
        "attempt_id": session.attempt_id,
        "recommendation_id": session.recommendation_id,
        "activity_metrics": dict(session.activity_metrics or {}),
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def compute_session_summary(sessions: List[ActivitySessionRecord]) -> Dict[str, Any]:
    """
    Compute canonical session metrics over distinct persisted sessions.
    completion_rate = completed / (completed + abandoned + interrupted), or None if 0 ended sessions.
    """
    deduped: Dict[str, ActivitySessionRecord] = {}
    for s in sessions:
        deduped[s.session_id] = s
    unique_sessions = list(deduped.values())

    total = len(unique_sessions)
    active = sum(
        1
        for s in unique_sessions
        if s.status in (ActivitySessionStatus.STARTED, ActivitySessionStatus.IN_PROGRESS)
    )
    completed = sum(1 for s in unique_sessions if s.status == ActivitySessionStatus.COMPLETED)
    abandoned = sum(1 for s in unique_sessions if s.status == ActivitySessionStatus.ABANDONED)
    interrupted = sum(1 for s in unique_sessions if s.status == ActivitySessionStatus.INTERRUPTED)

    # Active sessions (STARTED / IN_PROGRESS) are excluded from completion rate denominator
    ended = completed + abandoned + interrupted
    completion_rate: Optional[float] = round(completed / ended, 4) if ended > 0 else None

    total_active_sec = round(sum(float(s.duration_seconds or 0.0) for s in unique_sessions), 2)
    total_elapsed_sec = round(sum(float(s.elapsed_seconds or 0.0) for s in unique_sessions), 2)
    avg_session_sec: Optional[float] = round(total_active_sec / total, 2) if total > 0 else None

    return {
        "total_sessions": total,
        "active_sessions": active,
        "completed_sessions": completed,
        "abandoned_sessions": abandoned,
        "interrupted_sessions": interrupted,
        "ended_sessions_count": ended,
        "completion_rate": completion_rate,
        "completion_rate_percent": round(completion_rate * 100.0, 1) if completion_rate is not None else None,
        "completion_rate_denominator": "completed + abandoned + interrupted",
        "total_active_duration_seconds": total_active_sec,
        "total_active_duration_minutes": round(total_active_sec / 60.0, 1),
        "total_elapsed_seconds": total_elapsed_sec,
        "average_session_duration_seconds": avg_session_sec,
    }


def _compute_total_practice_seconds(
    unique_sessions: List[ActivitySessionRecord],
    attempts: List[AttemptRecord],
    known_child_session_ids: set[str],
) -> float:
    """
    Combine authoritative session duration_seconds with legacy unlinked attempts only
    so linked completed sessions are never double-counted.
    """
    session_seconds = sum(float(s.duration_seconds or 0.0) for s in unique_sessions)
    legacy_attempt_seconds = sum(
        float(a.time_spent_seconds or 0.0)
        for a in attempts
        if not a.session_id or a.session_id not in known_child_session_ids
    )
    return round(session_seconds + legacy_attempt_seconds, 2)


def _compute_attempt_summary(
    attempts: List[AttemptRecord],
    completed_sessions: List[ActivitySessionRecord],
) -> Dict[str, Any]:
    valid_acc = [float(a.accuracy) for a in attempts if a.accuracy is not None]
    avg_acc: Optional[float] = round(sum(valid_acc) / len(valid_acc), 4) if valid_acc else None

    items_attempted = sum(int(s.items_attempted or 0) for s in completed_sessions)
    items_correct = sum(int(s.items_correct or 0) for s in completed_sessions)
    items_incorrect = sum(int(s.items_incorrect or 0) for s in completed_sessions)

    score_ratios = [
        float(s.score) / float(s.max_score)
        for s in completed_sessions
        if s.score is not None and s.max_score is not None and s.max_score > 0
    ]
    avg_score_ratio: Optional[float] = (
        round(sum(score_ratios) / len(score_ratios), 4) if score_ratios else None
    )

    error_counts: Dict[str, int] = {}
    for a in attempts:
        for err in a.error_patterns or []:
            key = str(err).strip()
            if key:
                error_counts[key] = error_counts.get(key, 0) + 1

    sorted_errors = [
        {"pattern": k, "count": v}
        for k, v in sorted(error_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    return {
        "total_attempts": len(attempts),
        "average_accuracy": avg_acc,
        "average_accuracy_percent": round(avg_acc * 100.0, 1) if avg_acc is not None else None,
        "items_attempted": items_attempted,
        "items_correct": items_correct,
        "items_incorrect": items_incorrect,
        "scored_attempts_count": len(score_ratios),
        "average_score_ratio": avg_score_ratio,
        "error_pattern_counts": sorted_errors,
    }


def _compute_skills_breakdown(
    attempts: List[AttemptRecord],
    sessions: List[ActivitySessionRecord],
) -> Dict[str, Dict[str, Any]]:
    breakdown: Dict[str, Dict[str, Any]] = {}
    session_by_id = {s.session_id: s for s in sessions}

    for a in attempts:
        entry = breakdown.setdefault(
            a.skill,
            {
                "attempts": 0,
                "total_acc": 0.0,
                "valid_acc_count": 0,
                "last_level": a.level,
                "last_sub_level": a.sub_level,
                "average_accuracy": None,
                "total_practice_seconds": 0.0,
                "latest_timestamp": a.timestamp,
                "error_patterns": {},
            },
        )
        entry["attempts"] += 1
        entry["last_level"] = a.level
        entry["last_sub_level"] = a.sub_level
        if a.timestamp > entry["latest_timestamp"]:
            entry["latest_timestamp"] = a.timestamp
        if a.accuracy is not None:
            entry["total_acc"] += float(a.accuracy)
            entry["valid_acc_count"] += 1

        linked_sess = session_by_id.get(a.session_id) if a.session_id else None
        dur = float(linked_sess.duration_seconds) if linked_sess else float(a.time_spent_seconds or 0.0)
        entry["total_practice_seconds"] = round(entry["total_practice_seconds"] + dur, 2)

        for err in a.error_patterns or []:
            key = str(err).strip()
            if key:
                entry["error_patterns"][key] = entry["error_patterns"].get(key, 0) + 1

    for entry in breakdown.values():
        cnt = entry.pop("valid_acc_count")
        entry["average_accuracy"] = round(entry["total_acc"] / cnt, 2) if cnt > 0 else None
        entry["total_acc"] = round(entry["total_acc"], 4)

    return breakdown


def _compute_activity_breakdown(
    sessions: List[ActivitySessionRecord],
    attempts: List[AttemptRecord],
    all_child_session_ids: set[str],
) -> List[Dict[str, Any]]:
    buckets: Dict[str, Dict[str, Any]] = {}
    for s in sessions:
        b = buckets.setdefault(
            s.activity_id,
            {
                "activity_id": s.activity_id,
                "activity_label": ACTIVITY_LABELS.get(s.activity_id, s.activity_id),
                "sessions_total": 0,
                "completed_sessions": 0,
                "abandoned_sessions": 0,
                "interrupted_sessions": 0,
                "active_sessions": 0,
                "attempts_count": 0,
                "_acc_sum": 0.0,
                "_acc_count": 0,
                "total_active_duration_seconds": 0.0,
                "latest_activity_at": s.last_activity_at or s.started_at,
            },
        )
        b["sessions_total"] += 1
        b["total_active_duration_seconds"] = round(
            b["total_active_duration_seconds"] + float(s.duration_seconds or 0.0), 2
        )
        ts = s.last_activity_at or s.started_at
        if ts > b["latest_activity_at"]:
            b["latest_activity_at"] = ts
        if s.status == ActivitySessionStatus.COMPLETED:
            b["completed_sessions"] += 1
        elif s.status == ActivitySessionStatus.ABANDONED:
            b["abandoned_sessions"] += 1
        elif s.status == ActivitySessionStatus.INTERRUPTED:
            b["interrupted_sessions"] += 1
        else:
            b["active_sessions"] += 1

    for a in attempts:
        b = buckets.setdefault(
            a.activity_id,
            {
                "activity_id": a.activity_id,
                "activity_label": ACTIVITY_LABELS.get(a.activity_id, a.activity_id),
                "sessions_total": 0,
                "completed_sessions": 0,
                "abandoned_sessions": 0,
                "interrupted_sessions": 0,
                "active_sessions": 0,
                "attempts_count": 0,
                "_acc_sum": 0.0,
                "_acc_count": 0,
                "total_active_duration_seconds": 0.0,
                "latest_activity_at": a.timestamp,
            },
        )
        b["attempts_count"] += 1
        if a.timestamp > b["latest_activity_at"]:
            b["latest_activity_at"] = a.timestamp
        if a.accuracy is not None:
            b["_acc_sum"] += float(a.accuracy)
            b["_acc_count"] += 1
        if not a.session_id or a.session_id not in all_child_session_ids:
            b["total_active_duration_seconds"] = round(
                b["total_active_duration_seconds"] + float(a.time_spent_seconds or 0.0), 2
            )

    rows: List[Dict[str, Any]] = []
    for b in buckets.values():
        acc_cnt = b.pop("_acc_count")
        acc_sum = b.pop("_acc_sum")
        b["average_accuracy"] = round(acc_sum / acc_cnt, 4) if acc_cnt > 0 else None
        rows.append(b)
    return sorted(rows, key=lambda r: (-r["sessions_total"], -r["attempts_count"], r["activity_id"]))


def _compute_daily_practice(
    sessions: List[ActivitySessionRecord],
    attempts: List[AttemptRecord],
    all_child_session_ids: set[str],
) -> List[Dict[str, Any]]:
    days: Dict[str, Dict[str, Any]] = {}
    for s in sessions:
        day = _utc_day(s.started_at)
        d = days.setdefault(
            day,
            {
                "date": day,
                "sessions_started": 0,
                "completed_sessions": 0,
                "incomplete_sessions": 0,
                "attempts_count": 0,
                "active_duration_seconds": 0.0,
                "_acc_sum": 0.0,
                "_acc_cnt": 0,
            },
        )
        d["sessions_started"] += 1
        d["active_duration_seconds"] = round(
            d["active_duration_seconds"] + float(s.duration_seconds or 0.0), 2
        )
        if s.status == ActivitySessionStatus.COMPLETED:
            d["completed_sessions"] += 1
        else:
            d["incomplete_sessions"] += 1

    for a in attempts:
        day = _utc_day(a.timestamp)
        d = days.setdefault(
            day,
            {
                "date": day,
                "sessions_started": 0,
                "completed_sessions": 0,
                "incomplete_sessions": 0,
                "attempts_count": 0,
                "active_duration_seconds": 0.0,
                "_acc_sum": 0.0,
                "_acc_cnt": 0,
            },
        )
        d["attempts_count"] += 1
        if a.accuracy is not None:
            d["_acc_sum"] += float(a.accuracy)
            d["_acc_cnt"] += 1
        if not a.session_id or a.session_id not in all_child_session_ids:
            d["active_duration_seconds"] = round(
                d["active_duration_seconds"] + float(a.time_spent_seconds or 0.0), 2
            )

    result: List[Dict[str, Any]] = []
    for day_key in sorted(days.keys()):
        d = days[day_key]
        cnt = d.pop("_acc_cnt")
        tot = d.pop("_acc_sum")
        d["average_accuracy"] = round(tot / cnt, 4) if cnt > 0 else None
        result.append(d)
    return result


def _compute_assignment_and_goal_progress(
    child: ChildProfile,
    sessions: List[ActivitySessionRecord],
    attempts: List[AttemptRecord],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    assignment_rows: List[Dict[str, Any]] = []
    goal_linked_assignments: Dict[str, List[Dict[str, Any]]] = {}

    for raw_asgn in child.active_assignments or []:
        asgn = dict(raw_asgn) if isinstance(raw_asgn, dict) else raw_asgn.model_dump()
        asgn_id = asgn.get("assignment_id")
        act_id = asgn.get("activity_id")

        matched_sessions = [
            s
            for s in sessions
            if (asgn_id and s.assignment_id == asgn_id)
            or (not s.assignment_id and s.activity_id == act_id)
        ]
        matched_attempts = [
            a
            for a in attempts
            if (asgn_id and a.assignment_id == asgn_id)
            or (not a.assignment_id and a.activity_id == act_id)
        ]

        completed_cnt = sum(1 for s in matched_sessions if s.status == ActivitySessionStatus.COMPLETED)
        active_cnt = sum(
            1
            for s in matched_sessions
            if s.status in (ActivitySessionStatus.STARTED, ActivitySessionStatus.IN_PROGRESS)
        )
        ended_incomplete_cnt = sum(
            1
            for s in matched_sessions
            if s.status in (ActivitySessionStatus.ABANDONED, ActivitySessionStatus.INTERRUPTED)
        )
        acc_vals = [float(a.accuracy) for a in matched_attempts if a.accuracy is not None]
        avg_acc = round(sum(acc_vals) / len(acc_vals), 4) if acc_vals else None
        timestamps = [s.last_activity_at or s.started_at for s in matched_sessions] + [
            a.timestamp for a in matched_attempts
        ]

        row = {
            "assignment_id": asgn_id,
            "activity_id": act_id,
            "activity_label": ACTIVITY_LABELS.get(act_id or "", act_id or ""),
            "level": asgn.get("level", "Level 1"),
            "sub_level": asgn.get("sub_level"),
            "status": asgn.get("status", "ACTIVE"),
            "goal_id": asgn.get("goal_id"),
            "completed_sessions_count": completed_cnt,
            "in_progress_sessions_count": active_cnt,
            "incomplete_sessions_count": ended_incomplete_cnt,
            "attempts_count": len(matched_attempts),
            "average_accuracy": avg_acc,
            "is_practiced_completed": completed_cnt > 0 or len(matched_attempts) > 0,
            "last_practiced_at": max(timestamps) if timestamps else None,
        }
        assignment_rows.append(row)
        if asgn.get("goal_id"):
            goal_linked_assignments.setdefault(asgn["goal_id"], []).append(row)

    goal_rows: List[Dict[str, Any]] = []
    for goal in child.goals or []:
        linked = goal_linked_assignments.get(goal.goal_id, [])
        completed_activities = sum(r["completed_sessions_count"] for r in linked)
        attempts_cnt = sum(r["attempts_count"] for r in linked)
        accs = [r["average_accuracy"] for r in linked if r["average_accuracy"] is not None]
        goal_rows.append(
            {
                "goal_id": goal.goal_id,
                "title": goal.title,
                "category": goal.category.value if hasattr(goal.category, "value") else str(goal.category),
                "target_date": goal.target_date,
                "status": goal.status,
                "linked_assignments_count": len(linked),
                "completed_sessions_count": completed_activities,
                "attempts_count": attempts_cnt,
                "average_accuracy": round(sum(accs) / len(accs), 4) if accs else None,
            }
        )

    return assignment_rows, goal_rows


def _compute_rehab_metrics(
    sessions: List[ActivitySessionRecord],
    attempts: List[AttemptRecord],
) -> Dict[str, Any]:
    """Measured fine-motor OpenCV path tracking and visual-motor game telemetry only."""
    tracing_attempts = sorted(
        [a for a in attempts if a.activity_id == "motor_trace"],
        key=lambda a: a.timestamp,
        reverse=True,
    )
    tracing_sessions = [s for s in sessions if s.activity_id == "motor_trace"]
    path_accs = [float(a.path_accuracy) for a in tracing_attempts if a.path_accuracy is not None]
    deviations = [float(a.deviation_score) for a in tracing_attempts if a.deviation_score is not None]
    tracing_errors: Dict[str, int] = {}
    for a in tracing_attempts:
        for ep in a.error_patterns or []:
            tracing_errors[ep] = tracing_errors.get(ep, 0) + 1

    vm_attempts = sorted(
        [a for a in attempts if a.activity_id == "vm_fish_tap"],
        key=lambda a: a.timestamp,
        reverse=True,
    )
    vm_sessions = [s for s in sessions if s.activity_id == "vm_fish_tap"]
    vm_accs = [float(a.accuracy) for a in vm_attempts if a.accuracy is not None]

    return {
        "motor_tracing": {
            "sessions_total": len(tracing_sessions),
            "completed_sessions": sum(1 for s in tracing_sessions if s.status == ActivitySessionStatus.COMPLETED),
            "attempts_count": len(tracing_attempts),
            "average_path_accuracy": round(sum(path_accs) / len(path_accs), 4) if path_accs else None,
            "average_deviation_pixels": round(sum(deviations) / len(deviations), 2) if deviations else None,
            "error_patterns": [
                {"pattern": k, "count": v}
                for k, v in sorted(tracing_errors.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            "recent_records": [
                {
                    "attempt_id": a.attempt_id,
                    "level": a.level,
                    "sub_level": a.sub_level,
                    "accuracy": a.accuracy,
                    "path_accuracy": a.path_accuracy,
                    "deviation_score": a.deviation_score,
                    "time_spent_seconds": a.time_spent_seconds,
                    "error_patterns": list(a.error_patterns or []),
                    "timestamp": a.timestamp,
                }
                for a in tracing_attempts[:10]
            ],
        },
        "visual_motor": {
            "sessions_total": len(vm_sessions),
            "completed_sessions": sum(1 for s in vm_sessions if s.status == ActivitySessionStatus.COMPLETED),
            "attempts_count": len(vm_attempts),
            "average_accuracy": round(sum(vm_accs) / len(vm_accs), 4) if vm_accs else None,
            "total_active_duration_seconds": round(
                sum(float(s.duration_seconds or 0.0) for s in vm_sessions), 2
            ),
            "recent_sessions": [serialize_session_public(s) for s in sorted(vm_sessions, key=lambda x: x.started_at, reverse=True)[:10]],
        },
    }


def _compute_real_milestones(
    sessions: List[ActivitySessionRecord],
    attempts: List[AttemptRecord],
) -> List[Dict[str, Any]]:
    """
    Derive achievement milestones strictly from real persisted completed sessions and attempts.
    Never awards fabricated achievements when qualifying counts are zero.
    """
    completed_sessions = [s for s in sessions if s.status == ActivitySessionStatus.COMPLETED]
    completed_count = len(completed_sessions)
    counting_completed = sum(1 for s in completed_sessions if s.activity_id == "math_counting") + sum(
        1 for a in attempts if a.activity_id == "math_counting" and not a.session_id
    )
    money_completed = sum(1 for s in completed_sessions if s.activity_id == "math_money") + sum(
        1 for a in attempts if a.activity_id == "math_money" and not a.session_id
    )
    distinct_activities = len(
        {s.activity_id for s in completed_sessions}
        | {a.activity_id for a in attempts if not a.session_id}
    )
    tracing_qualified = any(
        a.activity_id == "motor_trace" and ((a.path_accuracy if a.path_accuracy is not None else a.accuracy) or 0.0) >= 0.70
        for a in attempts
    )

    return [
        {
            "id": "first_step",
            "title": "First Activity Completed",
            "description": "Completed your first learning activity session.",
            "earned": completed_count >= 1 or len(attempts) >= 1,
            "current_value": max(completed_count, len(attempts)),
            "target_value": 1,
        },
        {
            "id": "counting_explorer",
            "title": "Counting Practice Explorer",
            "description": "Completed at least 1 Count Friendly Animals session.",
            "earned": counting_completed >= 1,
            "current_value": counting_completed,
            "target_value": 1,
        },
        {
            "id": "steady_learner",
            "title": "Steady Practice Star",
            "description": "Completed 3 learning activity sessions.",
            "earned": completed_count >= 3,
            "current_value": completed_count,
            "target_value": 3,
        },
        {
            "id": "money_helper",
            "title": "Market Helper",
            "description": "Completed a Market Store & Money practice activity.",
            "earned": money_completed >= 1,
            "current_value": money_completed,
            "target_value": 1,
        },
        {
            "id": "smooth_tracer",
            "title": "Steady Path Tracer",
            "description": "Achieved 70% or higher path accuracy in Finger Path Tracing.",
            "earned": tracing_qualified,
            "current_value": 1 if tracing_qualified else 0,
            "target_value": 1,
        },
        {
            "id": "multi_skill",
            "title": "Balanced Explorer",
            "description": "Completed practice across at least 2 different activities.",
            "earned": distinct_activities >= 2,
            "current_value": distinct_activities,
            "target_value": 2,
        },
    ]


def build_child_report(
    db_instance: Union[Database, DatabaseRepository],
    *,
    child_id: str,
    viewer_role: UserRole,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    activity_id: Optional[str] = None,
    session_limit: int = 50,
) -> Dict[str, Any]:
    """Build centralized, role-scoped progress report for one learner."""
    start_ts, end_ts, clean_from, clean_to = parse_date_range(date_from, date_to)
    clean_activity = activity_id.strip() if isinstance(activity_id, str) and activity_id.strip() else None

    repo = get_repository(db_instance)
    bundle = repo.get_child_report_bundle(child_id)
    if bundle is None:
        raise ValueError(f"NOT_FOUND: Learner '{child_id}' not found.")
    child = bundle.child
    all_sessions = bundle.sessions
    all_attempts = bundle.attempts
    assessments = bundle.assessments
    recommendations = bundle.recommendations
    baselines = bundle.baselines

    all_child_session_ids = {s.session_id for s in all_sessions}

    filtered_sessions = [
        s
        for s in all_sessions
        if _in_date_range(s.started_at, start_ts, end_ts)
        and (clean_activity is None or s.activity_id == clean_activity)
    ]
    filtered_attempts = [
        a
        for a in all_attempts
        if _in_date_range(a.timestamp, start_ts, end_ts)
        and (clean_activity is None or a.activity_id == clean_activity)
    ]

    filtered_sessions_newest = sorted(filtered_sessions, key=lambda s: s.started_at, reverse=True)
    completed_sessions = [s for s in filtered_sessions if s.status == ActivitySessionStatus.COMPLETED]

    session_summary = compute_session_summary(filtered_sessions)
    attempt_summary = _compute_attempt_summary(filtered_attempts, completed_sessions)
    total_practice_sec = _compute_total_practice_seconds(
        filtered_sessions, filtered_attempts, all_child_session_ids
    )
    skills_breakdown = _compute_skills_breakdown(filtered_attempts, filtered_sessions)
    activity_breakdown = _compute_activity_breakdown(
        filtered_sessions, filtered_attempts, all_child_session_ids
    )
    daily_practice = _compute_daily_practice(
        filtered_sessions, filtered_attempts, all_child_session_ids
    )
    assignment_progress, goal_progress = _compute_assignment_and_goal_progress(
        child, filtered_sessions, filtered_attempts
    )
    rehab_metrics = _compute_rehab_metrics(filtered_sessions, filtered_attempts)
    milestones = _compute_real_milestones(filtered_sessions, filtered_attempts)

    child_info = child.model_dump()
    qualitative_payload = [s.model_dump() for s in sorted(assessments, key=lambda x: x.timestamp, reverse=True)]
    baseline_payload = [b.model_dump() for b in sorted(baselines, key=lambda x: x.timestamp, reverse=True)]
    recommendation_payload = [r.model_dump() for r in sorted(recommendations, key=lambda x: x.created_at, reverse=True)]

    if viewer_role != UserRole.ADMIN:
        for non_admin_sensitive_key in (
            "dob",
            "guardian_contact",
            "guardian_notification_email",
            "learner_login_email",
            "initial_observations",
            "auth_provisioning_state",
            "auth_suspended",
            "auth_suspended_at",
            "auth_suspended_by",
            "auth_sync_pending_reason",
            "created_by",
            "created_at",
            "updated_by",
            "updated_at",
            "deactivated_by",
            "deactivated_at",
            "assignment_history",
        ):
            child_info.pop(non_admin_sensitive_key, None)

    if viewer_role == UserRole.PARENT:
        for parent_hidden_key in ("support_context", "teacher_id", "therapist_id"):
            child_info.pop(parent_hidden_key, None)

    if viewer_role == UserRole.CHILD:
        # Strict privacy rule: never expose clinical observations, DOB, guardian contact,
        # disability tags, baseline diagnostics, or educator-only notes to child views.
        for sensitive_key in (
            "age",
            "support_context",
            "strengths",
            "difficulties",
            "baseline_status",
            "teacher_id",
            "therapist_id",
            "parent_id",
        ):
            child_info.pop(sensitive_key, None)
        qualitative_payload = []
        baseline_payload = []
        recommendation_payload = []

    return {
        "child_info": child_info,
        "filters": {
            "date_from": clean_from,
            "date_to": clean_to,
            "activity_id": clean_activity,
        },
        # Preserve backward-compatible summary keys while surfacing authoritative nulls & durations
        "summary": {
            "total_attempts": attempt_summary["total_attempts"],
            "average_accuracy": attempt_summary["average_accuracy"],
            "total_minutes_practiced": round(total_practice_sec / 60.0, 1),
            "total_practice_seconds": total_practice_sec,
            "active_goals_count": len(child.goals),
            "total_sessions": session_summary["total_sessions"],
            "completed_sessions": session_summary["completed_sessions"],
            "abandoned_sessions": session_summary["abandoned_sessions"],
            "interrupted_sessions": session_summary["interrupted_sessions"],
            "completion_rate": session_summary["completion_rate"],
        },
        "session_summary": session_summary,
        "attempt_summary": attempt_summary,
        "skills_breakdown": skills_breakdown,
        "activity_breakdown": activity_breakdown,
        "daily_practice": daily_practice,
        "assignment_progress": assignment_progress,
        "goal_progress": goal_progress,
        "rehab_metrics": rehab_metrics if viewer_role != UserRole.CHILD else None,
        "milestones": milestones,
        "recent_sessions": [serialize_session_public(s) for s in filtered_sessions_newest[:session_limit]],
        "recent_attempts": [a.model_dump() for a in sorted(filtered_attempts, key=lambda x: x.timestamp, reverse=True)[:10]],
        "qualitative_assessments": qualitative_payload,
        "baseline_assessments": baseline_payload,
        "recommendations": recommendation_payload,
    }


def build_admin_overview_report(
    db_instance: Union[Database, DatabaseRepository],
    *,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    activity_id: Optional[str] = None,
    status: Optional[ActivitySessionStatus] = None,
    child_id: Optional[str] = None,
    recent_limit: int = 30,
) -> Dict[str, Any]:
    """
    System-wide aggregate reporting strictly for verified Admin users.
    Never exposes diagnosis (support_context), DOB, guardian_contact, or clinical notes.
    """
    start_ts, end_ts, clean_from, clean_to = parse_date_range(date_from, date_to)
    clean_activity = activity_id.strip() if isinstance(activity_id, str) and activity_id.strip() else None
    clean_child = child_id.strip() if isinstance(child_id, str) and child_id.strip() else None

    repo = get_repository(db_instance)
    bundle = repo.get_admin_overview_bundle()
    all_children = bundle.children
    all_sessions = bundle.sessions
    all_attempts = bundle.attempts

    all_session_ids = {s.session_id for s in all_sessions}

    filtered_sessions = [
        s
        for s in all_sessions
        if _in_date_range(s.started_at, start_ts, end_ts)
        and (clean_activity is None or s.activity_id == clean_activity)
        and (status is None or s.status == status)
        and (clean_child is None or s.child_id == clean_child)
    ]

    # When status filter specifies a non-COMPLETED state, no completed attempts match that filter
    include_attempts = status is None or status == ActivitySessionStatus.COMPLETED
    filtered_attempts = (
        [
            a
            for a in all_attempts
            if _in_date_range(a.timestamp, start_ts, end_ts)
            and (clean_activity is None or a.activity_id == clean_activity)
            and (clean_child is None or a.child_id == clean_child)
        ]
        if include_attempts
        else []
    )

    session_summary = compute_session_summary(filtered_sessions)
    completed_sessions = [s for s in filtered_sessions if s.status == ActivitySessionStatus.COMPLETED]
    attempt_summary = _compute_attempt_summary(filtered_attempts, completed_sessions)

    learners_with_activity = {s.child_id for s in filtered_sessions} | {a.child_id for a in filtered_attempts}

    activity_usage = _compute_activity_breakdown(filtered_sessions, filtered_attempts, all_session_ids)
    # Enrich each activity usage row with distinct learners
    for row in activity_usage:
        aid = row["activity_id"]
        row["distinct_learners_count"] = len(
            {s.child_id for s in filtered_sessions if s.activity_id == aid}
            | {a.child_id for a in filtered_attempts if a.activity_id == aid}
        )

    daily_activity = _compute_daily_practice(filtered_sessions, filtered_attempts, all_session_ids)

    recent_sessions = sorted(filtered_sessions, key=lambda s: s.started_at, reverse=True)[:recent_limit]
    recent_platform_activity = []
    for s in recent_sessions:
        child_obj = all_children.get(s.child_id)
        item = serialize_session_public(s)
        item["learner_name"] = child_obj.name if child_obj else s.child_id
        recent_platform_activity.append(item)

    learner_options = [
        {"child_id": cid, "name": c.name, "is_active": bool(c.is_active)}
        for cid, c in sorted(all_children.items(), key=lambda kv: (kv[1].name or "").lower())
    ]

    return {
        "filters": {
            "date_from": clean_from,
            "date_to": clean_to,
            "activity_id": clean_activity,
            "status": status.value if status else None,
            "child_id": clean_child,
        },
        "learner_counts": {
            "total_registered_learners": len(all_children),
            "active_learners": sum(1 for c in all_children.values() if c.is_active),
            "inactive_learners": sum(1 for c in all_children.values() if not c.is_active),
            "learners_with_recorded_activity": len(learners_with_activity),
        },
        "session_summary": session_summary,
        "attempt_summary": attempt_summary,
        "activity_usage": activity_usage,
        "daily_activity": daily_activity,
        "recent_platform_activity": recent_platform_activity,
        "learner_options": learner_options,
    }

