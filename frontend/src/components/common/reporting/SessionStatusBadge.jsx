import React from 'react';
import { CheckCircle2, Clock, PauseCircle, AlertTriangle, PlayCircle } from 'lucide-react';

const STATUS_CONFIG = {
  COMPLETED: {
    label: 'Completed',
    badgeClass: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    Icon: CheckCircle2,
  },
  ABANDONED: {
    label: 'Abandoned',
    badgeClass: 'bg-amber-100 text-amber-800 border-amber-200',
    Icon: PauseCircle,
  },
  INTERRUPTED: {
    label: 'Interrupted',
    badgeClass: 'bg-rose-100 text-rose-800 border-rose-200',
    Icon: AlertTriangle,
  },
  IN_PROGRESS: {
    label: 'In Progress',
    badgeClass: 'bg-sky-100 text-sky-800 border-sky-200',
    Icon: PlayCircle,
  },
  STARTED: {
    label: 'Started',
    badgeClass: 'bg-slate-100 text-slate-700 border-slate-200',
    Icon: Clock,
  },
};

export default function SessionStatusBadge({ status, childFriendly = false }) {
  const key = String(status || '').toUpperCase();
  const cfg = STATUS_CONFIG[key] || STATUS_CONFIG.STARTED;
  const { Icon } = cfg;

  let displayLabel = cfg.label;
  if (childFriendly) {
    if (key === 'ABANDONED' || key === 'INTERRUPTED') {
      displayLabel = 'Paused Early';
    } else if (key === 'IN_PROGRESS' || key === 'STARTED') {
      displayLabel = 'Active';
    }
  }

  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold border ${cfg.badgeClass}`}
    >
      <Icon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
      <span>{displayLabel}</span>
    </span>
  );
}

