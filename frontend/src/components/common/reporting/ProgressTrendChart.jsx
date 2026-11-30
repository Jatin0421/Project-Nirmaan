import React from 'react';
import { TrendingUp } from 'lucide-react';
import EmptyReportState from './EmptyReportState';
import { formatAccuracyPercent, formatDurationSeconds, formatShortDay } from './reportingUtils';

export default function ProgressTrendChart({
  dailyData = [],
  title = 'Daily Practice Trend',
  subtitle = 'Sessions completed vs. incomplete and measured active duration by UTC date.',
}) {
  const rows = Array.isArray(dailyData) ? dailyData.slice(-14) : [];

  if (rows.length === 0) {
    return (
      <div className="bg-white rounded-3xl border border-slate-200 p-6 shadow-2xs">
        <div className="flex items-center gap-2 mb-3">
          <TrendingUp className="w-5 h-5 text-indigo-600" aria-hidden="true" />
          <div>
            <h3 className="font-bold text-slate-800">{title}</h3>
            <p className="text-xs text-slate-500">{subtitle}</p>
          </div>
        </div>
        <EmptyReportState
          title="No daily trend data yet"
          description="Daily practice trends appear once activity sessions are recorded."
          compact
        />
      </div>
    );
  }

  const maxSessions = Math.max(
    1,
    ...rows.map((d) => Number(d.sessions_started || 0) || Number(d.attempts_count || 0))
  );

  return (
    <div className="bg-white rounded-3xl border border-slate-200 p-6 shadow-2xs space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <TrendingUp className="w-5 h-5 text-indigo-600" aria-hidden="true" />
          <div>
            <h3 className="font-bold text-slate-800">{title}</h3>
            <p className="text-xs text-slate-500">{subtitle}</p>
          </div>
        </div>
        <div className="flex items-center gap-3 text-xs font-semibold text-slate-600">
          <span className="inline-flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-xs bg-emerald-500 inline-block" /> Completed
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-xs bg-amber-400 inline-block" /> Incomplete / Active
          </span>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-2">
        {rows.map((d) => {
          const completed = Number(d.completed_sessions || 0);
          const incomplete = Number(d.incomplete_sessions || 0);
          const total = completed + incomplete;
          const compPct = Math.round((completed / maxSessions) * 100);
          const incPct = Math.round((incomplete / maxSessions) * 100);

          return (
            <div key={d.date} className="grid grid-cols-12 items-center gap-2 text-xs">
              <div className="col-span-3 sm:col-span-2 font-bold text-slate-700">
                {formatShortDay(d.date)}
              </div>
              <div className="col-span-5 sm:col-span-6">
                <div
                  className="w-full h-4 bg-slate-100 rounded-full overflow-hidden flex"
                  aria-label={`${formatShortDay(d.date)}: ${completed} completed, ${incomplete} incomplete`}
                >
                  {completed > 0 && (
                    <div
                      className="h-full bg-emerald-500"
                      style={{ width: `${Math.max(compPct, 6)}%` }}
                    />
                  )}
                  {incomplete > 0 && (
                    <div
                      className="h-full bg-amber-400"
                      style={{ width: `${Math.max(incPct, 6)}%` }}
                    />
                  )}
                </div>
              </div>
              <div className="col-span-4 text-right font-semibold text-slate-600 flex items-center justify-end gap-2">
                <span>{total} sess</span>
                <span className="hidden sm:inline text-slate-400">·</span>
                <span className="hidden sm:inline">{formatDurationSeconds(d.active_duration_seconds)}</span>
                <span className="text-slate-800 font-bold">
                  {formatAccuracyPercent(d.average_accuracy, '—')}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

