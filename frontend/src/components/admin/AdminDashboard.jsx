import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useAuth } from '../../context/AuthContext';
import { fetchUsers, fetchChildren, fetchActivities, fetchAdminOverviewReport } from '../../services/api';
import { eventStream, createDebouncedInvalidator } from '../../services/eventStream';
import { ShieldCheck, Users, Server, Database, CheckCircle2, BarChart3, AlertTriangle } from 'lucide-react';
import RegistrationRequestsSection from './RegistrationRequestsSection';
import LearnerManagementSection from './LearnerManagementSection';
import LearnerAuditLogPanel from './LearnerAuditLogPanel';
import {
  SessionSummaryCards,
  ReportDateFilter,
  ActivityHistoryTable,
  ProgressTrendChart,
  LoadingSkeleton,
  EmptyReportState,
  formatAccuracyPercent,
  formatDurationSeconds,
  getActivityLabel,
} from '../common/reporting';

export default function AdminDashboard() {
  const { currentUser } = useAuth();
  const [users, setUsers] = useState([]);
  const [childrenList, setChildrenList] = useState([]);
  const [activities, setActivities] = useState([]);
  const [auditTargetChildId, setAuditTargetChildId] = useState('');
  const [auditRefreshTrigger, setAuditRefreshTrigger] = useState(0);

  const [overviewReport, setOverviewReport] = useState(null);
  const [reportLoading, setReportLoading] = useState(true);
  const [reportError, setReportError] = useState('');
  const [reportFilters, setReportFilters] = useState({
    date_from: '',
    date_to: '',
    activity_id: '',
    status: '',
    child_id: '',
  });

  const loadAdminReport = useCallback(async (filtersToApply = reportFilters) => {
    setReportLoading(true);
    setReportError('');
    try {
      const data = await fetchAdminOverviewReport(filtersToApply);
      setOverviewReport(data);
    } catch (err) {
      setOverviewReport(null);
      setReportError(err.message || 'Unable to load platform activity report.');
    } finally {
      setReportLoading(false);
    }
  }, [reportFilters]);

  useEffect(() => {
    loadAdminData();
  }, []);

  useEffect(() => {
    loadAdminReport(reportFilters);
  }, [reportFilters, loadAdminReport]);

  useEffect(() => {
    const onFocus = () => {
      loadAdminReport(reportFilters);
    };
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('focus', onFocus);
      return () => window.removeEventListener('focus', onFocus);
    }
    return undefined;
  }, [reportFilters, loadAdminReport]);

  // Phase 2B.7.3: Real-Time SSE Stream Invalidation
  const reportFiltersRef = useRef(reportFilters);
  reportFiltersRef.current = reportFilters;

  useEffect(() => {
    if (currentUser?.role !== 'admin') return;

    const invalidator = createDebouncedInvalidator(() => {
      loadAdminReport(reportFiltersRef.current);
    }, 400);

    const unsubscribe = eventStream.subscribe((event) => {
      const type = event?.event;
      if (
        type !== 'learner_progress_updated' &&
        type !== 'learner_session_ended' &&
        type !== 'stream_reconnected'
      ) {
        return;
      }
      // Platform admin aggregates all learners
      invalidator();
    });

    return () => {
      unsubscribe();
      invalidator.cancel();
    };
  }, [currentUser?.role, loadAdminReport]);

  const loadAdminData = async () => {
    const [u, c, a] = await Promise.all([
      fetchUsers().catch(() => []),
      fetchChildren('', '', false).catch(() => []),
      fetchActivities().catch(() => []),
    ]);
    setUsers(Array.isArray(u) ? u : []);
    setChildrenList(Array.isArray(c) ? c : []);
    setActivities(Array.isArray(a) ? a : []);
  };

  const handleRosterUpdated = async () => {
    await loadAdminData();
    setAuditRefreshTrigger((n) => n + 1);
  };

  return (
    <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8">
      
      {/* Top Banner */}
      <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-xs mb-8 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="inline-flex items-center space-x-2 bg-slate-100 text-slate-700 px-3 py-1 rounded-full text-xs font-bold mb-1">
            <ShieldCheck className="w-4 h-4 text-blue-600" />
            <span>Centre Administration • System Scoped</span>
          </div>
          <h1 className="text-2xl sm:text-3xl font-black text-slate-900">
            System Administration
          </h1>
          <p className="text-sm text-slate-500 mt-0.5">
            Manage user provisioning, audit content banks, and verify platform health.
          </p>
        </div>
        <div className="bg-slate-50 border border-slate-200 text-slate-600 px-4 py-2 rounded-2xl text-xs font-semibold max-w-xs">
          Role Scope: Essential user management and system integrity monitoring (Section 12 compliant).
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-8">
        <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs">
          <span className="text-xs font-bold uppercase text-slate-400">Total Registered Users</span>
          <p className="text-3xl font-black text-slate-900 mt-2">{users.length}</p>
          <span className="text-xs text-blue-600 font-bold mt-1 inline-block">Across 5 stakeholder roles</span>
        </div>
        <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs">
          <span className="text-xs font-bold uppercase text-slate-400">Active Enrolled Learners</span>
          <p className="text-3xl font-black text-emerald-600 mt-2">{childrenList.length}</p>
          <span className="text-xs text-slate-500 font-medium mt-1 inline-block">With structured support profiles</span>
        </div>
        <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs">
          <span className="text-xs font-bold uppercase text-slate-400">Active Learning Modules</span>
          <p className="text-3xl font-black text-purple-600 mt-2">{activities.length}</p>
          <span className="text-xs text-slate-500 font-medium mt-1 inline-block">With sub-level variations</span>
        </div>
      </div>

      {/* Central Learner Management System (Phase 2) */}
      <LearnerManagementSection
        users={users}
        onRosterUpdated={handleRosterUpdated}
        onViewAuditForChild={(childId) => setAuditTargetChildId(childId)}
      />

      {/* Registration Requests Section (Phase 2) */}
      <RegistrationRequestsSection onUserApproved={loadAdminData} />

      {/* Operational Audit Logs (Phase 2) */}
      <LearnerAuditLogPanel
        targetChildId={auditTargetChildId}
        refreshTrigger={auditRefreshTrigger}
        onClearTargetFilter={() => setAuditTargetChildId('')}
      />

      {/* Platform Activity & Session Reporting (Phase 4 Step 5) */}
      <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs mb-8 space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-xl font-black text-slate-900 flex items-center space-x-2">
              <BarChart3 className="w-5 h-5 text-teal-600" />
              <span>Platform Activity & Session Reporting</span>
            </h2>
            <p className="text-xs text-slate-500 mt-1">
              Aggregate operational usage across sessions and completed attempts. Clinical observations and learner support categories are excluded for privacy.
            </p>
          </div>
          {overviewReport?.learner_counts && (
            <div className="flex flex-wrap gap-2 text-xs font-bold">
              <span className="px-3 py-1 rounded-full bg-slate-100 text-slate-700">
                Active Learners: {overviewReport.learner_counts.active_learners}
              </span>
              <span className="px-3 py-1 rounded-full bg-slate-100 text-slate-500">
                Inactive: {overviewReport.learner_counts.inactive_learners}
              </span>
              <span className="px-3 py-1 rounded-full bg-teal-50 text-teal-800 border border-teal-200">
                Practicing in Range: {overviewReport.learner_counts.learners_with_recorded_activity}
              </span>
            </div>
          )}
        </div>

        <ReportDateFilter
          filters={reportFilters}
          onChange={setReportFilters}
          onReset={() =>
            setReportFilters({
              date_from: '',
              date_to: '',
              activity_id: '',
              status: '',
              child_id: '',
            })
          }
          onRefresh={() => loadAdminReport(reportFilters)}
          loading={reportLoading}
          showActivityFilter
          showStatusFilter
          learnerOptions={overviewReport?.learner_options || []}
        />

        {reportLoading ? (
          <LoadingSkeleton cards={4} rows={4} />
        ) : reportError ? (
          <div className="bg-rose-50 border border-rose-200 rounded-2xl p-4 flex items-center justify-between gap-3 text-rose-800 text-sm">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-5 h-5 shrink-0" />
              <span>{reportError}</span>
            </div>
            <button
              type="button"
              onClick={() => loadAdminReport(reportFilters)}
              className="px-3 py-1.5 rounded-xl bg-rose-700 text-white text-xs font-bold shrink-0"
            >
              Retry
            </button>
          </div>
        ) : !overviewReport ? (
          <EmptyReportState title="Overview report unavailable" />
        ) : (
          <div className="space-y-6">
            <SessionSummaryCards
              sessionSummary={overviewReport.session_summary}
              attemptSummary={overviewReport.attempt_summary}
            />

            {/* Activity Usage Summary */}
            <div className="bg-slate-50 rounded-2xl border border-slate-200 p-5">
              <h3 className="text-sm font-black text-slate-800 uppercase tracking-wide mb-3">
                Activity Usage Breakdown
              </h3>
              {Array.isArray(overviewReport.activity_usage) && overviewReport.activity_usage.length > 0 ? (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {overviewReport.activity_usage.map((row) => (
                    <div
                      key={row.activity_id}
                      className="bg-white rounded-xl border border-slate-200 p-3.5 space-y-1.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-slate-800 text-sm">
                          {getActivityLabel(row.activity_id, row.activity_label)}
                        </span>
                        <span className="text-xs font-bold text-teal-700 bg-teal-50 px-2 py-0.5 rounded-full">
                          {row.distinct_learners_count ?? 0} learner{(row.distinct_learners_count ?? 0) === 1 ? '' : 's'}
                        </span>
                      </div>
                      <div className="text-xs text-slate-600 flex flex-wrap gap-x-3 gap-y-1">
                        <span>{row.completed_sessions} completed</span>
                        <span>{(row.abandoned_sessions || 0) + (row.interrupted_sessions || 0)} incomplete</span>
                        <span>Avg: {formatAccuracyPercent(row.average_accuracy, '—')}</span>
                        <span>{formatDurationSeconds(row.total_active_duration_seconds)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <EmptyReportState
                  title="No activity usage matching filters"
                  description="Adjust filters or wait for learners to complete activities."
                  compact
                />
              )}
            </div>

            <ProgressTrendChart
              dailyData={overviewReport.daily_activity || []}
              title="System-Wide Daily Activity Trend"
              subtitle="Aggregate completed vs. incomplete sessions and active practice duration."
            />

            <div>
              <h3 className="text-sm font-black text-slate-800 uppercase tracking-wide mb-3">
                Recent Platform Activity (Privacy-Safe)
              </h3>
              <ActivityHistoryTable
                sessions={overviewReport.recent_platform_activity || []}
                showLearnerColumn
                maxRows={30}
                emptyTitle="No sessions match current filters"
                emptyDescription="Try clearing filters or selecting a wider date range."
              />
            </div>
          </div>
        )}
      </div>

      {/* Users Audit Table */}
      <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs mb-8">
        <h2 className="text-xl font-black text-slate-900 mb-4 flex items-center space-x-2">
          <Users className="w-5 h-5 text-blue-600" />
          <span>User Accounts & Roles</span>
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs font-black uppercase text-slate-400">
              <tr>
                <th className="pb-3">User ID</th>
                <th className="pb-3">Full Name</th>
                <th className="pb-3">Assigned Role</th>
                <th className="pb-3">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {users.map((u) => (
                <tr key={u.user_id}>
                  <td className="py-3 font-mono text-xs text-slate-500">{u.user_id}</td>
                  <td className="py-3 font-bold text-slate-900">{u.full_name}</td>
                  <td className="py-3">
                    <span className="bg-blue-50 text-blue-700 font-extrabold text-xs px-2.5 py-1 rounded-full uppercase">
                      {u.role}
                    </span>
                  </td>
                  <td className="py-3">
                    <span className="inline-flex items-center space-x-1 text-emerald-600 font-bold text-xs">
                      <CheckCircle2 className="w-4 h-4" />
                      <span>Active</span>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* System Engine Status */}
      <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs">
        <h2 className="text-xl font-black text-slate-900 mb-4 flex items-center space-x-2">
          <Server className="w-5 h-5 text-emerald-600" />
          <span>System & Subservice Integrity</span>
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="p-4 bg-slate-50 rounded-2xl border border-slate-200 flex items-center justify-between">
            <div>
              <h4 className="font-bold text-slate-900">Python FastAPI Service</h4>
              <p className="text-xs text-slate-500">REST API & Rule-Based Recommendation Engine</p>
            </div>
            <span className="bg-emerald-100 text-emerald-800 text-xs font-bold px-3 py-1 rounded-full">
              Operational
            </span>
          </div>
          <div className="p-4 bg-slate-50 rounded-2xl border border-slate-200 flex items-center justify-between">
            <div>
              <h4 className="font-bold text-slate-900">OpenCV Vision Engine</h4>
              <p className="text-xs text-slate-500">Geometric Contour & Path Deviation Analysis</p>
            </div>
            <span className="bg-emerald-100 text-emerald-800 text-xs font-bold px-3 py-1 rounded-full">
              Operational
            </span>
          </div>
        </div>
      </div>

    </div>
  );
}
