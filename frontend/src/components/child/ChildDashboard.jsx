import React, { useState, useEffect, useCallback } from 'react';
import { useAuth } from '../../context/AuthContext';
import { fetchChildProfile, fetchChildReport } from '../../services/api';
import { Sparkles, Play, Award, CheckCircle2, BookOpen, Clock, RefreshCw, AlertTriangle } from 'lucide-react';
import {
  SessionStatusBadge,
  EmptyReportState,
  LoadingSkeleton,
  formatDurationMinutes,
  formatDurationSeconds,
  formatDateTime,
  getActivityLabel,
} from '../common/reporting';

export default function ChildDashboard({ onLaunchActivity }) {
  const { currentUser, speakText } = useAuth();
  const [profile, setProfile] = useState(null);
  const [loadingProfile, setLoadingProfile] = useState(true);
  const [profileError, setProfileError] = useState('');
  const [report, setReport] = useState(null);
  const [loadingReport, setLoadingReport] = useState(false);
  const [reportError, setReportError] = useState('');
  const [activeTab, setActiveTab] = useState('activities'); // 'activities' | 'progress'

  const loadProfile = useCallback(async () => {
    setLoadingProfile(true);
    setProfileError('');
    try {
      const data = await fetchChildProfile(currentUser.user_id);
      if (data) {
        setProfile(data);
      }
    } catch (err) {
      console.warn('[ChildDashboard] Failed to fetch profile:', err);
      setProfileError(err.message || 'Could not load your assigned activities right now.');
    } finally {
      setLoadingProfile(false);
    }
  }, [currentUser.user_id]);

  const loadProgressReport = useCallback(async () => {
    if (!currentUser?.user_id) return;
    setLoadingReport(true);
    setReportError('');
    try {
      const data = await fetchChildReport(currentUser.user_id, { session_limit: 20 });
      setReport(data);
    } catch (err) {
      setReport(null);
      setReportError(err.message || 'Could not load your progress right now.');
    } finally {
      setLoadingReport(false);
    }
  }, [currentUser?.user_id]);

  useEffect(() => {
    loadProfile();
    loadProgressReport();
    speakText(`Welcome back, ${currentUser.full_name}! Let's do some fun learning today.`);
  }, [currentUser.user_id, currentUser.full_name, loadProfile, loadProgressReport]);

  useEffect(() => {
    if (activeTab === 'progress') {
      loadProgressReport();
    }
  }, [activeTab, loadProgressReport]);

  useEffect(() => {
    const onFocus = () => {
      loadProgressReport();
    };
    const onVisibility = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        loadProgressReport();
      }
    };
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('focus', onFocus);
      if (typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('visibilitychange', onVisibility);
      }
      return () => {
        window.removeEventListener('focus', onFocus);
        if (typeof document !== 'undefined' && document.removeEventListener) {
          document.removeEventListener('visibilitychange', onVisibility);
        }
      };
    }
    return undefined;
  }, [loadProgressReport]);

  const ACTIVITY_METADATA = {
    math_counting: {
      id: 'math_counting',
      title: 'Count Friendly Animals',
      category: 'Mathematics',
      emoji: '🦁',
      desc: 'Count lions, giraffes and elephants!',
      color: 'border-blue-300 bg-blue-50/50 text-blue-900',
    },
    math_money: {
      id: 'math_money',
      title: 'Market Store & Money',
      category: 'Mathematics',
      emoji: '🍎',
      desc: 'Buy yummy apples and count your change.',
      color: 'border-emerald-300 bg-emerald-50/50 text-emerald-900',
    },
    lit_phonics: {
      id: 'lit_phonics',
      title: 'Phonics Sound Explorer',
      category: 'Literacy',
      emoji: '🔤',
      desc: 'Listen to letter sounds and match words.',
      color: 'border-indigo-300 bg-indigo-50/50 text-indigo-900',
    },
    motor_trace: {
      id: 'motor_trace',
      title: 'Finger Path Tracing',
      category: 'Fine-Motor (OpenCV)',
      emoji: '✍️',
      desc: 'Trace smooth lines and shapes on the screen.',
      color: 'border-purple-300 bg-purple-50/50 text-purple-900',
    },
    vm_fish_tap: {
      id: 'vm_fish_tap',
      title: 'Fish Tapping Explorer',
      category: 'Visual-Motor Support',
      emoji: '🐠',
      desc: 'Follow and tap friendly swimming fish.',
      color: 'border-cyan-300 bg-cyan-50/50 text-cyan-900',
    },
    mem_cards: {
      id: 'mem_cards',
      title: 'Animal & Car Memory Match',
      category: 'Memory',
      emoji: '🚗',
      desc: 'Flip cards and find the matching pairs.',
      color: 'border-amber-300 bg-amber-50/50 text-amber-900',
    },
  };

  // Derive strictly ACTIVE assigned activities from the 6 implemented games
  const assignedActivities = (profile?.active_assignments || [])
    .filter((assignment) => (assignment.status || 'ACTIVE') === 'ACTIVE')
    .map((assignment) => {
      const meta = ACTIVITY_METADATA[assignment.activity_id];
      if (!meta) return null;
      return {
        ...meta,
        assignmentId: assignment.assignment_id || null,
        level: assignment.level || 'Level 1',
        subLevel: assignment.sub_level || null,
        assignedBy: assignment.assigned_by || null,
      };
    })
    .filter(Boolean);

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6">
      
      {/* Friendly Child Greeting Card */}
      <div className="bg-gradient-to-r from-blue-600 to-indigo-600 rounded-3xl p-6 sm:p-8 text-white mb-8 shadow-md flex flex-col sm:flex-row items-center justify-between gap-4 nirmaan-fade-slide-in">
        <div className="text-center sm:text-left">
          <div className="inline-flex items-center space-x-2 bg-white/20 backdrop-blur-xs px-3 py-1 rounded-full text-xs font-bold mb-2">
            <Sparkles className="w-4 h-4 text-amber-300" />
            <span>Learner Portal • Tablet First</span>
          </div>
          <h1 className="text-3xl sm:text-4xl font-black tracking-tight">
            Hello, {currentUser.full_name}! 🌟
          </h1>
          <p className="text-blue-100 text-sm sm:text-base mt-1 font-medium">
            Ready for today's practice activities? Pick any game below!
          </p>
        </div>

        {/* Navigation Switcher */}
        <div className="flex bg-white/20 p-1.5 rounded-2xl backdrop-blur-xs">
          <button
            type="button"
            onClick={() => setActiveTab('activities')}
            className={`px-5 py-2.5 rounded-xl font-bold text-sm transition-all touch-target-child ${
              activeTab === 'activities' ? 'bg-white text-blue-700 shadow-sm' : 'text-white hover:bg-white/10'
            }`}
          >
            My Activities
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('progress')}
            className={`px-5 py-2.5 rounded-xl font-bold text-sm transition-all touch-target-child ${
              activeTab === 'progress' ? 'bg-white text-blue-700 shadow-sm' : 'text-white hover:bg-white/10'
            }`}
          >
            My Badges
          </button>
        </div>
      </div>

      {activeTab === 'activities' ? (
        <div>
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-xl sm:text-2xl font-black text-slate-800">
              Assigned Practice Activities
            </h2>
            <span className="text-xs text-slate-500 font-semibold">
              Large touch cards
            </span>
          </div>

          {loadingProfile ? (
            <div className="bg-white rounded-3xl p-12 text-center border-2 border-slate-200">
              <div className="w-10 h-10 border-4 border-blue-600 border-t-transparent rounded-full animate-spin mx-auto mb-3" />
              <p className="text-slate-600 font-bold">Loading your activities...</p>
            </div>
          ) : profileError ? (
            <div className="bg-rose-50 rounded-3xl p-8 border-2 border-rose-200 text-center max-w-xl mx-auto my-8">
              <h3 className="text-xl font-black text-rose-900 mb-2">
                Unable to load your activities
              </h3>
              <p className="text-sm text-rose-800 font-medium mb-4">{profileError}</p>
              <button
                type="button"
                onClick={loadProfile}
                className="px-5 py-2.5 rounded-2xl bg-rose-700 hover:bg-rose-800 text-white font-bold text-sm"
              >
                Try Again
              </button>
            </div>
          ) : assignedActivities.length === 0 ? (
            <div className="bg-white rounded-3xl p-8 sm:p-12 border-2 border-dashed border-slate-300 text-center max-w-xl mx-auto my-8 nirmaan-card-entrance">
              <div className="text-6xl mb-4">🎈</div>
              <h3 className="text-2xl font-black text-slate-800 mb-2">
                No Activities Assigned Yet!
              </h3>
              <p className="text-slate-600 font-medium max-w-md mx-auto">
                Your educator or therapist has not assigned activities for this session yet. Please ask them to assign your practice goals!
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {assignedActivities.map((act, i) => (
                <div
                  key={act.id}
                  className={`rounded-3xl p-6 border-3 transition-all hover:shadow-lg flex flex-col justify-between bg-white ${act.color} nirmaan-child-card-in`}
                  style={{ animationDelay: `${i * 0.08}s` }}
                >
                  <div>
                    <div className="flex items-center justify-between mb-4">
                      <span className="text-5xl">{act.emoji}</span>
                      <div className="flex items-center space-x-1.5">
                        <div className="bg-white/90 border border-slate-200 px-3 py-1 rounded-full text-xs font-black text-slate-700 shadow-2xs">
                          {act.level} {act.subLevel ? `• Sub-level ${act.subLevel}` : ''}
                        </div>
                        <span className="bg-emerald-100 text-emerald-800 border border-emerald-300 text-[10px] font-extrabold px-2 py-0.5 rounded-full">
                          ★ Assigned
                        </span>
                      </div>
                    </div>
                    <span className="text-xs font-bold uppercase tracking-wider text-slate-400">
                      {act.category}
                    </span>
                    <h3 className="text-xl font-black text-slate-900 mt-1 mb-2">
                      {act.title}
                    </h3>
                    <p className="text-sm text-slate-600 mb-6 font-medium readable-text">
                      {act.desc}
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={() => onLaunchActivity(act.id, act.level, act.subLevel, act.assignmentId)}
                    className="w-full py-4 bg-blue-600 hover:bg-blue-700 text-white font-black text-lg rounded-2xl shadow-md transition-all flex items-center justify-center space-x-2 touch-target-child nirmaan-child-btn-press"
                  >
                    <Play className="w-6 h-6 fill-current" />
                    <span>Play Activity</span>
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : (
        /* Progress and Badges View — Driven strictly by backend persisted progress */
        <div className="bg-white rounded-3xl p-6 sm:p-8 border-2 border-slate-200 shadow-sm nirmaan-card-entrance space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <Award className="w-12 h-12 text-amber-500 nirmaan-float shrink-0" aria-hidden="true" />
              <div>
                <h2 className="text-2xl font-black text-slate-900">
                  My Learning Journey, {currentUser.full_name}
                </h2>
                <p className="text-slate-600 text-sm font-medium">
                  See your completed activities and stars earned from real practice.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={loadProgressReport}
              disabled={loadingReport}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-2xl bg-slate-100 hover:bg-slate-200 text-slate-800 font-bold text-sm touch-target-child transition"
            >
              <RefreshCw className={`w-4 h-4 ${loadingReport ? 'animate-spin' : ''}`} aria-hidden="true" />
              <span>Refresh Progress</span>
            </button>
          </div>

          {loadingReport ? (
            <LoadingSkeleton cards={2} rows={3} />
          ) : reportError ? (
            <div className="bg-rose-50 border border-rose-200 rounded-2xl p-5 flex items-center justify-between gap-3 text-rose-800">
              <div className="flex items-center gap-2.5 text-sm font-semibold">
                <AlertTriangle className="w-5 h-5 shrink-0" aria-hidden="true" />
                <span>{reportError}</span>
              </div>
              <button
                type="button"
                onClick={loadProgressReport}
                className="px-4 py-2 rounded-xl bg-rose-700 text-white text-sm font-bold shrink-0"
              >
                Try Again
              </button>
            </div>
          ) : !report || ((report.session_summary?.total_sessions ?? 0) === 0 && (report.summary?.total_attempts ?? 0) === 0) ? (
            <div className="space-y-4">
              <EmptyReportState
                title="No activities completed yet"
                description="Tap 'My Activities' and finish a game to earn your very first milestone star!"
              />
              <div className="text-center">
                <button
                  type="button"
                  onClick={() => setActiveTab('activities')}
                  className="px-6 py-3 bg-blue-600 hover:bg-blue-700 text-white font-black rounded-2xl shadow-sm touch-target-child"
                >
                  Go to My Activities
                </button>
              </div>
            </div>
          ) : (
            <>
              {/* Child-Friendly Summary Cards (No clinical exposure) */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div className="bg-blue-50 border-2 border-blue-200 rounded-3xl p-5 text-center">
                  <CheckCircle2 className="w-8 h-8 text-blue-600 mx-auto mb-1" aria-hidden="true" />
                  <p className="text-3xl font-black text-blue-900">
                    {report.session_summary?.completed_sessions ?? report.summary?.total_attempts ?? 0}
                  </p>
                  <p className="text-sm font-bold text-blue-800 mt-1">Activities Finished</p>
                </div>

                <div className="bg-emerald-50 border-2 border-emerald-200 rounded-3xl p-5 text-center">
                  <Clock className="w-8 h-8 text-emerald-600 mx-auto mb-1" aria-hidden="true" />
                  <p className="text-3xl font-black text-emerald-900">
                    {formatDurationMinutes(
                      report.summary?.total_minutes_practiced,
                      report.summary?.total_practice_seconds
                    )}
                  </p>
                  <p className="text-sm font-bold text-emerald-800 mt-1">Practice Time</p>
                </div>

                <div className="bg-amber-50 border-2 border-amber-200 rounded-3xl p-5 text-center">
                  <Award className="w-8 h-8 text-amber-600 mx-auto mb-1" aria-hidden="true" />
                  <p className="text-3xl font-black text-amber-900">
                    {(report.milestones || []).filter((m) => m.earned).length}
                  </p>
                  <p className="text-sm font-bold text-amber-800 mt-1">Stars Earned</p>
                </div>
              </div>

              {/* Earned & Next Milestones (Strictly Derived from Real Progress) */}
              <div>
                <h3 className="text-lg font-black text-slate-900 mb-3">Your Stars & Milestones</h3>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                  {(report.milestones || []).map((milestone) => (
                    <div
                      key={milestone.id}
                      className={`rounded-3xl p-5 border-2 text-left transition ${
                        milestone.earned
                          ? 'bg-amber-50 border-amber-300 text-amber-950'
                          : 'bg-slate-50 border-slate-200 text-slate-600'
                      }`}
                    >
                      <div className="flex items-center justify-between mb-1.5">
                        <span className="text-2xl" aria-hidden="true">
                          {milestone.earned ? '🌟' : '⭐'}
                        </span>
                        <span
                          className={`text-xs font-extrabold px-2.5 py-0.5 rounded-full ${
                            milestone.earned
                              ? 'bg-amber-200 text-amber-900'
                              : 'bg-slate-200 text-slate-600'
                          }`}
                        >
                          {milestone.earned
                            ? 'Earned!'
                            : `${milestone.current_value} / ${milestone.target_value}`}
                        </span>
                      </div>
                      <h4 className="font-bold text-base">{milestone.title}</h4>
                      <p className="text-xs mt-1 leading-relaxed">{milestone.description}</p>
                    </div>
                  ))}
                </div>
              </div>

              {/* Recent Games List */}
              {Array.isArray(report.recent_sessions) && report.recent_sessions.length > 0 && (
                <div>
                  <h3 className="text-lg font-black text-slate-900 mb-3">Recent Practice Sessions</h3>
                  <div className="space-y-2.5">
                    {report.recent_sessions.slice(0, 6).map((sess) => (
                      <div
                        key={sess.session_id}
                        className="p-4 rounded-2xl bg-slate-50 border border-slate-200 flex flex-wrap items-center justify-between gap-2"
                      >
                        <div>
                          <p className="font-bold text-slate-900">
                            {getActivityLabel(sess.activity_id, sess.activity_label)}
                          </p>
                          <p className="text-xs text-slate-500">
                            {sess.level} · {formatDurationSeconds(sess.duration_seconds)} · {formatDateTime(sess.started_at)}
                          </p>
                        </div>
                        <SessionStatusBadge status={sess.status} childFriendly />
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

    </div>
  );
}
