import React from 'react';
import { ClipboardList } from 'lucide-react';

export default function EmptyReportState({
  title = 'No practice records yet',
  description = 'Completed sessions, attempts, and progress summaries will appear here once learning activities are recorded.',
  icon: Icon = ClipboardList,
  compact = false,
}) {
  return (
    <div
      className={`bg-slate-50 border border-dashed border-slate-300 rounded-2xl text-center ${
        compact ? 'p-5' : 'p-8'
      }`}
      role="status"
      aria-live="polite"
    >
      <Icon className="w-9 h-9 text-slate-400 mx-auto mb-2.5" aria-hidden="true" />
      <p className="text-sm font-bold text-slate-700">{title}</p>
      <p className="text-xs text-slate-500 mt-1 max-w-md mx-auto leading-relaxed">
        {description}
      </p>
    </div>
  );
}

