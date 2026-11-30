import React from 'react';
import { BarChart3 } from 'lucide-react';
import EmptyReportState from './EmptyReportState';
import { formatAccuracyPercent, formatDurationSeconds, getSkillLabel } from './reportingUtils';

export default function SkillPerformanceChart({
  skillsBreakdown = {},
  title = 'Skill Performance Breakdown',
  subtitle = 'Derived strictly from persisted completed attempts.',
}) {
  const entries = Object.entries(skillsBreakdown || {});

  if (entries.length === 0) {
    return (
      <div className="bg-white rounded-3xl border border-slate-200 p-6 shadow-2xs">
        <div className="flex items-center gap-2 mb-3">
          <BarChart3 className="w-5 h-5 text-teal-600" aria-hidden="true" />
          <div>
            <h3 className="font-bold text-slate-800">{title}</h3>
            <p className="text-xs text-slate-500">{subtitle}</p>
          </div>
        </div>
        <EmptyReportState
          title="No completed skill attempts yet"
          description="Skill accuracy and level progress appear here once activities are completed."
          compact
        />
      </div>
    );
  }

  return (
    <div className="bg-white rounded-3xl border border-slate-200 p-6 shadow-2xs space-y-4">
      <div className="flex items-center gap-2">
        <BarChart3 className="w-5 h-5 text-teal-600" aria-hidden="true" />
        <div>
          <h3 className="font-bold text-slate-800">{title}</h3>
          <p className="text-xs text-slate-500">{subtitle}</p>
        </div>
      </div>

      <div className="space-y-3" role="list" aria-label={title}>
        {entries.map(([skillKey, stats]) => {
          const pct =
            stats.average_accuracy !== null && stats.average_accuracy !== undefined
              ? Math.max(0, Math.min(100, Math.round(Number(stats.average_accuracy) * 100)))
              : null;

          const barColor =
            pct === null
              ? 'bg-slate-300'
              : pct >= 75
              ? 'bg-emerald-500'
              : pct >= 50
              ? 'bg-amber-500'
              : 'bg-rose-500';

          return (
            <div key={skillKey} role="listitem" className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                <div>
                  <span className="font-bold text-slate-800 text-sm">{getSkillLabel(skillKey)}</span>
                  <span className="ml-2 text-xs text-slate-500 font-medium">
                    {stats.last_level || 'Level 1'}
                    {stats.last_sub_level ? ` · Sub-${stats.last_sub_level}` : ''}
                  </span>
                </div>
                <div className="text-xs font-bold text-slate-700 flex items-center gap-3">
                  <span>{stats.attempts ?? 0} attempt{(stats.attempts ?? 0) === 1 ? '' : 's'}</span>
                  <span>{formatDurationSeconds(stats.total_practice_seconds)}</span>
                  <span className="px-2 py-0.5 rounded-full bg-white border border-slate-200 text-slate-900">
                    {formatAccuracyPercent(stats.average_accuracy, 'No accuracy')}
                  </span>
                </div>
              </div>

              <div className="w-full h-3 bg-slate-200 rounded-full overflow-hidden" aria-hidden="true">
                <div
                  className={`h-full rounded-full transition-all duration-300 ${barColor}`}
                  style={{ width: `${pct !== null ? Math.max(pct, 4) : 0}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

