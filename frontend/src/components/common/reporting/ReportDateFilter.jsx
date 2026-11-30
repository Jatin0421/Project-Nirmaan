import React from 'react';
import { Filter, RefreshCw, X } from 'lucide-react';
import { ACTIVITY_NAME_MAP } from './reportingUtils';

export default function ReportDateFilter({
  filters = {},
  onChange,
  onReset,
  onRefresh,
  loading = false,
  showActivityFilter = true,
  showStatusFilter = false,
  learnerOptions = null,
}) {
  const {
    date_from = '',
    date_to = '',
    activity_id = '',
    status = '',
    child_id = '',
  } = filters;

  const hasActiveFilters = Boolean(
    date_from || date_to || activity_id || status || child_id
  );

  const updateField = (key, value) => {
    if (onChange) {
      onChange({
        ...filters,
        [key]: value,
      });
    }
  };

  return (
    <div className="bg-slate-50 border border-slate-200 rounded-2xl p-3.5 flex flex-wrap items-end gap-3">
      <div className="flex items-center gap-1.5 text-xs font-bold text-slate-600 uppercase tracking-wide mr-1 self-center">
        <Filter className="w-3.5 h-3.5 text-teal-600" aria-hidden="true" />
        <span>Filters</span>
      </div>

      <label className="flex flex-col gap-1 text-xs font-semibold text-slate-600">
        <span>From Date</span>
        <input
          type="date"
          aria-label="Filter from date"
          value={date_from}
          onChange={(e) => updateField('date_from', e.target.value)}
          className="px-2.5 py-1.5 rounded-xl border border-slate-300 bg-white text-slate-800 text-xs font-medium min-h-[36px]"
        />
      </label>

      <label className="flex flex-col gap-1 text-xs font-semibold text-slate-600">
        <span>To Date</span>
        <input
          type="date"
          aria-label="Filter to date"
          value={date_to}
          onChange={(e) => updateField('date_to', e.target.value)}
          className="px-2.5 py-1.5 rounded-xl border border-slate-300 bg-white text-slate-800 text-xs font-medium min-h-[36px]"
        />
      </label>

      {showActivityFilter && (
        <label className="flex flex-col gap-1 text-xs font-semibold text-slate-600">
          <span>Activity</span>
          <select
            aria-label="Filter by activity"
            value={activity_id}
            onChange={(e) => updateField('activity_id', e.target.value)}
            className="px-2.5 py-1.5 rounded-xl border border-slate-300 bg-white text-slate-800 text-xs font-medium min-h-[36px]"
          >
            <option value="">All Activities</option>
            {Object.entries(ACTIVITY_NAME_MAP).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
      )}

      {showStatusFilter && (
        <label className="flex flex-col gap-1 text-xs font-semibold text-slate-600">
          <span>Session Status</span>
          <select
            aria-label="Filter by session status"
            value={status}
            onChange={(e) => updateField('status', e.target.value)}
            className="px-2.5 py-1.5 rounded-xl border border-slate-300 bg-white text-slate-800 text-xs font-medium min-h-[36px]"
          >
            <option value="">All Statuses</option>
            <option value="COMPLETED">Completed</option>
            <option value="ABANDONED">Abandoned</option>
            <option value="INTERRUPTED">Interrupted</option>
            <option value="IN_PROGRESS">In Progress</option>
            <option value="STARTED">Started</option>
          </select>
        </label>
      )}

      {Array.isArray(learnerOptions) && learnerOptions.length > 0 && (
        <label className="flex flex-col gap-1 text-xs font-semibold text-slate-600">
          <span>Learner</span>
          <select
            aria-label="Filter by learner"
            value={child_id}
            onChange={(e) => updateField('child_id', e.target.value)}
            className="px-2.5 py-1.5 rounded-xl border border-slate-300 bg-white text-slate-800 text-xs font-medium min-h-[36px] max-w-[200px]"
          >
            <option value="">All Learners</option>
            {learnerOptions.map((item) => (
              <option key={item.child_id} value={item.child_id}>
                {item.name}
                {item.is_active === false ? ' (Inactive)' : ''}
              </option>
            ))}
          </select>
        </label>
      )}

      <div className="flex items-center gap-2 ml-auto">
        {hasActiveFilters && onReset && (
          <button
            type="button"
            onClick={onReset}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 text-xs font-bold min-h-[36px] transition"
          >
            <X className="w-3.5 h-3.5" aria-hidden="true" />
            Clear
          </button>
        )}
        {onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white text-xs font-bold min-h-[36px] transition"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            Refresh
          </button>
        )}
      </div>
    </div>
  );
}

