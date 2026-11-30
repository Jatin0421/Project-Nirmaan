import React, { useState, useEffect, useCallback } from 'react';
import { fetchAuditLogs } from '../../services/api';
import { ShieldAlert, RefreshCw, AlertCircle, Loader2, FileText } from 'lucide-react';

const ACTION_BADGES = {
  LEARNER_CREATED: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  PROFILE_UPDATED: 'bg-blue-50 text-blue-700 border-blue-200',
  ASSIGNMENTS_UPDATED: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  LEARNER_DEACTIVATED: 'bg-rose-50 text-rose-700 border-rose-200',
  LEARNER_REACTIVATED: 'bg-teal-50 text-teal-700 border-teal-200',
  CHILD_AUTH_PROVISIONED: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  CHILD_AUTH_RECONCILED: 'bg-blue-50 text-blue-700 border-blue-200',
  CHILD_AUTH_ACTIVATED: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  CHILD_AUTH_SUSPENDED: 'bg-rose-50 text-rose-700 border-rose-200',
  CHILD_AUTH_UNSUSPENDED: 'bg-teal-50 text-teal-700 border-teal-200',
  CHILD_AUTH_RECOVERY_DISPATCHED: 'bg-amber-50 text-amber-800 border-amber-200',
  ASSIGNMENT_CREATED: 'bg-blue-50 text-blue-700 border-blue-200',
  ASSIGNMENT_UPDATED: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  ASSIGNMENT_REMOVED: 'bg-slate-100 text-slate-700 border-slate-200',
  GOAL_CREATED: 'bg-purple-50 text-purple-700 border-purple-200',
  GOAL_UPDATED: 'bg-purple-50 text-purple-700 border-purple-200',
};

const REASON_LABELS = {
  LEARNER_ENROLLED: 'Learner Enrolled',
  PROFILE_UPDATED: 'Profile Updated',
  STAFF_REASSIGNED: 'Staff Reassigned',
  TERM_REALLOCATION: 'Term Reallocation',
  CASELOAD_BALANCING: 'Caseload Balancing',
  TEMPORARY_LEAVE: 'Temporary Leave',
  PROGRAM_COMPLETED: 'Program Completed',
  ADMINISTRATIVE_HOLD: 'Administrative Hold',
  LEARNER_RETURNED: 'Learner Returned',
  CORRECTION: 'Administrative Correction',
  CHILD_AUTH_PROVISIONED: 'Child Firebase Provisioned',
  CHILD_AUTH_RECONCILED: 'Child Provisioning Reconciled',
  CHILD_AUTH_ACTIVATED: 'Child Account Activated',
  CHILD_AUTH_SUSPENDED: 'Child Sign-In Suspended',
  CHILD_AUTH_UNSUSPENDED: 'Child Sign-In Restored',
  CHILD_AUTH_RECOVERY_DISPATCHED: 'Guardian Recovery Email Dispatched',
  ASSIGNMENT_CREATED: 'Activity Assigned',
  ASSIGNMENT_UPDATED: 'Assignment Updated',
  ASSIGNMENT_REMOVED: 'Assignment Removed',
  GOAL_CREATED: 'Goal Created',
  GOAL_UPDATED: 'Goal Updated',
};

