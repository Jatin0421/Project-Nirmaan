export const ACTIVITY_NAME_MAP = {
  math_counting: 'Count Friendly Animals',
  math_money: 'Market Store & Money',
  lit_phonics: 'Phonics Sound Explorer',
  motor_trace: 'Finger Path Tracing',
  vm_fish_tap: 'Fish Tapping Explorer',
  mem_cards: 'Animal & Car Memory Match',
};

export const SKILL_LABEL_MAP = {
  MATH_COUNTING: 'Counting',
  MATH_MONEY: 'Money & Change',
  LIT_PHONICS: 'Phonics & Sounds',
  MOTOR_TRACE: 'Finger Path Tracing',
  VISUAL_MOTOR_TRACKING: 'Visual-Motor Tracking',
  MEMORY_MATCH: 'Memory Match',
};

export function getActivityLabel(activityId, fallbackLabel = null) {
  if (fallbackLabel) return fallbackLabel;
  if (!activityId) return 'Activity';
  return ACTIVITY_NAME_MAP[activityId] || activityId;
}

export function getSkillLabel(skill) {
  if (!skill) return 'Skill';
  return SKILL_LABEL_MAP[skill] || String(skill).replace(/_/g, ' ');
}

/**
 * Formats 0.0..1.0 accuracy ratio cleanly without fabricating 0% when missing/null.
 */
export function formatAccuracyPercent(accuracy, emptyLabel = 'No attempts yet') {
  if (accuracy === null || accuracy === undefined || Number.isNaN(Number(accuracy))) {
    return emptyLabel;
  }
  return `${Math.round(Number(accuracy) * 100)}%`;
}

/**
 * Formats 0.0..1.0 completion ratio cleanly without fabricating 0% when 0 ended sessions exist.
 */
export function formatCompletionRatePercent(rate, emptyLabel = 'N/A') {
  if (rate === null || rate === undefined || Number.isNaN(Number(rate))) {
    return emptyLabel;
  }
  return `${Math.round(Number(rate) * 100)}%`;
}

export function formatDurationSeconds(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) {
    return '—';
  }
  const total = Math.max(0, Math.round(Number(seconds)));
  if (total < 60) return `${total}s`;
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return secs > 0 ? `${mins}m ${secs}s` : `${mins}m`;
}

export function formatDurationMinutes(minutes, secondsFallback = null) {
  if (secondsFallback !== null && secondsFallback !== undefined && !Number.isNaN(Number(secondsFallback))) {
    const secs = Number(secondsFallback);
    if (secs > 0 && secs < 60) {
      return `${Math.round(secs)}s`;
    }
    return `${(secs / 60).toFixed(1)} min`;
  }
  if (minutes === null || minutes === undefined || Number.isNaN(Number(minutes))) {
    return '0.0 min';
  }
  return `${Number(minutes).toFixed(1)} min`;
}

export function formatDateTime(epochSeconds) {
  if (!epochSeconds) return '—';
  const d = new Date(Number(epochSeconds) * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }) + ' · ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function formatShortDay(isoDate) {
  if (!isoDate) return '';
  const parts = String(isoDate).split('-');
  if (parts.length !== 3) return isoDate;
  const d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
  if (Number.isNaN(d.getTime())) return isoDate;
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

