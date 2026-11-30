import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useAuth } from '../../context/AuthContext';
import {
  fetchChildren,
  fetchChildProfile,
  fetchRecommendations,
  reviewRecommendation,
  submitAssessment,
  fetchChildReport,
  submitBaselineAssessment,
} from '../../services/api';
import {
  Users,
  CheckCircle,
  XCircle,
  Edit3,
  Sliders,
  Award,
  Sparkles,
  ClipboardList,
  AlertTriangle,
  Send,
  ShieldCheck,
  ClipboardCheck,
  Check,
  X,
  ArrowRight,
  Target,
} from 'lucide-react';
import LearnerAssignmentsPanel from '../common/LearnerAssignmentsPanel';
import { eventStream, createDebouncedInvalidator } from '../../services/eventStream';
import {
  SessionSummaryCards,
  ReportDateFilter,
  ActivityHistoryTable,
  SkillPerformanceChart,
  ProgressTrendChart,
  LoadingSkeleton,
  EmptyReportState,
  formatAccuracyPercent,
  formatDurationSeconds,
  getActivityLabel,
} from '../common/reporting';

export default function TeacherDashboard() {
  const { currentUser } = useAuth();
  const [childrenList, setChildrenList] = useState([]);
  const [selectedChild, setSelectedChild] = useState(null);
  const [childReport, setChildReport] = useState(null);
  const [recommendations, setRecommendations] = useState([]);
  const [activeTab, setActiveTab] = useState('roster'); // 'roster' | 'recommendations' | 'assessment'
  const [isLoadingChildren, setIsLoadingChildren] = useState(true);
  const [childrenError, setChildrenError] = useState('');
  const [recsError, setRecsError] = useState('');
  const [isLoadingReport, setIsLoadingReport] = useState(false);
  const [reportError, setReportError] = useState('');
  const reportRequestId = useRef(0);
  const [reportFilters, setReportFilters] = useState({
    date_from: '',
    date_to: '',
    activity_id: '',
  });

  // Modal States (Baseline assessment only — learner registration is Admin-managed)

  const [showBaselineModal, setShowBaselineModal] = useState(false);
  const [baselineMath, setBaselineMath] = useState(2);
  const [baselineLiteracy, setBaselineLiteracy] = useState(4);
  const [baselineMotor, setBaselineMotor] = useState(3);
  const [baselineVisualMotor, setBaselineVisualMotor] = useState(4);
  const [baselineNotes, setBaselineNotes] = useState('');
  const [baselineLoading, setBaselineLoading] = useState(false);
  const [baselineError, setBaselineError] = useState('');
  const [baselineSuccessMsg, setBaselineSuccessMsg] = useState(null);

  // Recommendation Modification States
  const [modifyingRecId, setModifyingRecId] = useState(null);
  const [reviewingRecId, setReviewingRecId] = useState(null);
  const reviewingRecRef = useRef(false);
  const [customLevelChoice, setCustomLevelChoice] = useState('Level 1');
  const [approvedSuccessMsg, setApprovedSuccessMsg] = useState(null);
  const [actionError, setActionError] = useState('');
  const [assignmentRefreshKey, setAssignmentRefreshKey] = useState(0);

  // Rubric Form State
  const [rubricSkill, setRubricSkill] = useState('MOTOR_LINE_TRACE');
  const [formationScore, setFormationScore] = useState(3);
  const [spacingScore, setSpacingScore] = useState(3);
  const [readabilityScore, setReadabilityScore] = useState(3);
  const [focusScore, setFocusScore] = useState(4);
  const [observations, setObservations] = useState('');
  const [notes, setNotes] = useState('');
  const [submittingAsmt, setSubmittingAsmt] = useState(false);
  const submittingAsmtRef = useRef(false);
  const [asmtError, setAsmtError] = useState('');
  const [asmtSuccess, setAsmtSuccess] = useState(false);

  useEffect(() => {
    loadData();
  }, []);

  const loadData = async () => {
    setIsLoadingChildren(true);
    setChildrenError('');
    setRecsError('');
    try {
      const list = await fetchChildren('teacher', currentUser.user_id);
      const safeList = Array.isArray(list) ? list : [];
      setChildrenList(safeList);
      if (safeList.length > 0) {
        setSelectedChild(safeList[0]);
        await loadChildDetails(safeList[0].child_id);
      } else {
        setSelectedChild(null);
        setChildReport(null);
      }
    } catch (err) {
      console.error('Error loading children list:', err);
      setChildrenList([]);
      setSelectedChild(null);
      setChildReport(null);
      setChildrenError(err.message || 'Unable to load assigned students.');
    } finally {
      setIsLoadingChildren(false);
    }

    try {
      const recs = await fetchRecommendations('', 'PENDING_REVIEW');
      setRecommendations(Array.isArray(recs) ? recs : []);
    } catch (err) {
      console.error('Error loading recommendations:', err);
      setRecsError(err.message || 'Unable to load pending recommendations.');
    }
  };

  const loadChildDetails = useCallback(async (childId, filtersToApply = reportFilters) => {
    if (!childId) return;
    const reqId = ++reportRequestId.current;
    setIsLoadingReport(true);
    setReportError('');
    try {
      const report = await fetchChildReport(childId, filtersToApply);
      if (reqId === reportRequestId.current) {
        setChildReport(report);
      }
    } catch (err) {
      console.error('Error loading child report:', err);
      if (reqId === reportRequestId.current) {
        setChildReport(null);
        setReportError(err.message || 'Unable to load learner progress report.');
      }
    } finally {
      if (reqId === reportRequestId.current) {
        setIsLoadingReport(false);
      }
    }
  }, [reportFilters]);

  useEffect(() => {
    if (selectedChild?.child_id) {
      loadChildDetails(selectedChild.child_id, reportFilters);
    }
  }, [selectedChild?.child_id, reportFilters, loadChildDetails]);

  useEffect(() => {
    const onFocus = () => {
      if (selectedChild?.child_id) {
        loadChildDetails(selectedChild.child_id, reportFilters);
      }
    };
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('focus', onFocus);
      return () => window.removeEventListener('focus', onFocus);
    }
    return undefined;
  }, [selectedChild?.child_id, reportFilters, loadChildDetails]);

  // Phase 2B.7.3: Real-Time SSE Stream Invalidation
  const selectedChildRef = useRef(selectedChild);
  selectedChildRef.current = selectedChild;
  const reportFiltersRef = useRef(reportFilters);
  reportFiltersRef.current = reportFilters;

  useEffect(() => {
    if (currentUser?.role !== 'teacher') return;

    const invalidator = createDebouncedInvalidator(() => {
      if (selectedChildRef.current?.child_id) {
        loadChildDetails(selectedChildRef.current.child_id, reportFiltersRef.current);
      }
      fetchRecommendations('', 'PENDING_REVIEW')
        .then((recs) => setRecommendations(Array.isArray(recs) ? recs : []))
        .catch(() => {});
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
  }, [currentUser?.role, loadChildDetails]);

  const handleSelectChild = (child) => {
    setSelectedChild(child);
    loadChildDetails(child.child_id, reportFilters);
  };

  const handleSubmitBaseline = async (e) => {
    e.preventDefault();
    if (!selectedChild || baselineLoading) return;
    setBaselineLoading(true);
    setBaselineError('');
    try {
      const res = await submitBaselineAssessment({
        child_id: selectedChild.child_id,
        evaluator_id: currentUser.user_id,
        evaluator_role: 'teacher',
        math_score: baselineMath,
        literacy_score: baselineLiteracy,
        motor_score: baselineMotor,
        visual_motor_score: baselineVisualMotor,
        observations: baselineNotes,
        notes: baselineNotes,
      });

      if (!res || (res.status !== 'success' && !res.assessment_id)) {
        throw new Error(res?.message || 'Unable to record baseline assessment.');
      }

      const updatedProfile = await fetchChildProfile(selectedChild.child_id);
      if (updatedProfile) {
        setSelectedChild(updatedProfile);
        setChildrenList((prev) =>
          prev.map((c) => (c.child_id === updatedProfile.child_id ? updatedProfile : c))
        );
      }
      await loadChildDetails(selectedChild.child_id);
      const recs = await fetchRecommendations('', 'PENDING_REVIEW');
      setRecommendations(Array.isArray(recs) ? recs : []);
      setShowBaselineModal(false);
      setBaselineSuccessMsg(
        `Baseline assessment completed for ${selectedChild.name}! Strengths & support needs recorded. Targeted recommendations queued for review.`
      );
      setTimeout(() => setBaselineSuccessMsg(null), 6000);
    } catch (err) {
      console.error('Error submitting baseline assessment:', err);
      setBaselineError(err.message || 'Failed to record baseline assessment.');
    } finally {
      setBaselineLoading(false);
    }
  };

  const handleReviewRec = async (recId, action, customLevel = null) => {
    if (reviewingRecRef.current || reviewingRecId) return false;
    reviewingRecRef.current = true;
    setReviewingRecId(recId);
    setActionError('');
    setApprovedSuccessMsg(null);
    try {
      const res = await reviewRecommendation(recId, action, currentUser.user_id, customLevel);
      if (!res || res.status === 'error') {
        throw new Error(res?.message || 'Failed to review recommendation.');
      }
      // Reload recommendations and child details only after verified success
      const recs = await fetchRecommendations('', 'PENDING_REVIEW');
      setRecommendations(Array.isArray(recs) ? recs : []);
      if (selectedChild) {
        const updatedProfile = await fetchChildProfile(selectedChild.child_id);
        if (updatedProfile) {
          setSelectedChild(updatedProfile);
          setChildrenList((prev) =>
            prev.map((c) => (c.child_id === updatedProfile.child_id ? updatedProfile : c))
          );
        }
        await loadChildDetails(selectedChild.child_id);
        setAssignmentRefreshKey((k) => k + 1);
      }
      if (action === 'APPROVE' || action === 'MODIFY') {
        setApprovedSuccessMsg('Recommendation reviewed and active practice assignment synced!');
        setTimeout(() => setApprovedSuccessMsg(null), 4000);
      }
      return true;
    } catch (err) {
      console.error('Error reviewing recommendation:', err);
      setActionError(err.message || 'Unable to review recommendation. Please try again.');
      return false;
    } finally {
      reviewingRecRef.current = false;
      setReviewingRecId(null);
    }
  };

  const handleSubmitRubric = async (e) => {
    e.preventDefault();
    if (!selectedChild || submittingAsmtRef.current || submittingAsmt) return;
    submittingAsmtRef.current = true;
    setSubmittingAsmt(true);
    setAsmtError('');
    setAsmtSuccess(false);
    try {
      const res = await submitAssessment({
        child_id: selectedChild.child_id,
        evaluator_id: currentUser.user_id,
        evaluator_role: 'teacher',
        skill: rubricSkill,
        letter_formation_score: formationScore,
        spacing_alignment_score: spacingScore,
        readability_clarity_score: readabilityScore,
        engagement_focus_score: focusScore,
        behavioral_observations: observations,
        intervention_notes: notes,
      });
      if (!res || res.status === 'error') {
        throw new Error(res?.message || 'Failed to record assessment.');
      }
      setAsmtSuccess(true);
      setTimeout(() => setAsmtSuccess(false), 3000);
      setObservations('');
      setNotes('');
      await loadChildDetails(selectedChild.child_id);
    } catch (err) {
      console.error('Error submitting rubric assessment:', err);
      setAsmtError(err.message || 'Unable to record assessment. Please try again.');
    } finally {
      submittingAsmtRef.current = false;
      setSubmittingAsmt(false);
    }
  };

  return (
    <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8">
      {/* Top Banner */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 bg-white p-6 rounded-3xl border border-slate-200 shadow-xs mb-8">
        <div>
          <div className="inline-flex items-center space-x-2 bg-blue-50 text-blue-700 px-3 py-1 rounded-full text-xs font-bold mb-1">
            <Users className="w-4 h-4" />
            <span>Special Educator Workspace • Human-in-the-Loop</span>
          </div>
          <h1 className="text-2xl sm:text-3xl font-black text-slate-900">
            Welcome, {currentUser.full_name}
          </h1>
          <p className="text-sm text-slate-500 mt-0.5">
            Monitor learner progress, evaluate qualitative rubrics, and review adaptive recommendations.
          </p>
        </div>

        {/* Tab Navigation */}
        <div className="flex bg-slate-100 p-1.5 rounded-2xl">
          <button
            type="button"
            onClick={() => setActiveTab('roster')}
            className={`px-4 py-2 rounded-xl text-sm font-bold transition-all ${
              activeTab === 'roster' ? 'bg-white text-blue-600 shadow-xs' : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Student Roster
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('recommendations')}
            className={`px-4 py-2 rounded-xl text-sm font-bold transition-all flex items-center space-x-1.5 ${
              activeTab === 'recommendations' ? 'bg-white text-blue-600 shadow-xs' : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            <span>Adaptive Queue</span>
            {recommendations.length > 0 && (
              <span className="bg-amber-500 text-white text-[10px] px-2 py-0.5 rounded-full font-black">
                {recommendations.length}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('assessment')}
            className={`px-4 py-2 rounded-xl text-sm font-bold transition-all ${
              activeTab === 'assessment' ? 'bg-white text-blue-600 shadow-xs' : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Qualitative Rubric
          </button>
        </div>
      </div>

      {/* Notifications */}
      {baselineSuccessMsg && (
        <div className="mb-6 bg-emerald-50 border border-emerald-200 text-emerald-900 p-4 rounded-3xl flex items-center justify-between shadow-xs">
          <div className="flex items-center space-x-3">
            <CheckCircle className="w-5 h-5 text-emerald-600 flex-shrink-0" />
            <p className="text-sm font-bold">{baselineSuccessMsg}</p>
          </div>
          <button
            type="button"
            onClick={() => setActiveTab('recommendations')}
            className="px-3 py-1 bg-emerald-600 text-white text-xs font-black rounded-xl hover:bg-emerald-700 flex items-center space-x-1"
          >
            <span>Go to Queue</span>
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {approvedSuccessMsg && (
        <div className="mb-6 bg-blue-50 border border-blue-200 text-blue-900 p-4 rounded-3xl flex items-center space-x-3 shadow-xs">
          <CheckCircle className="w-5 h-5 text-blue-600 flex-shrink-0" />
          <p className="text-sm font-bold">{approvedSuccessMsg}</p>
        </div>
      )}

      {(actionError || recsError) && (
        <div className="mb-6 bg-rose-50 border border-rose-200 text-rose-900 p-4 rounded-3xl flex items-center space-x-3 shadow-xs">
          <AlertTriangle className="w-5 h-5 text-rose-600 flex-shrink-0" />
          <p className="text-sm font-bold">{actionError || recsError}</p>
        </div>
      )}

      {/* TAB 1: ROSTER & DETAILS */}
      {activeTab === 'roster' && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          {/* Child Selector List */}
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-black text-slate-800 flex items-center space-x-2">
                <Users className="w-5 h-5 text-blue-600" />
                <span>Assigned Students</span>
              </h2>
            </div>

            <div className="p-3.5 rounded-2xl bg-blue-50/70 border border-blue-200 text-blue-900 text-xs font-medium flex items-start space-x-2">
              <ShieldCheck className="w-4 h-4 text-blue-600 shrink-0 mt-0.5" />
              <span>
                Learner registration is managed centrally by the NIRMAAN Administrator.
              </span>
            </div>

            <div className="space-y-3">
              {isLoadingChildren ? (
                <p className="text-xs text-slate-400 font-medium p-4 text-center">
                  Loading assigned students...
                </p>
              ) : childrenError ? (
                <div className="p-5 rounded-3xl border border-rose-200 bg-rose-50 text-center">
                  <p className="text-xs font-bold text-rose-900">{childrenError}</p>
                  <button
                    type="button"
                    onClick={loadData}
                    className="mt-3 px-3 py-1.5 rounded-xl bg-rose-700 text-white text-xs font-bold"
                  >
                    Retry
                  </button>
                </div>
              ) : childrenList.length === 0 ? (
                <div className="p-5 rounded-3xl border-2 border-dashed border-slate-200 bg-white text-center">
                  <p className="text-xs font-bold text-slate-600">No students assigned yet</p>
                  <p className="text-[11px] text-slate-400 mt-1">
                    Learner registration and roster assignments are managed centrally by the NIRMAAN Administrator.
                  </p>
                </div>
              ) : (
                childrenList.map((child) => {
                  const isSel = selectedChild?.child_id === child.child_id;
                  return (
                    <div
                      key={child.child_id}
                      onClick={() => handleSelectChild(child)}
                      className={`p-5 rounded-3xl border-2 cursor-pointer transition-all ${
                        isSel
                          ? 'bg-blue-50/50 border-blue-500 shadow-sm'
                          : 'bg-white border-slate-200 hover:border-slate-300'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <h3 className="font-extrabold text-slate-900 text-lg">{child.name}</h3>
                        <span className="text-xs bg-slate-100 text-slate-700 font-bold px-2.5 py-1 rounded-full">
                          Age {child.age}
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1.5 mt-2">
                        {(Array.isArray(child.support_context) ? child.support_context : []).map((ctx) => (
                          <span
                            key={ctx}
                            className="text-[11px] font-semibold bg-blue-100 text-blue-800 px-2.5 py-0.5 rounded-full"
                          >
                            {ctx}
                          </span>
                        ))}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* Detailed Child Progress & Assignments */}
          <div className="lg:col-span-2 space-y-6">
            {selectedChild && childReport ? (
              <>
                {/* Learner Profile Header Card */}
                <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                  <div>
                    <div className="flex items-center space-x-2">
                      <h2 className="text-2xl font-black text-slate-900">{selectedChild.name}</h2>
                      <span className="text-xs bg-blue-100 text-blue-800 font-black px-2.5 py-1 rounded-full">
                        Age {selectedChild.age}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5 mt-2">
                      {(Array.isArray(selectedChild.support_context) ? selectedChild.support_context : []).map((ctx) => (
                        <span
                          key={ctx}
                          className="text-xs font-semibold bg-slate-100 text-slate-700 px-2.5 py-0.5 rounded-full"
                        >
                          {ctx}
                        </span>
                      ))}
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => setShowBaselineModal(true)}
                    className="flex items-center space-x-2 px-4 py-3 bg-purple-600 hover:bg-purple-700 text-white rounded-2xl text-sm font-black shadow-sm transition-all touch-target-child"
                  >
                    <ClipboardCheck className="w-5 h-5" />
                    <span>Conduct Baseline Assessment</span>
                  </button>
                </div>

                {/* Strengths & Support Needs (Baseline Assessment Results) */}
                {(selectedChild.strengths?.length > 0 || selectedChild.difficulties?.length > 0) && (
                  <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs">
                    <div className="flex items-center justify-between mb-4">
                      <h3 className="text-base font-black text-slate-900 flex items-center space-x-2">
                        <Sparkles className="w-5 h-5 text-amber-500" />
                        <span>Baseline Assessment Profile • Strengths & Identified Needs</span>
                      </h3>
                      <span className="text-[11px] font-bold bg-slate-100 text-slate-600 px-2.5 py-1 rounded-full">
                        Rule-Based Transparent
                      </span>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      {/* Strengths */}
                      <div className="bg-emerald-50/70 border border-emerald-200 rounded-2xl p-4">
                        <span className="text-xs font-black uppercase text-emerald-800 tracking-wider flex items-center space-x-1.5 mb-2.5">
                          <CheckCircle className="w-4 h-4 text-emerald-600 flex-shrink-0" />
                          <span>Identified Strengths</span>
                        </span>
                        <ul className="space-y-1.5">
                          {selectedChild.strengths?.map((str, idx) => (
                            <li key={idx} className="text-xs text-emerald-950 font-medium flex items-start space-x-1.5">
                              <span className="text-emerald-600 font-bold">•</span>
                              <span>{str}</span>
                            </li>
                          ))}
                        </ul>
                      </div>

                      {/* Areas Needing Support */}
                      <div className="bg-amber-50/70 border border-amber-200 rounded-2xl p-4">
                        <span className="text-xs font-black uppercase text-amber-800 tracking-wider flex items-center space-x-1.5 mb-2.5">
                          <AlertTriangle className="w-4 h-4 text-amber-600 flex-shrink-0" />
                          <span>Areas Requiring Support</span>
                        </span>
                        <ul className="space-y-1.5">
                          {selectedChild.difficulties?.map((dif, idx) => (
                            <li key={idx} className="text-xs text-amber-950 font-medium flex items-start space-x-1.5">
                              <span className="text-amber-600 font-bold">•</span>
                              <span>{dif}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    </div>
                  </div>
                )}

                {/* Centralized Educational Reporting Filters & Authoritative Summary */}
                <ReportDateFilter
                  filters={reportFilters}
                  onChange={setReportFilters}
                  onReset={() => setReportFilters({ date_from: '', date_to: '', activity_id: '' })}
                  onRefresh={() => loadChildDetails(selectedChild.child_id, reportFilters)}
                  loading={isLoadingReport}
                  showActivityFilter
                />

                <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                  <span className="text-xs font-bold uppercase tracking-wide text-slate-500">
                    Centralized Progress Summary
                  </span>
                  <span className="inline-flex items-center gap-1.5 text-xs font-bold bg-purple-50 text-purple-800 border border-purple-200 px-3 py-1 rounded-full">
                    <Target className="w-3.5 h-3.5" aria-hidden="true" />
                    Active Goals: {childReport.summary?.active_goals_count ?? 0}
                  </span>
                </div>

                <SessionSummaryCards
                  sessionSummary={childReport.session_summary}
                  attemptSummary={childReport.attempt_summary}
                  totalPracticeSeconds={childReport.summary?.total_practice_seconds}
                />

                {/* Skill Breakdown & Daily Trend */}
                <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
                  <SkillPerformanceChart
                    skillsBreakdown={childReport.skills_breakdown || {}}
                    title="Skill Performance & Accuracy"
                    subtitle="Calculated strictly from completed attempts (null when empty)."
                  />
                  <ProgressTrendChart
                    dailyData={childReport.daily_practice || []}
                    title="Daily Practice Trend"
                    subtitle="Completed vs. incomplete sessions and active time per day."
                  />
                </div>

                {/* Phase 3 Central Game Assignments & Goals */}
                <LearnerAssignmentsPanel
                  child={selectedChild}
                  refreshTrigger={assignmentRefreshKey}
                  onAssignmentsUpdated={async () => {
                    const updatedProfile = await fetchChildProfile(selectedChild.child_id);
                    if (updatedProfile) {
                      setSelectedChild(updatedProfile);
                      setChildrenList((prev) =>
                        prev.map((c) => (c.child_id === updatedProfile.child_id ? updatedProfile : c))
                      );
                    }
                    loadChildDetails(selectedChild.child_id, reportFilters);
                  }}
                />

                {/* Goal Progress Overview */}
                {Array.isArray(childReport.goal_progress) && childReport.goal_progress.length > 0 && (
                  <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-3">
                    <h3 className="text-lg font-black text-slate-800">Learning Goal Progress</h3>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {childReport.goal_progress.map((gp) => (
                        <div key={gp.goal_id} className="p-4 rounded-2xl bg-slate-50 border border-slate-200">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-bold text-slate-800 text-sm">{gp.title}</span>
                            <span className="text-xs font-bold px-2 py-0.5 rounded-full bg-purple-100 text-purple-800">
                              {gp.status}
                            </span>
                          </div>
                          <p className="text-xs text-slate-500 mt-1.5">
                            {gp.linked_assignments_count} linked assignment(s) · {gp.completed_sessions_count} completed · Avg accuracy:{' '}
                            <strong>{formatAccuracyPercent(gp.average_accuracy, 'No data yet')}</strong>
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Complete Session Lifecycle History (Completed vs Abandoned / Interrupted) */}
                <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-3">
                  <div>
                    <h3 className="text-lg font-black text-slate-800">Activity Session Lifecycle History</h3>
                    <p className="text-xs text-slate-500">
                      Distinguishes completed sessions from abandoned, interrupted, or still active sessions.
                    </p>
                  </div>
                  <ActivityHistoryTable
                    sessions={childReport.recent_sessions || []}
                    maxRows={20}
                    emptyTitle="No activity sessions match the selected filters"
                  />
                </div>

                {/* Recent Objective Attempts Log */}
                <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs">
                  <h3 className="text-lg font-black text-slate-800 mb-4">
                    Recent Completed Attempts (Objective Metrics)
                  </h3>
                  {childReport.recent_attempts && childReport.recent_attempts.length > 0 ? (
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-sm">
                        <thead className="border-b border-slate-200 text-xs font-black uppercase text-slate-400">
                          <tr>
                            <th className="pb-3">Skill / Activity</th>
                            <th className="pb-3">Level</th>
                            <th className="pb-3">Accuracy</th>
                            <th className="pb-3">Duration</th>
                            <th className="pb-3">OpenCV Metrics</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {childReport.recent_attempts.map((att) => (
                            <tr key={att.attempt_id}>
                              <td className="py-3 font-bold text-slate-800">
                                {att.skill} ({getActivityLabel(att.activity_id)})
                              </td>
                              <td className="py-3 font-semibold text-slate-600">{att.level}</td>
                              <td className="py-3 font-black text-emerald-600">
                                {formatAccuracyPercent(att.accuracy, '—')}
                              </td>
                              <td className="py-3 text-slate-500">{formatDurationSeconds(att.time_spent_seconds)}</td>
                              <td className="py-3 text-xs text-slate-500">
                                {att.path_accuracy !== null && att.path_accuracy !== undefined
                                  ? `${Math.round(att.path_accuracy * 100)}% on path`
                                  : '—'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <EmptyReportState
                      title="No completed attempts recorded yet"
                      description="Completed attempts will populate accuracy and skill metrics once an activity finishes."
                      compact
                    />
                  )}
                </div>
              </>
            ) : isLoadingChildren || isLoadingReport ? (
              <LoadingSkeleton cards={4} rows={4} />
            ) : reportError ? (
              <div className="bg-rose-50 border border-rose-200 rounded-3xl p-6 flex items-center justify-between gap-3 text-rose-800 text-sm">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="w-5 h-5 shrink-0" />
                  <span>{reportError}</span>
                </div>
                {selectedChild && (
                  <button
                    type="button"
                    onClick={() => loadChildDetails(selectedChild.child_id, reportFilters)}
                    className="px-4 py-2 rounded-xl bg-rose-700 text-white text-xs font-bold shrink-0"
                  >
                    Retry
                  </button>
                )}
              </div>
            ) : childrenList.length === 0 ? (
              <div className="bg-white p-12 rounded-3xl border border-slate-200 shadow-2xs text-center flex flex-col items-center justify-center">
                <div className="w-14 h-14 rounded-2xl bg-blue-50 text-blue-600 flex items-center justify-center mb-3">
                  <Users className="w-7 h-7" />
                </div>
                <h3 className="text-lg font-black text-slate-800">No students assigned yet</h3>
                <p className="text-xs text-slate-500 mt-1 max-w-sm">
                  There are no students assigned to your roster yet. Learner registration is managed centrally by the NIRMAAN Administrator.
                </p>
              </div>
            ) : (
              <div className="bg-white p-8 rounded-3xl border border-slate-200 text-center">
                <p className="text-slate-400 font-medium">
                  {isLoadingReport ? 'Loading child profile data...' : 'Select a student to view details.'}
                </p>
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: ADAPTIVE RECOMMENDATION REVIEW (HUMAN-IN-THE-LOOP) */}
      {activeTab === 'recommendations' && (
        <div className="space-y-6">
          <div className="bg-amber-50 border border-amber-200 rounded-3xl p-6">
            <h2 className="text-xl font-black text-amber-950 flex items-center space-x-2">
              <Sparkles className="w-6 h-6 text-amber-600" />
              <span>Transparent Rule-Based Adaptive Queue</span>
            </h2>
            <p className="text-sm text-amber-800 mt-1 max-w-3xl readable-text">
              The engine evaluates baseline assessments and objective performance against approved thresholds (Mastery: ≥80%, Remedial: &lt;60%).
              As the educator, you retain professional oversight to <strong>Approve</strong>, <strong>Modify</strong>, or <strong>Reject</strong> recommendations before they are assigned.
            </p>
          </div>

          {recommendations.length === 0 ? (
            <div className="bg-white rounded-3xl p-12 text-center border border-slate-200">
              <CheckCircle className="w-16 h-16 text-emerald-500 mx-auto mb-3" />
              <h3 className="text-xl font-bold text-slate-800">All Recommendations Reviewed</h3>
              <p className="text-slate-500 text-sm mt-1">No pending recommendations in the queue.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              {recommendations.map((rec) => {
                const child = childrenList.find((c) => c.child_id === rec.child_id);
                return (
                  <div
                    key={rec.recommendation_id}
                    className="bg-white rounded-3xl p-6 border-2 border-slate-200 shadow-sm flex flex-col justify-between"
                  >
                    <div>
                      <div className="flex items-center justify-between mb-3">
                        <span className="text-xs font-black uppercase tracking-wider bg-blue-100 text-blue-800 px-3 py-1 rounded-full">
                          {child ? child.name : rec.child_id}
                        </span>
                        <span className="text-xs font-bold text-slate-400">
                          ID: {rec.recommendation_id}
                        </span>
                      </div>

                      <h3 className="text-xl font-black text-slate-900 mb-1">
                        {rec.recommended_action.replace(/_/g, ' ')}
                      </h3>
                      <p className="text-sm font-bold text-blue-700 mb-3">
                        Target: {rec.activity_id || 'Activity'} • {rec.target_level}{' '}
                        {rec.target_sub_level ? `(Sub-level ${rec.target_sub_level})` : ''}
                      </p>

                      <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200 mb-4">
                        <span className="text-xs font-black uppercase text-slate-400">Engine Rationale</span>
                        <p className="text-sm text-slate-700 mt-1 readable-text">{rec.reason}</p>
                      </div>

                      <div className="text-xs text-slate-500 font-medium mb-6">
                        Evaluation basis: Window size of {rec.metrics_summary?.window_size || 1} attempts • Average accuracy:{' '}
                        {formatAccuracyPercent(rec.metrics_summary?.average_accuracy, 'N/A')}
                      </div>
                    </div>

                    {/* Human-in-the-Loop Action Buttons */}
                    {modifyingRecId === rec.recommendation_id ? (
                      <div className="pt-4 border-t border-slate-100 space-y-2">
                        <div className="flex items-center justify-between bg-blue-50/60 p-2.5 rounded-2xl border border-blue-200">
                          <label className="text-xs font-bold text-blue-900">Target Level:</label>
                          <select
                            value={customLevelChoice}
                            onChange={(e) => setCustomLevelChoice(e.target.value)}
                            className="text-xs font-bold bg-white text-slate-800 border border-blue-300 rounded-xl px-2.5 py-1.5 focus:outline-none focus:ring-2 focus:ring-blue-500"
                          >
                            <option value="Level 1">Level 1 (Foundational)</option>
                            <option value="Level 2">Level 2 (Standard)</option>
                            <option value="Level 3">Level 3 (Advanced)</option>
                          </select>
                        </div>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={Boolean(reviewingRecId)}
                            onClick={async () => {
                              const ok = await handleReviewRec(rec.recommendation_id, 'MODIFY', customLevelChoice);
                              if (ok) setModifyingRecId(null);
                            }}
                            className="flex-1 py-2.5 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white font-bold rounded-xl text-xs shadow-xs transition-all flex items-center justify-center space-x-1"
                          >
                            <Check className="w-4 h-4" />
                            <span>Confirm {customLevelChoice}</span>
                          </button>
                          <button
                            type="button"
                            disabled={Boolean(reviewingRecId)}
                            onClick={() => setModifyingRecId(null)}
                            className="py-2.5 px-3 bg-slate-100 hover:bg-slate-200 disabled:opacity-50 text-slate-700 font-bold rounded-xl text-xs transition-all"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 pt-4 border-t border-slate-100">
                        <button
                          type="button"
                          disabled={Boolean(reviewingRecId)}
                          onClick={() => handleReviewRec(rec.recommendation_id, 'APPROVE')}
                          className="flex-1 py-3 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-bold rounded-2xl shadow-xs transition-all flex items-center justify-center space-x-1.5 touch-target-child"
                        >
                          <CheckCircle className="w-5 h-5" />
                          <span>Approve</span>
                        </button>

                        <button
                          type="button"
                          disabled={Boolean(reviewingRecId)}
                          onClick={() => {
                            setModifyingRecId(rec.recommendation_id);
                            setCustomLevelChoice(rec.target_level || 'Level 1');
                          }}
                          className="flex-1 py-3 bg-blue-50 hover:bg-blue-100 disabled:opacity-50 text-blue-700 font-bold rounded-2xl border border-blue-200 transition-all flex items-center justify-center space-x-1.5 touch-target-child"
                        >
                          <Edit3 className="w-5 h-5" />
                          <span>Modify</span>
                        </button>

                        <button
                          type="button"
                          disabled={Boolean(reviewingRecId)}
                          onClick={() => handleReviewRec(rec.recommendation_id, 'REJECT')}
                          className="py-3 px-4 bg-slate-100 hover:bg-red-50 hover:text-red-700 disabled:opacity-50 text-slate-600 font-bold rounded-2xl transition-all touch-target-child"
                          title="Reject Recommendation"
                        >
                          <XCircle className="w-5 h-5" />
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB 3: QUALITATIVE ASSESSMENT RUBRIC (1-5 SCALE) */}
      {activeTab === 'assessment' && (
        <div className="max-w-3xl mx-auto bg-white rounded-3xl p-6 sm:p-10 border border-slate-200 shadow-sm">
          <div className="mb-6">
            <h2 className="text-2xl font-black text-slate-900">
              Professional Qualitative Assessment Rubric
            </h2>
            <p className="text-sm text-slate-500 mt-1">
              Standardized 1–5 scoring rubric for educators and therapists. Evaluates qualitative dimensions separate from automated metrics.
            </p>
          </div>

          {asmtSuccess && (
            <div className="mb-6 bg-emerald-50 border border-emerald-200 text-emerald-800 p-4 rounded-2xl flex items-center space-x-2 font-bold">
              <CheckCircle className="w-5 h-5 text-emerald-600" />
              <span>Assessment recorded successfully in child longitudinal profile.</span>
            </div>
          )}

          {asmtError && (
            <div className="mb-6 bg-rose-50 border border-rose-200 text-rose-800 p-4 rounded-2xl flex items-center space-x-2 font-bold">
              <AlertTriangle className="w-5 h-5 text-rose-600" />
              <span>{asmtError}</span>
            </div>
          )}

          <form onSubmit={handleSubmitRubric} className="space-y-6">
            {/* Child Selection */}
            <div>
              <label className="block text-sm font-bold text-slate-700 mb-2">Student</label>
              <select
                value={selectedChild?.child_id || ''}
                onChange={(e) => {
                  const c = childrenList.find((x) => x.child_id === e.target.value);
                  if (c) handleSelectChild(c);
                }}
                className="w-full p-3.5 rounded-2xl border border-slate-300 font-semibold text-slate-800 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              >
                {childrenList.length === 0 ? (
                  <option value="">No students assigned yet</option>
                ) : (
                  childrenList.map((c) => (
                    <option key={c.child_id} value={c.child_id}>
                      {c.name} (Age {c.age})
                    </option>
                  ))
                )}
              </select>
            </div>

            {/* Target Skill */}
            <div>
              <label className="block text-sm font-bold text-slate-700 mb-2">Target Skill / Domain</label>
              <select
                value={rubricSkill}
                onChange={(e) => setRubricSkill(e.target.value)}
                className="w-full p-3.5 rounded-2xl border border-slate-300 font-semibold text-slate-800 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              >
                <option value="MOTOR_LINE_TRACE">Fine Motor • Path & Shape Tracing</option>
                <option value="MATH_CHANGE_CALC">Mathematics • Practical Money & Change</option>
                <option value="LIT_PHONICS_SOUNDS">Literacy • Phonics & Sound Recognition</option>
                <option value="VISUAL_MOTOR_TRACKING">Visual-Motor • Target Tracking (Amblyopia Support)</option>
              </select>
            </div>

            {/* 1-5 Rubric Sliders */}
            <div className="space-y-4 pt-4 border-t border-slate-100">
              <h3 className="font-bold text-slate-800 text-sm uppercase tracking-wider">
                1–5 Professional Scoring Dimensions
              </h3>

              {/* Formation / Coordination */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200 flex items-center justify-between">
                <div>
                  <h4 className="font-bold text-slate-900 text-sm">Letter Formation & Coordination</h4>
                  <p className="text-xs text-slate-500">Grip stability, line straightness, touch steadiness</p>
                </div>
                <div className="flex items-center space-x-2">
                  {[1, 2, 3, 4, 5].map((val) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => setFormationScore(val)}
                      className={`w-10 h-10 rounded-xl font-black text-sm transition-all ${
                        formationScore === val
                          ? 'bg-blue-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {val}
                    </button>
                  ))}
                </div>
              </div>

              {/* Spacing / Alignment */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200 flex items-center justify-between">
                <div>
                  <h4 className="font-bold text-slate-900 text-sm">Spacing & Spatial Alignment</h4>
                  <p className="text-xs text-slate-500">Margin compliance, staying within guidelines</p>
                </div>
                <div className="flex items-center space-x-2">
                  {[1, 2, 3, 4, 5].map((val) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => setSpacingScore(val)}
                      className={`w-10 h-10 rounded-xl font-black text-sm transition-all ${
                        spacingScore === val
                          ? 'bg-blue-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {val}
                    </button>
                  ))}
                </div>
              </div>

              {/* Focus / Engagement */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200 flex items-center justify-between">
                <div>
                  <h4 className="font-bold text-slate-900 text-sm">Engagement, Focus & Fatigue</h4>
                  <p className="text-xs text-slate-500">Sustained attention during short 15m session</p>
                </div>
                <div className="flex items-center space-x-2">
                  {[1, 2, 3, 4, 5].map((val) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => setFocusScore(val)}
                      className={`w-10 h-10 rounded-xl font-black text-sm transition-all ${
                        focusScore === val
                          ? 'bg-blue-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {val}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* Qualitative Observations */}
            <div>
              <label className="block text-sm font-bold text-slate-700 mb-2">
                Behavioral & Sensory Observations
              </label>
              <textarea
                rows={3}
                value={observations}
                onChange={(e) => setObservations(e.target.value)}
                placeholder="e.g. Demonstrated steady grasp. Required 1 verbal prompt when navigating sharp angles..."
                className="w-full p-3.5 rounded-2xl border border-slate-300 font-medium text-slate-800 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              />
            </div>

            {/* Intervention Notes */}
            <div>
              <label className="block text-sm font-bold text-slate-700 mb-2">
                Educator / Therapist Intervention Notes
              </label>
              <textarea
                rows={2}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="e.g. Continue with Sub-level A visual scaffolding before attempting multi-stroke letters..."
                className="w-full p-3.5 rounded-2xl border border-slate-300 font-medium text-slate-800 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={submittingAsmt}
              className="w-full py-4 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white font-black text-lg rounded-2xl shadow-md transition-all flex items-center justify-center space-x-2 touch-target-child"
            >
              <Send className="w-5 h-5" />
              <span>{submittingAsmt ? 'Recording Rubric...' : 'Record Professional Rubric'}</span>
            </button>
          </form>
        </div>
      )}

      {/* MODAL: CONDUCT BASELINE ASSESSMENT */}
      {showBaselineModal && selectedChild && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl max-w-xl w-full p-6 sm:p-8 shadow-2xl border border-slate-200 max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center space-x-2 text-purple-700 font-black text-lg">
                <ClipboardCheck className="w-5 h-5" />
                <span>Baseline Assessment • {selectedChild.name}</span>
              </div>
              <button
                type="button"
                onClick={() => setShowBaselineModal(false)}
                className="p-1 rounded-xl text-slate-400 hover:text-slate-600"
              >
                <X className="w-6 h-6" />
              </button>
            </div>

            <p className="text-xs text-slate-500 mb-6">
              Record foundational 1–5 scoring across primary domains. The engine will transparently analyze strengths & areas requiring support to queue targeted adaptive recommendations.
            </p>

            <form onSubmit={handleSubmitBaseline} className="space-y-5">
              {baselineError && (
                <div className="bg-rose-50 border border-rose-200 text-rose-800 p-3 rounded-2xl text-xs font-bold flex items-center space-x-2">
                  <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0" />
                  <span>{baselineError}</span>
                </div>
              )}
              {/* Math Score */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="font-bold text-slate-900 text-sm">Mathematics & Numeracy</span>
                  <span className="text-xs font-black text-blue-700">
                    {baselineMath === 1
                      ? '1 - Significant Difficulty'
                      : baselineMath === 2
                      ? '2 - Needs High Scaffolding'
                      : baselineMath === 3
                      ? '3 - Emerging Skills'
                      : baselineMath === 4
                      ? '4 - Proficient'
                      : '5 - Strong Mastery'}
                  </span>
                </div>
                <div className="flex items-center space-x-2 mt-2">
                  {[1, 2, 3, 4, 5].map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setBaselineMath(s)}
                      className={`flex-1 py-2 rounded-xl text-sm font-black transition-all ${
                        baselineMath === s
                          ? 'bg-blue-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>

              {/* Literacy Score */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="font-bold text-slate-900 text-sm">Literacy, Phonics & Reading</span>
                  <span className="text-xs font-black text-indigo-700">
                    {baselineLiteracy === 1
                      ? '1 - Significant Difficulty'
                      : baselineLiteracy === 2
                      ? '2 - Needs High Scaffolding'
                      : baselineLiteracy === 3
                      ? '3 - Emerging Skills'
                      : baselineLiteracy === 4
                      ? '4 - Proficient'
                      : '5 - Strong Mastery'}
                  </span>
                </div>
                <div className="flex items-center space-x-2 mt-2">
                  {[1, 2, 3, 4, 5].map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setBaselineLiteracy(s)}
                      className={`flex-1 py-2 rounded-xl text-sm font-black transition-all ${
                        baselineLiteracy === s
                          ? 'bg-indigo-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>

              {/* Motor Score */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="font-bold text-slate-900 text-sm">Fine-Motor & Tracing</span>
                  <span className="text-xs font-black text-purple-700">
                    {baselineMotor === 1
                      ? '1 - Significant Difficulty'
                      : baselineMotor === 2
                      ? '2 - Needs High Scaffolding'
                      : baselineMotor === 3
                      ? '3 - Emerging Skills'
                      : baselineMotor === 4
                      ? '4 - Proficient'
                      : '5 - Strong Mastery'}
                  </span>
                </div>
                <div className="flex items-center space-x-2 mt-2">
                  {[1, 2, 3, 4, 5].map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setBaselineMotor(s)}
                      className={`flex-1 py-2 rounded-xl text-sm font-black transition-all ${
                        baselineMotor === s
                          ? 'bg-purple-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>

              {/* Visual Motor Score */}
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="font-bold text-slate-900 text-sm">Visual-Motor & Targeting</span>
                  <span className="text-xs font-black text-cyan-700">
                    {baselineVisualMotor === 1
                      ? '1 - Significant Difficulty'
                      : baselineVisualMotor === 2
                      ? '2 - Needs High Scaffolding'
                      : baselineVisualMotor === 3
                      ? '3 - Emerging Skills'
                      : baselineVisualMotor === 4
                      ? '4 - Proficient'
                      : '5 - Strong Mastery'}
                  </span>
                </div>
                <div className="flex items-center space-x-2 mt-2">
                  {[1, 2, 3, 4, 5].map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => setBaselineVisualMotor(s)}
                      className={`flex-1 py-2 rounded-xl text-sm font-black transition-all ${
                        baselineVisualMotor === s
                          ? 'bg-cyan-600 text-white shadow-xs'
                          : 'bg-white border border-slate-300 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>

              {/* Qualitative Observations */}
              <div>
                <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                  Qualitative Baseline Observations
                </label>
                <textarea
                  rows={2}
                  value={baselineNotes}
                  onChange={(e) => setBaselineNotes(e.target.value)}
                  placeholder="e.g. Shows high confidence in phonics; demonstrates difficulty with counting items above 3. Benefits from visual scaffolding."
                  className="w-full p-3 rounded-2xl border border-slate-300 font-medium text-slate-800 text-xs focus:ring-2 focus:ring-blue-500 focus:outline-none"
                />
              </div>

              <div className="pt-2 flex items-center space-x-3">
                <button
                  type="button"
                  onClick={() => setShowBaselineModal(false)}
                  className="flex-1 py-3 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-2xl text-sm"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={baselineLoading}
                  className="flex-1 py-3 bg-purple-600 hover:bg-purple-700 text-white font-black rounded-2xl text-sm shadow-md"
                >
                  {baselineLoading ? 'Analyzing...' : 'Submit & Generate Recommendations'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