export default function LearnerAuditLogPanel({
  targetChildId = '',
  refreshTrigger = 0,
  onClearTargetFilter = null,
}) {
  const [logs, setLogs] = useState([]);
  const [actionFilter, setActionFilter] = useState('');
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setErrorMsg('');
    try {
      const data = await fetchAuditLogs(targetChildId, actionFilter);
      setLogs(Array.isArray(data) ? data : []);
    } catch (err) {
      setErrorMsg(err.message || 'Unable to load administrative audit logs.');
    } finally {
      setLoading(false);
    }
  }, [targetChildId, actionFilter]);

  useEffect(() => {
    loadLogs();
  }, [loadLogs, refreshTrigger]);

  return (
    <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs mb-8">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-5 pb-4 border-b border-slate-100">
        <div>
          <h2 className="text-xl font-black text-slate-900 flex items-center space-x-2">
            <FileText className="w-5 h-5 text-slate-700" />
            <span>Operational Audit Logs</span>
            {targetChildId && (
              <span className="ml-2 bg-blue-50 text-blue-700 border border-blue-200 text-xs font-mono font-bold px-2.5 py-0.5 rounded-full">
                Learner: {targetChildId}
              </span>
            )}
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Privacy-safe administrative event history (operational metadata only; sensitive personal and clinical values excluded).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {targetChildId && onClearTargetFilter && (
            <button
              type="button"
              onClick={onClearTargetFilter}
              className="text-xs font-bold text-blue-700 bg-blue-50 hover:bg-blue-100 px-3 py-2 rounded-xl border border-blue-200"
            >
              Show All Learners
            </button>
          )}
          <select
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
            className="text-xs font-bold text-slate-700 bg-slate-50 border border-slate-200 rounded-xl px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500"
            aria-label="Filter audit logs by action"
          >
            <option value="">All Actions</option>
            <option value="LEARNER_CREATED">LEARNER_CREATED</option>
            <option value="PROFILE_UPDATED">PROFILE_UPDATED</option>
            <option value="ASSIGNMENTS_UPDATED">ASSIGNMENTS_UPDATED</option>
            <option value="LEARNER_DEACTIVATED">LEARNER_DEACTIVATED</option>
            <option value="LEARNER_REACTIVATED">LEARNER_REACTIVATED</option>
            <option value="CHILD_AUTH_PROVISIONED">CHILD_AUTH_PROVISIONED</option>
            <option value="CHILD_AUTH_RECONCILED">CHILD_AUTH_RECONCILED</option>
            <option value="CHILD_AUTH_ACTIVATED">CHILD_AUTH_ACTIVATED</option>
            <option value="CHILD_AUTH_SUSPENDED">CHILD_AUTH_SUSPENDED</option>
            <option value="CHILD_AUTH_UNSUSPENDED">CHILD_AUTH_UNSUSPENDED</option>
            <option value="CHILD_AUTH_RECOVERY_DISPATCHED">CHILD_AUTH_RECOVERY_DISPATCHED</option>
            <option value="ASSIGNMENT_CREATED">ASSIGNMENT_CREATED</option>
            <option value="ASSIGNMENT_UPDATED">ASSIGNMENT_UPDATED</option>
            <option value="ASSIGNMENT_REMOVED">ASSIGNMENT_REMOVED</option>
            <option value="GOAL_CREATED">GOAL_CREATED</option>
            <option value="GOAL_UPDATED">GOAL_UPDATED</option>
          </select>
          <button
            type="button"
            onClick={loadLogs}
            disabled={loading}
            className="inline-flex items-center space-x-1.5 text-xs font-bold text-slate-600 bg-slate-100 hover:bg-slate-200 px-3 py-2 rounded-xl transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="mb-4 bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-2xl text-xs font-medium flex items-start space-x-2.5">
          <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
          <span>{errorMsg}</span>
        </div>
      )}

      {loading && logs.length === 0 ? (
        <div className="py-10 text-center text-slate-400 flex flex-col items-center space-y-2">
          <Loader2 className="w-6 h-6 animate-spin text-blue-600" />
          <span className="text-xs font-semibold">Loading audit logs...</span>
        </div>
      ) : logs.length === 0 ? (
        <div className="py-8 text-center text-slate-500 bg-slate-50 rounded-2xl border border-dashed border-slate-200">
          <ShieldAlert className="w-7 h-7 mx-auto text-slate-400 mb-2" />
          <p className="text-sm font-bold text-slate-700">No Audit Events Recorded</p>
          <p className="text-xs text-slate-500 mt-0.5">
            Administrative learner creations, edits, reassignments, and status changes will appear here.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 font-black uppercase text-slate-400">
              <tr>
                <th className="pb-3 pr-3">Timestamp</th>
                <th className="pb-3 pr-3">Action</th>
                <th className="pb-3 pr-3">Target Learner</th>
                <th className="pb-3 pr-3">Actor</th>
                <th className="pb-3 pr-3">Changed Fields &amp; Transitions</th>
                <th className="pb-3">Operational Reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {logs.map((log) => {
                const badgeClass =
                  ACTION_BADGES[log.action] || 'bg-slate-100 text-slate-700 border-slate-200';
                const ts = log.timestamp
                  ? new Date(log.timestamp * 1000).toLocaleString()
                  : 'Unknown';
                const hasFields = Array.isArray(log.changed_fields) && log.changed_fields.length > 0;
                const hasTransitions =
                  log.assignment_changes && Object.keys(log.assignment_changes).length > 0;
                const reasonLabel = log.reason ? REASON_LABELS[log.reason] || log.reason : null;

                return (
                  <tr key={log.audit_id}>
                    <td className="py-3 pr-3 text-slate-500 whitespace-nowrap">{ts}</td>
                    <td className="py-3 pr-3 whitespace-nowrap">
                      <span
                        className={`font-extrabold px-2.5 py-0.5 rounded-full border ${badgeClass}`}
                      >
                        {log.action}
                      </span>
                    </td>
                    <td className="py-3 pr-3 whitespace-nowrap">
                      <div className="font-mono font-bold text-slate-800">{log.target_id}</div>
                      {log.target_type && (
                        <div className="text-[10px] text-slate-400">{log.target_type}</div>
                      )}
                    </td>
                    <td className="py-3 pr-3 whitespace-nowrap">
                      <span className="font-mono text-slate-700">{log.actor_user_id}</span>
                      <span className="ml-1.5 text-[10px] uppercase font-bold text-slate-400">
                        ({log.actor_role})
                      </span>
                    </td>
                    <td className="py-3 pr-3 text-slate-600">
                      {hasFields && (
                        <div className="font-mono text-[11px] text-slate-700">
                          Fields: {log.changed_fields.join(', ')}
                        </div>
                      )}
                      {hasTransitions &&
                        Object.entries(log.assignment_changes).map(([field, diff]) => (
                          <div key={field} className="text-[11px] text-slate-500 font-mono">
                            {field}: {String(diff?.old ?? 'none')} → {String(diff?.new ?? 'none')}
                          </div>
                        ))}
                      {!hasFields && !hasTransitions && <span>—</span>}
                    </td>
                    <td className="py-3 text-slate-600 whitespace-nowrap">
                      {reasonLabel ? (
                        <div>
                          <div className="font-semibold text-slate-700">{reasonLabel}</div>
                          {reasonLabel !== log.reason && (
                            <div className="font-mono text-[10px] text-slate-400">{log.reason}</div>
                          )}
                        </div>
                      ) : (
                        '—'
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

