
import React, { useState, useEffect, useRef, useCallback } from 'react';
import { useAuth } from '../../context/AuthContext';
import {
  fetchChildren,
  fetchChildReport,
  submitAssessment
} from '../../services/api';

import {
  Activity,
  Target,
  Sparkles,
  CheckCircle2,
  Eye,
  AlertTriangle,
  FileText,
} from 'lucide-react';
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
  formatDateTime,
} from '../common/reporting';

export default function TherapistDashboard() {
  const { currentUser } = useAuth();

  // Main states
  const [childrenList, setChildrenList] = useState([]);
  const [selectedChild, setSelectedChild] = useState(null);
  const [childReport, setChildReport] = useState(null);

  const [clinicalNotes, setClinicalNotes] = useState('');
  const [savedSuccess, setSavedSuccess] = useState(false);

  // Loading and error states
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');

  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState('');

  const [savingNote, setSavingNote] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [filters, setFilters] = useState({
    date_from: '',
    date_to: '',
    activity_id: '',
  });

  // Prevent outdated report requests from overwriting newer selections
  const reportRequestId = useRef(0);

  const fetchReportForLearner = useCallback(async (childId, activeFilters = filters) => {
    if (!childId) return;
    const requestId = ++reportRequestId.current;
    setReportLoading(true);
    setReportError('');
    try {
      const report = await fetchChildReport(childId, activeFilters);
      if (!report) {
        throw new Error('Learner report data is unavailable.');
      }
      if (requestId === reportRequestId.current) {
        setChildReport(report);
        setReportError('');
      }
    } catch (error) {
      if (requestId === reportRequestId.current) {
        setChildReport(null);
        setReportError(error.message || 'Unable to load learner report.');
      }
    } finally {
      if (requestId === reportRequestId.current) {
        setReportLoading(false);
      }
    }
  }, [filters]);

  // Load therapist's assigned learners
  useEffect(() => {
    let active = true;

    const loadTherapistData = async () => {
      setLoading(true);
      setLoadError('');
      setReportError('');
      setChildrenList([]);
      setSelectedChild(null);
      setChildReport(null);
      setReportLoading(false);

      try {
        if (!currentUser?.user_id) {
          throw new Error('Therapist profile is not available.');
        }

        const list = await fetchChildren('therapist', currentUser.user_id);
        if (!active) return;

        const validList = Array.isArray(list) ? list : [];
        setChildrenList(validList);

        if (validList.length === 0) {
          throw new Error(
            'No learners are assigned to your therapist account. Please ask your administrator to assign learners.'
          );
        }

        const child = validList[0];
        setSelectedChild(child);
      } catch (error) {
        console.error('[Therapist Dashboard]', error);
        if (active) {
          setChildrenList([]);
          setSelectedChild(null);
          setChildReport(null);
          setLoadError(error.message || 'Unable to load assigned learners.');
        }
      } finally {
        if (active) setLoading(false);
      }
    };

    loadTherapistData();
    return () => {
      active = false;
      reportRequestId.current += 1;
    };
  }, [currentUser?.user_id]);

  useEffect(() => {
    if (selectedChild?.child_id) {
      fetchReportForLearner(selectedChild.child_id, filters);
    }
  }, [selectedChild?.child_id, filters, fetchReportForLearner]);

  useEffect(() => {
    const onFocus = () => {
      if (selectedChild?.child_id) {
        fetchReportForLearner(selectedChild.child_id, filters);
      }
    };
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('focus', onFocus);
      return () => window.removeEventListener('focus', onFocus);
    }
    return undefined;
  }, [selectedChild?.child_id, filters, fetchReportForLearner]);

  // Phase 2B.7.3: Real-Time SSE Stream Invalidation
  const selectedChildRef = useRef(selectedChild);
  selectedChildRef.current = selectedChild;
  const filtersRef = useRef(filters);
  filtersRef.current = filters;

  useEffect(() => {
    if (currentUser?.role !== 'therapist') return;

    const invalidator = createDebouncedInvalidator(() => {
      if (selectedChildRef.current?.child_id) {
        fetchReportForLearner(selectedChildRef.current.child_id, filtersRef.current);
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
  }, [currentUser?.role, fetchReportForLearner]);

  // Select a learner and load their individual report
  const handleSelectChild = async (child) => {
    setSelectedChild(child);
    setChildReport(null);
    setClinicalNotes('');
    setSaveError('');
    setSavedSuccess(false);
  };

  // Save therapy notes
  const handleSaveNotes = async () => {
    if (savingNote) return;
    if (!selectedChild || !clinicalNotes.trim()) {
      setSaveError(
        'Please select a learner and enter therapy notes.'
      );
      return;
    }

    if (!currentUser?.user_id) {
      setSaveError('Therapist profile is not available.');
      return;
    }

    const childToSave = selectedChild;

    setSavingNote(true);
    setSaveError('');
    setSavedSuccess(false);

    try {
      const saved = await submitAssessment({
        child_id: childToSave.child_id,
        evaluator_id: currentUser.user_id,
        evaluator_role: 'therapist',
        skill: 'REHABILITATION_INTERVENTION',
        // In the professional clinical notes workflow, rubric scores are omitted (null)
        // so that no artificial or unassessed quantitative scores are stored.
        behavioral_observations: '',
        intervention_notes: clinicalNotes.trim(),
      });
      if (!saved || saved.status === 'error') {
        throw new Error(saved?.message || 'Unable to save therapy note.');
      }

      setSavedSuccess(true);
      setClinicalNotes('');

      // Refresh the same learner's report after successful saving
      await fetchReportForLearner(childToSave.child_id, filters);

    } catch (error) {
      console.error('[Therapist Dashboard] Save error:', error);

      setSaveError(
        error.message || 'Unable to save therapy note.'
      );

    } finally {
      setSavingNote(false);
    }
  };

  return (
    <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8">

      {/* Top Banner */}
      <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-xs mb-8 flex flex-col md:flex-row md:items-center justify-between gap-4">

        <div>
          <div className="inline-flex items-center space-x-2 bg-purple-50 text-purple-700 px-3 py-1 rounded-full text-xs font-bold mb-1">
            <Activity className="w-4 h-4" />
            <span>Therapy & Rehabilitation Portal</span>
          </div>

          <h1 className="text-2xl sm:text-3xl font-black text-slate-900">
            Therapist Workspace • {currentUser?.full_name || 'Therapist'}
          </h1>

          <p className="text-sm text-slate-500 mt-0.5">
            Evaluate motor-control contour accuracy, visual tracking
            trends, and occupational rehabilitation milestones.
          </p>
        </div>

        <div className="bg-cyan-50 border border-cyan-200 text-cyan-900 px-4 py-2 rounded-2xl text-xs font-semibold max-w-sm">
          Strict Compliance: Activities are supportive exercises
          under professional guidance; not medical
          diagnostic/curative claims.
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">

        {/* Assigned Learners Column */}
        <div className="space-y-4">

          <h2 className="text-lg font-black text-slate-800 flex items-center space-x-2">
            <Target className="w-5 h-5 text-purple-600" />
            <span>Assigned Learners</span>
          </h2>

          <div className="space-y-3">

            {loading ? (
              <p className="text-slate-400">
                Loading assigned learners...
              </p>
            ) : loadError ? (
              <p className="text-red-500">
                {loadError}
              </p>
            ) : childrenList.length === 0 ? (
              <p className="text-slate-400">
                No assigned learners found.
              </p>
            ) : (
              childrenList.map((child) => {
                const isSelected =
                  selectedChild?.child_id === child.child_id;

                return (
                  <button
                    type="button"
                    key={child.child_id}
                    disabled={savingNote}
                    onClick={() => handleSelectChild(child)}
                    aria-pressed={isSelected}
                    className={`w-full text-left p-5 rounded-3xl border-2 transition-all disabled:opacity-60 ${isSelected
                      ? 'bg-purple-50/50 border-purple-500 shadow-sm'
                      : 'bg-white border-slate-200 hover:border-slate-300'
                      }`}
                  >

                    <div className="flex items-center justify-between">

                      <h3 className="font-extrabold text-slate-900 text-lg">
                        {child.name || 'Unnamed Learner'}
                      </h3>

                      <span className="text-xs bg-slate-100 text-slate-700 font-bold px-2.5 py-1 rounded-full">
                        Age {child.age ?? 'N/A'}
                      </span>

                    </div>

                    <div className="flex flex-wrap gap-1.5 mt-2">

                      {(Array.isArray(child.support_context)
                        ? child.support_context
                        : []
                      ).map((ctx, index) => (
                        <span
                          key={`${ctx}-${index}`}
                          className="text-[11px] font-semibold bg-purple-100 text-purple-800 px-2.5 py-0.5 rounded-full"
                        >
                          {ctx}
                        </span>
                      ))}

                    </div>

                  </button>
                );
              })
            )}

          </div>
        </div>

        {/* Detailed Rehabilitation Observation Column */}
        <div className="lg:col-span-2 space-y-6">
          {selectedChild && !loading && !loadError && (
            <ReportDateFilter
              filters={filters}
              onChange={setFilters}
              onReset={() => setFilters({ date_from: '', date_to: '', activity_id: '' })}
              onRefresh={() => fetchReportForLearner(selectedChild.child_id, filters)}
              loading={reportLoading}
              showActivityFilter
            />
          )}

          {loading ? (
            <LoadingSkeleton cards={4} rows={4} />
          ) : loadError ? (
            <div className="bg-rose-50 border border-rose-200 rounded-3xl p-6 text-rose-800 text-center">
              <p className="font-bold">{loadError}</p>
            </div>
          ) : !selectedChild ? (
            <EmptyReportState title="Select an assigned learner to view rehabilitation progress." />
          ) : reportLoading ? (
            <LoadingSkeleton cards={4} rows={4} />
          ) : reportError ? (
            <div className="bg-rose-50 border border-rose-200 rounded-3xl p-5 flex items-center justify-between gap-3 text-rose-800 text-sm">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-5 h-5 shrink-0" />
                <span>{reportError}</span>
              </div>
              <button
                type="button"
                onClick={() => fetchReportForLearner(selectedChild.child_id, filters)}
                className="px-3.5 py-1.5 rounded-xl bg-rose-700 text-white text-xs font-bold shrink-0"
              >
                Retry
              </button>
            </div>
          ) : !childReport ? (
            <EmptyReportState title="No therapy report is currently available." />
          ) : (
            <>
              {/* Authoritative Summary Banner Separating Telemetry, Therapist Notes, and Rules */}
              <div className="bg-purple-50 border border-purple-200 rounded-2xl p-4 text-xs text-purple-900 leading-relaxed">
                <strong>Non-Diagnostic Telemetry Boundary:</strong> Metrics below separate
                (1) automated objective game telemetry, (2) therapist-entered clinical/functional observations, and (3) rule-based system suggestions.
              </div>

              <SessionSummaryCards
                sessionSummary={childReport.session_summary}
                attemptSummary={childReport.attempt_summary}
                totalPracticeSeconds={childReport.summary?.total_practice_seconds}
              />

              {/* Rehabilitation Goals Banner */}
              <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs">
                <h3 className="text-lg font-black text-slate-800 mb-3">
                  Active Rehabilitation & Motor Goals ({selectedChild.name || 'Learner'})
                </h3>
                <div className="space-y-2">
                  {(Array.isArray(selectedChild.goals) ? selectedChild.goals : []).length > 0 ? (
                    selectedChild.goals.map((goal) => (
                      <div
                        key={goal.goal_id}
                        className="p-3 bg-purple-50/60 border border-purple-200 rounded-2xl flex items-center justify-between"
                      >
                        <div className="flex items-center space-x-2.5">
                          <CheckCircle2 className="w-5 h-5 text-purple-600 shrink-0" />
                          <span className="text-sm font-bold text-slate-800">{goal.title}</span>
                        </div>
                        <span className="text-xs font-bold text-purple-800 bg-purple-100 px-2.5 py-1 rounded-full">
                          Target: {goal.target_date || 'Not specified'}
                        </span>
                      </div>
                    ))
                  ) : (
                    <p className="text-sm text-slate-500">
                      No rehabilitation goals are currently assigned.
                    </p>
                  )}
                </div>
              </div>

              {/* Phase 3 Shared Game Assignments & Rehabilitation Goals Control */}
              <LearnerAssignmentsPanel child={selectedChild} />

              {/* 1A. Fine-Motor OpenCV Contour Tracing (ALL records aggregated) */}
              <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h3 className="text-lg font-black text-slate-800 flex items-center space-x-2">
                      <Sparkles className="w-5 h-5 text-purple-600" />
                      <span>1. Measured Fine-Motor &amp; OpenCV Path Tracing</span>
                    </h3>
                    <p className="text-xs text-slate-500 mt-0.5">
                      Computed across all recorded Finger Path Tracing sessions and attempts (not truncated to 5).
                    </p>
                  </div>
                  {childReport.rehab_metrics?.motor_tracing && (
                    <div className="flex flex-wrap gap-2 text-xs font-bold">
                      <span className="px-2.5 py-1 rounded-full bg-purple-50 text-purple-800 border border-purple-200">
                        Attempts: {childReport.rehab_metrics.motor_tracing.attempts_count}
                      </span>
                      <span className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-800">
                        Avg Path Accuracy:{' '}
                        {formatAccuracyPercent(
                          childReport.rehab_metrics.motor_tracing.average_path_accuracy,
                          'No data yet'
                        )}
                      </span>
                      <span className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-700">
                        Avg Deviation:{' '}
                        {childReport.rehab_metrics.motor_tracing.average_deviation_pixels !== null
                          ? `${childReport.rehab_metrics.motor_tracing.average_deviation_pixels}px`
                          : '—'}
                      </span>
                    </div>
                  )}
                </div>

                {Array.isArray(childReport.rehab_metrics?.motor_tracing?.error_patterns) &&
                  childReport.rehab_metrics.motor_tracing.error_patterns.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-bold text-slate-600">Observed Tracing Patterns:</span>
                      {childReport.rehab_metrics.motor_tracing.error_patterns.map((ep) => (
                        <span
                          key={ep.pattern}
                          className="px-2.5 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 font-semibold"
                        >
                          {ep.pattern.replace(/_/g, ' ')} ({ep.count})
                        </span>
                      ))}
                    </div>
                  )}

                <div className="divide-y divide-slate-100">
                  {Array.isArray(childReport.rehab_metrics?.motor_tracing?.recent_records) &&
                  childReport.rehab_metrics.motor_tracing.recent_records.length > 0 ? (
                    childReport.rehab_metrics.motor_tracing.recent_records.map((att) => (
                      <div
                        key={att.attempt_id}
                        className="py-3 flex items-center justify-between gap-2"
                      >
                        <div>
                          <p className="font-bold text-slate-800 text-sm">
                            Finger Path Tracing • {att.level || 'N/A'}
                            {att.sub_level ? ` (Sub-${att.sub_level})` : ''}
                          </p>
                          <span className="text-xs text-slate-500">
                            Mean Deviation:{' '}
                            {att.deviation_score !== null && att.deviation_score !== undefined
                              ? `${att.deviation_score}px`
                              : '—'}{' '}
                            · {formatDurationSeconds(att.time_spent_seconds)} · {formatDateTime(att.timestamp)}
                          </span>
                        </div>
                        <div className="text-right">
                          <span className="text-lg font-black text-purple-600">
                            {formatAccuracyPercent(att.path_accuracy ?? att.accuracy, '—')}
                          </span>
                          <span className="block text-xs text-slate-400">Path Accuracy</span>
                        </div>
                      </div>
                    ))
                  ) : (
                    <EmptyReportState
                      title="No motor tracing history recorded"
                      description="Fine-motor geometric path metrics appear here once tracing sessions are completed."
                      compact
                    />
                  )}
                </div>
              </div>

              {/* 1B. Supportive Visual-Motor Activity Metrics */}
              <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-lg font-black text-slate-800 flex items-center space-x-2">
                      <Eye className="w-5 h-5 text-cyan-600" />
                      <span>Supportive Visual-Motor Activity Telemetry (Fish Tapping)</span>
                    </h3>
                    <p className="text-xs text-slate-500">
                      Educational visual tracking engagement metrics under therapist supervision (not a diagnostic screen).
                    </p>
                  </div>
                </div>
                {childReport.rehab_metrics?.visual_motor &&
                (childReport.rehab_metrics.visual_motor.sessions_total > 0 ||
                  childReport.rehab_metrics.visual_motor.attempts_count > 0) ? (
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-sm">
                    <div className="p-3 rounded-2xl bg-cyan-50 border border-cyan-100">
                      <span className="text-xs font-bold text-cyan-800 uppercase">Sessions</span>
                      <p className="text-xl font-black text-cyan-950 mt-1">
                        {childReport.rehab_metrics.visual_motor.sessions_total}
                      </p>
                      <span className="text-xs text-cyan-700">
                        {childReport.rehab_metrics.visual_motor.completed_sessions} completed
                      </span>
                    </div>
                    <div className="p-3 rounded-2xl bg-cyan-50 border border-cyan-100">
                      <span className="text-xs font-bold text-cyan-800 uppercase">Attempts</span>
                      <p className="text-xl font-black text-cyan-950 mt-1">
                        {childReport.rehab_metrics.visual_motor.attempts_count}
                      </p>
                    </div>
                    <div className="p-3 rounded-2xl bg-cyan-50 border border-cyan-100">
                      <span className="text-xs font-bold text-cyan-800 uppercase">Avg Accuracy</span>
                      <p className="text-xl font-black text-cyan-950 mt-1">
                        {formatAccuracyPercent(
                          childReport.rehab_metrics.visual_motor.average_accuracy,
                          'No data yet'
                        )}
                      </p>
                    </div>
                    <div className="p-3 rounded-2xl bg-cyan-50 border border-cyan-100">
                      <span className="text-xs font-bold text-cyan-800 uppercase">Active Time</span>
                      <p className="text-xl font-black text-cyan-950 mt-1">
                        {formatDurationSeconds(
                          childReport.rehab_metrics.visual_motor.total_active_duration_seconds
                        )}
                      </p>
                    </div>
                  </div>
                ) : (
                  <EmptyReportState
                    title="No visual-motor activity recorded yet"
                    description="Fish Tapping Explorer metrics appear here once sessions are played."
                    compact
                  />
                )}
              </div>

              {/* Skill Breakdown & Session History */}
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
                <SkillPerformanceChart skillsBreakdown={childReport.skills_breakdown || {}} />
                <ProgressTrendChart dailyData={childReport.daily_practice || []} />
              </div>

              <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-3">
                <h3 className="text-lg font-black text-slate-800">
                  Activity Session History
                </h3>
                <ActivityHistoryTable
                  sessions={childReport.recent_sessions || []}
                  maxRows={15}
                  emptyTitle="No activity sessions match selected filters"
                />
              </div>

              {/* 2. Therapist-Entered Observations History & Entry Form */}
              <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-4">
                <h3 className="text-lg font-black text-slate-800 flex items-center gap-2">
                  <FileText className="w-5 h-5 text-purple-600" />
                  <span>2. Therapist-Entered Observations &amp; Note Log</span>
                </h3>

                {savedSuccess && (
                  <p className="text-sm text-emerald-600 font-bold">
                    ✓ Therapy observation successfully logged to longitudinal profile.
                  </p>
                )}

                {saveError && (
                  <p className="text-sm text-red-600 font-medium">{saveError}</p>
                )}

                <textarea
                  rows={3}
                  value={clinicalNotes}
                  disabled={savingNote}
                  onChange={(e) => {
                    setClinicalNotes(e.target.value);
                    setSaveError('');
                    setSavedSuccess(false);
                  }}
                  placeholder="Record therapy observations and recommendations for the educator..."
                  className="w-full p-3.5 rounded-2xl border border-slate-300 font-medium text-slate-800 focus:ring-2 focus:ring-purple-500 focus:outline-none disabled:bg-slate-50"
                />

                <button
                  type="button"
                  onClick={handleSaveNotes}
                  disabled={savingNote || !clinicalNotes.trim() || !selectedChild}
                  className="px-6 py-3 bg-purple-600 hover:bg-purple-700 disabled:opacity-50 disabled:cursor-not-allowed text-white font-bold rounded-2xl shadow-xs transition-all touch-target-child"
                >
                  {savingNote ? 'Saving...' : 'Save Therapy Note'}
                </button>

                {Array.isArray(childReport.qualitative_assessments) &&
                childReport.qualitative_assessments.length > 0 ? (
                  <div className="pt-4 border-t border-slate-100 space-y-2.5">
                    <p className="text-xs font-bold uppercase text-slate-400">
                      Persisted Observation History
                    </p>
                    {childReport.qualitative_assessments.map((obs) => (
                      <div
                        key={obs.assessment_id}
                        className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200 text-sm"
                      >
                        <div className="flex items-center justify-between text-xs text-slate-500 mb-1">
                          <span className="font-bold uppercase text-purple-700">
                            {obs.evaluator_role} · {obs.skill}
                          </span>
                          <span>{formatDateTime(obs.timestamp)}</span>
                        </div>
                        {obs.behavioral_observations && (
                          <p className="text-slate-700 font-medium">{obs.behavioral_observations}</p>
                        )}
                        {obs.intervention_notes && (
                          <p className="text-slate-800 mt-1">{obs.intervention_notes}</p>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-slate-400">
                    No prior qualitative notes recorded yet for this learner.
                  </p>
                )}
              </div>

              {/* 3. Existing Rule-Based System Recommendations (Read-Only Context) */}
              {Array.isArray(childReport.recommendations) && childReport.recommendations.length > 0 && (
                <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-3">
                  <h3 className="text-lg font-black text-slate-800">
                    3. Existing Rule-Based System Suggestions
                  </h3>
                  <p className="text-xs text-slate-500">
                    Transparent non-clinical adaptive pacing suggestions currently on the learner profile.
                  </p>
                  <div className="space-y-2">
                    {childReport.recommendations.slice(0, 6).map((rec) => (
                      <div
                        key={rec.recommendation_id}
                        className="p-3.5 rounded-2xl bg-amber-50/70 border border-amber-200 text-xs flex flex-wrap items-center justify-between gap-2"
                      >
                        <div>
                          <span className="font-bold text-slate-900">
                            {rec.recommended_action.replace(/_/g, ' ')} → {rec.target_level}
                          </span>
                          <p className="text-slate-600 mt-0.5">{rec.reason}</p>
                        </div>
                        <span className="px-2.5 py-0.5 rounded-full bg-white border border-amber-300 font-bold text-amber-900">
                          {rec.status}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
