import React from 'react';
import SessionStatusBadge from './SessionStatusBadge';
import EmptyReportState from './EmptyReportState';
import {
  formatAccuracyPercent,
  formatDateTime,
  formatDurationSeconds,
  getActivityLabel,
} from './reportingUtils';

export default function ActivityHistoryTable({
  sessions = [],
  showLearnerColumn = false,
  childFriendly = false,
  maxRows = 25,
  emptyTitle = 'No activity sessions recorded',
  emptyDescription = 'Sessions appear automatically when a learner starts or completes an activity.',
}) {
  const rows = Array.isArray(sessions) ? sessions.slice(0, maxRows) : [];

  if (rows.length === 0) {
    return <EmptyReportState title={emptyTitle} description={emptyDescription} compact />;
  }

  return (
    <div className="overflow-x-auto border border-slate-200 rounded-2xl bg-white">
      <table className="w-full text-left border-collapse text-sm">
        <thead>
          <tr className="bg-slate-50 border-b border-slate-200 text-slate-500 text-xs uppercase font-bold">
            {showLearnerColumn && <th className="py-3 px-4">Learner</th>}
            <th className="py-3 px-4">Activity</th>
            <th className="py-3 px-4">Level</th>
            <th className="py-3 px-4">Status</th>
            <th className="py-3 px-4">Accuracy</th>
            <th className="py-3 px-4">Active Time</th>
            <th className="py-3 px-4">Started</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((s) => (
            <tr key={s.session_id} className="hover:bg-slate-50/70 transition">
              {showLearnerColumn && (
                <td className="py-3 px-4 font-semibold text-slate-800">
                  {s.learner_name || s.child_id}
                </td>
              )}
              <td className="py-3 px-4 font-bold text-slate-800">
                <div>{getActivityLabel(s.activity_id, s.activity_label)}</div>
                {s.interruption_reason && (s.status === 'ABANDONED' || s.status === 'INTERRUPTED') && (
                  <p className="text-xs font-normal text-slate-500 mt-0.5">
                    {s.interruption_reason}
                  </p>
                )}
              </td>
              <td className="py-3 px-4 text-slate-600 font-medium">
                {s.level || 'Level 1'}
                {s.sub_level ? ` (Sub-${s.sub_level})` : ''}
              </td>
              <td className="py-3 px-4">
                <SessionStatusBadge status={s.status} childFriendly={childFriendly} />
              </td>
              <td className="py-3 px-4 font-bold text-slate-800">
                {formatAccuracyPercent(s.accuracy, '—')}
              </td>
              <td className="py-3 px-4 text-slate-600 font-medium">
                {formatDurationSeconds(s.duration_seconds)}
              </td>
              <td className="py-3 px-4 text-xs text-slate-500">
                {formatDateTime(s.started_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

