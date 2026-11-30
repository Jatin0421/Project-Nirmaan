import React from 'react';
import { Activity, CheckCircle2, Clock, Target, AlertCircle } from 'lucide-react';
import {
  formatAccuracyPercent,
  formatCompletionRatePercent,
  formatDurationMinutes,
} from './reportingUtils';

/**
 * Authoritative summary card grid driven directly by backend session_summary and attempt_summary.
 * Never fabricates 0% when accuracy or completion_rate is null.
 */
export default function SessionSummaryCards({
  sessionSummary,
  attemptSummary,
  totalPracticeSeconds = null,
  showIncompleteBreakdown = true,
  accentLabel = 'Completed attempts',
}) {
  const s = sessionSummary || {};
  const a = attemptSummary || {};

  const totalSessions = s.total_sessions ?? 0;
  const completedSessions = s.completed_sessions ?? 0;
  const abandonedSessions = s.abandoned_sessions ?? 0;
  const interruptedSessions = s.interrupted_sessions ?? 0;
  const activeSessions = s.active_sessions ?? 0;
  const incompleteEnded = abandonedSessions + interruptedSessions;

  const totalAttempts = a.total_attempts ?? 0;
  const avgAccuracyText = formatAccuracyPercent(a.average_accuracy, 'No data yet');
  const completionRateText = formatCompletionRatePercent(s.completion_rate, 'N/A');

  const durationSec =
    totalPracticeSeconds !== null && totalPracticeSeconds !== undefined
      ? totalPracticeSeconds
      : (s.total_active_duration_seconds ?? 0);
  const durationLabel = formatDurationMinutes(s.total_active_duration_minutes, durationSec);

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
      <div className="bg-white p-4 rounded-2xl border border-slate-200 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-bold uppercase text-slate-400">
          <span>Sessions Recorded</span>
          <Activity className="w-4 h-4 text-teal-600" aria-hidden="true" />
        </div>
        <p className="text-2xl font-black text-slate-900 mt-2">{totalSessions}</p>
        <p className="text-xs text-slate-500 mt-1 font-medium">
          {completedSessions} completed
          {showIncompleteBreakdown && (incompleteEnded > 0 || activeSessions > 0)
            ? ` · ${incompleteEnded} incomplete${activeSessions > 0 ? ` · ${activeSessions} active` : ''}`
            : ''}
        </p>
      </div>

      <div className="bg-white p-4 rounded-2xl border border-slate-200 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-bold uppercase text-slate-400">
          <span>Completion Rate</span>
          <CheckCircle2 className="w-4 h-4 text-emerald-600" aria-hidden="true" />
        </div>
        <p className="text-2xl font-black text-emerald-700 mt-2">{completionRateText}</p>
        <p className="text-xs text-slate-500 mt-1 font-medium">
          {s.ended_sessions_count > 0
            ? `${completedSessions} of ${s.ended_sessions_count} ended sessions`
            : 'No ended sessions yet'}
        </p>
      </div>

      <div className="bg-white p-4 rounded-2xl border border-slate-200 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-bold uppercase text-slate-400">
          <span>Average Accuracy</span>
          <Target className="w-4 h-4 text-indigo-600" aria-hidden="true" />
        </div>
        <p className="text-2xl font-black text-slate-900 mt-2">{avgAccuracyText}</p>
        <p className="text-xs text-slate-500 mt-1 font-medium">
          {totalAttempts} {accentLabel.toLowerCase()}
        </p>
      </div>

      <div className="bg-white p-4 rounded-2xl border border-slate-200 shadow-2xs">
        <div className="flex items-center justify-between text-xs font-bold uppercase text-slate-400">
          <span>Active Practice Time</span>
          <Clock className="w-4 h-4 text-sky-600" aria-hidden="true" />
        </div>
        <p className="text-2xl font-black text-slate-900 mt-2">{durationLabel}</p>
        <p className="text-xs text-slate-500 mt-1 font-medium flex items-center gap-1">
          {abandonedSessions + interruptedSessions > 0 ? (
            <>
              <AlertCircle className="w-3.5 h-3.5 text-amber-500 shrink-0" aria-hidden="true" />
              <span>
                {abandonedSessions} abandoned, {interruptedSessions} interrupted
              </span>
            </>
          ) : (
            <span>Measured active duration</span>
          )}
        </p>
      </div>
    </div>
  );
}

