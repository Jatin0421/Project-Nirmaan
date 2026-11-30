import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useAuth } from '../../context/AuthContext';
import {
  fetchChildren,
  fetchChildReport
} from '../../services/api';
import { Heart, Sparkles, Smile, Award, AlertTriangle, Users } from 'lucide-react';
import LearnerAssignmentsPanel from '../common/LearnerAssignmentsPanel';
import { eventStream, createDebouncedInvalidator } from '../../services/eventStream';
import {
  SessionSummaryCards,
  ReportDateFilter,
  ActivityHistoryTable,
  SkillPerformanceChart,
  ProgressTrendChart,
  EmptyReportState,
  LoadingSkeleton,
  formatAccuracyPercent,
  formatDurationSeconds,
} from '../common/reporting';

export default function ParentDashboard() {
  const { currentUser } = useAuth();
  const [linkedChildren, setLinkedChildren] = useState([]);
  const [selectedChild, setSelectedChild] = useState(null);
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [reportLoading, setReportLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [reportError, setReportError] = useState('');
  const [filters, setFilters] = useState({
    date_from: '',
    date_to: '',
    activity_id: '',
  });
  const reqIdRef = useRef(0);

  const loadReportForChild = useCallback(async (childId, activeFilters = filters) => {
    if (!childId) return;
    const reqId = ++reqIdRef.current;
    setReportLoading(true);
    setReportError('');
    try {
      const data = await fetchChildReport(childId, activeFilters);
      if (reqId === reqIdRef.current) {
        setReport(data);
      }
    } catch (error) {
      if (reqId === reqIdRef.current) {
        setReport(null);
        setReportError(error.message || 'Unable to load child progress report.');
      }
    } finally {
      if (reqId === reqIdRef.current) {
        setReportLoading(false);
      }
    }
  }, [filters]);

  useEffect(() => {
    let active = true;

    const loadInitial = async () => {
      setLoading(true);
      setLoadError('');
      setReport(null);
      setSelectedChild(null);
      setLinkedChildren([]);

      try {
        if (!currentUser?.user_id) {
          throw new Error('Parent profile is not available.');
        }

        const children = await fetchChildren('parent', currentUser.user_id);
        if (!active) return;

        const validChildren = Array.isArray(children) ? children : [];
        if (!validChildren.length) {
          throw new Error(
            'No learner is linked to this parent account. Please contact your administrator.'
          );
        }

        setLinkedChildren(validChildren);
        setSelectedChild(validChildren[0]);
      } catch (error) {
        console.error('[Parent Dashboard]', error);
        if (active) {
          setLoadError(error.message || 'Unable to load linked learners.');
        }
      } finally {
        if (active) setLoading(false);
      }
    };

    loadInitial();
    return () => {
      active = false;
    };
  }, [currentUser?.user_id]);

  useEffect(() => {
    if (selectedChild?.child_id) {
      loadReportForChild(selectedChild.child_id, filters);
    }
  }, [selectedChild?.child_id, filters, loadReportForChild]);

  useEffect(() => {
    const onFocus = () => {
      if (selectedChild?.child_id) {
        loadReportForChild(selectedChild.child_id, filters);
      }
    };
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('focus', onFocus);
      return () => window.removeEventListener('focus', onFocus);
    }
    return undefined;
  }, [selectedChild?.child_id, filters, loadReportForChild]);

  // Phase 2B.7.3: Real-Time SSE Stream Invalidation
  const selectedChildRef = useRef(selectedChild);
  selectedChildRef.current = selectedChild;
  const filtersRef = useRef(filters);
  filtersRef.current = filters;

  useEffect(() => {
    if (currentUser?.role !== 'parent') return;

    const invalidator = createDebouncedInvalidator(() => {
      if (selectedChildRef.current?.child_id) {
        loadReportForChild(selectedChildRef.current.child_id, filtersRef.current);
      }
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
      const eventChildId = event.data?.child_id;
      if (!eventChildId || eventChildId === selectedChildRef.current?.child_id) {
        invalidator();
      }
    });

    return () => {
      unsubscribe();
      invalidator.cancel();
    };
  }, [currentUser?.role, loadReportForChild]);

  return (
    <div className="max-w-5xl mx-auto p-4 sm:p-6 lg:p-8">

      {/* Warm Parent Greeting Banner */}
      <div className="bg-gradient-to-r from-emerald-600 to-teal-600 rounded-3xl p-6 sm:p-8 text-white mb-6 shadow-md">
        <div className="inline-flex items-center space-x-2 bg-white/20 backdrop-blur-xs px-3 py-1 rounded-full text-xs font-bold mb-2">
          <Heart className="w-4 h-4 text-emerald-200 fill-current" />
          <span>Parent & Family Portal</span>
        </div>
        <h1 className="text-2xl sm:text-3xl font-black">
          Welcome, {currentUser?.full_name || 'Parent'}
        </h1>
        <p className="text-emerald-100 text-sm sm:text-base mt-1 font-medium">
          Follow {selectedChild?.name || "your child's"} supportive practice journey, completed milestones, and home encouragement from educators.
        </p>

        {linkedChildren.length > 1 && (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-bold text-emerald-100">
              <Users className="w-4 h-4" /> Viewing learner:
            </span>
            {linkedChildren.map((child) => {
              const active = selectedChild?.child_id === child.child_id;
              return (
                <button
                  type="button"
                  key={child.child_id}
                  onClick={() => setSelectedChild(child)}
                  className={`px-3 py-1.5 rounded-xl text-xs font-bold transition ${
                    active
                      ? 'bg-white text-emerald-800 shadow-xs'
                      : 'bg-white/15 text-white hover:bg-white/25'
                  }`}
                >
                  {child.name}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {loading ? (
        <LoadingSkeleton cards={4} rows={3} />
      ) : loadError ? (
        <div className="bg-rose-50 border border-rose-200 rounded-3xl p-6 text-rose-800 text-center">
          <p className="font-bold">{loadError}</p>
        </div>
      ) : (
        <div className="space-y-6">
          <ReportDateFilter
            filters={filters}
            onChange={setFilters}
            onReset={() => setFilters({ date_from: '', date_to: '', activity_id: '' })}
            onRefresh={() => loadReportForChild(selectedChild?.child_id, filters)}
            loading={reportLoading}
            showActivityFilter
          />

          {reportLoading ? (
            <LoadingSkeleton cards={4} rows={3} />
          ) : reportError ? (
            <div className="bg-rose-50 border border-rose-200 rounded-3xl p-5 flex items-center justify-between gap-3 text-rose-800 text-sm">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-5 h-5 shrink-0" />
                <span>{reportError}</span>
              </div>
              <button
                type="button"
                onClick={() => loadReportForChild(selectedChild?.child_id, filters)}
                className="px-3.5 py-1.5 rounded-xl bg-rose-700 text-white text-xs font-bold shrink-0"
              >
                Retry
              </button>
            </div>
          ) : report ? (
            <>
              {/* Authoritative Summary Progress Cards */}
              <SessionSummaryCards
                sessionSummary={report.session_summary}
                attemptSummary={report.attempt_summary}
                totalPracticeSeconds={report.summary?.total_practice_seconds}
                accentLabel="Completed attempts"
              />

              {/* Skills & Daily Practice Charts */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <SkillPerformanceChart
                  skillsBreakdown={report.skills_breakdown || {}}
                  title="Areas Practiced"
                  subtitle="Supportive view of completed attempts per skill area."
                />
                <ProgressTrendChart
                  dailyData={report.daily_practice || []}
                  title="Recent Practice Days"
                  subtitle="Activities completed and time practiced over recent days."
                />
              </div>

              {/* Activity Sessions & Statuses */}
              <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs space-y-4">
                <div>
                  <h2 className="text-xl font-black text-slate-900 flex items-center space-x-2">
                    <Sparkles className="w-5 h-5 text-emerald-600" />
                    <span>{selectedChild?.name || "Your Child"}'s Activity History</span>
                  </h2>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Shows completed sessions as well as activities that were paused early or still in progress.
                  </p>
                </div>
                <ActivityHistoryTable
                  sessions={report.recent_sessions || []}
                  childFriendly
                  maxRows={15}
                  emptyTitle="No sessions recorded in this period"
                  emptyDescription="Practice sessions will appear here once activities are started or completed."
                />
              </div>

              {/* Evidence-Based Milestones */}
              <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs">
                <h2 className="text-xl font-black text-slate-900 mb-3 flex items-center space-x-2">
                  <Award className="w-5 h-5 text-amber-500" />
                  <span>Practice Milestones Achieved</span>
                </h2>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                  {(report.milestones || []).map((m) => (
                    <div
                      key={m.id}
                      className={`p-4 rounded-2xl border ${
                        m.earned
                          ? 'bg-amber-50 border-amber-200 text-amber-950'
                          : 'bg-slate-50 border-slate-200 text-slate-500'
                      }`}
                    >
                      <div className="flex items-center justify-between text-xs font-bold mb-1">
                        <span>{m.earned ? '🌟 Earned' : 'In Progress'}</span>
                        <span>{m.current_value} / {m.target_value}</span>
                      </div>
                      <p className="font-bold text-sm text-slate-900">{m.title}</p>
                      <p className="text-xs mt-1">{m.description}</p>
                    </div>
                  ))}
                </div>
              </div>

              {/* Phase 3 Read-Only Assigned Practice Plan & Goals */}
              {selectedChild && (
                <LearnerAssignmentsPanel child={selectedChild} readOnly />
              )}

              {/* Teacher & Therapist Notes for Home */}
              <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs">
                <h2 className="text-xl font-black text-slate-900 mb-4 flex items-center space-x-2">
                  <Smile className="w-5 h-5 text-blue-600" />
                  <span>Educator & Therapist Encouragement</span>
                </h2>
                {Array.isArray(report.qualitative_assessments) && report.qualitative_assessments.length > 0 ? (
                  <div className="space-y-4">
                    {report.qualitative_assessments.map((asmt) => (
                      <div
                        key={asmt.assessment_id}
                        className="p-5 rounded-2xl bg-slate-50 border border-slate-200"
                      >
                        <div className="flex items-center justify-between mb-2">
                          <span className="text-xs font-black uppercase text-blue-700 bg-blue-100 px-2.5 py-0.5 rounded-full">
                            Note from {asmt.evaluator_role === 'teacher' ? 'Special Educator' : 'Therapist'}
                          </span>
                          <span className="text-xs text-slate-400 font-medium">Educator/Therapist Note</span>
                        </div>
                        {asmt.behavioral_observations && (
                          <p className="text-sm text-slate-700 font-medium readable-text mb-2">
                            "{asmt.behavioral_observations}"
                          </p>
                        )}
                        {asmt.intervention_notes && (
                          <div className="text-xs text-emerald-800 bg-emerald-50 p-2.5 rounded-xl border border-emerald-200">
                            <strong>Home Practice Suggestion:</strong> {asmt.intervention_notes}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyReportState
                    title="No educator notes yet"
                    description="Observations and supportive home practice suggestions from teachers or therapists will appear here."
                    compact
                  />
                )}
              </div>

              {/* Completed Attempts Reference (null-safe) */}
              {Array.isArray(report.recent_attempts) && report.recent_attempts.length > 0 && (
                <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs">
                  <h2 className="text-lg font-black text-slate-900 mb-3">
                    Recent Completed Practice Results
                  </h2>
                  <div className="divide-y divide-slate-100">
                    {report.recent_attempts.slice(0, 6).map((att) => (
                      <div key={att.attempt_id} className="py-3 flex items-center justify-between gap-2">
                        <div>
                          <p className="font-bold text-slate-800 text-sm">
                            {att.skill.replace(/_/g, ' ')}
                          </p>
                          <p className="text-xs text-slate-500">
                            {att.level} · Duration: {formatDurationSeconds(att.time_spent_seconds)}
                          </p>
                        </div>
                        <span className="bg-emerald-50 text-emerald-700 border border-emerald-200 px-3 py-1 rounded-xl font-black text-xs">
                          {formatAccuracyPercent(att.accuracy, 'Completed')} Accuracy
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <EmptyReportState title="No child progress report available" />
          )}
        </div>
      )}
    </div>
  );
}
