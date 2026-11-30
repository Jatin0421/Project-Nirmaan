import React, { useState, useEffect, useRef } from 'react';
import { useAuth } from '../context/AuthContext';
import {
  SESSION_CLIENT_STATES,
  buildConfirmedFeedbackResult,
  buildFailedFeedbackResult,
  useActivitySession,
} from '../services/activitySessionTracker';
import { fetchActivityContent } from '../services/api';
import FeedbackModal from '../components/common/FeedbackModal';
import { Volume2, ArrowLeft, RotateCcw } from 'lucide-react';

const CANONICAL_LEVEL_1_COUNTING_ITEMS = [
  { target: 3, item: '🦁', name: 'lions', options: [2, 3, 4] },
  { target: 4, item: '🐘', name: 'elephants', options: [3, 4, 5] },
  { target: 2, item: '🦒', name: 'giraffes', options: [1, 2, 3] },
];

function normalizeCountingItems(rawItems) {
  if (!Array.isArray(rawItems) || rawItems.length === 0) return null;
  const items = [];
  for (const it of rawItems) {
    if (typeof it !== 'object' || it === null) return null;
    const target = Number(it.target);
    const item = String(it.item || '⭐');
    const name = String(it.name || 'items');
    const options = Array.isArray(it.options) ? it.options.map(Number) : [];
    if (!Number.isFinite(target) || options.length === 0) return null;
    items.push({
      target,
      item,
      name,
      options,
      audio: it.audio || null,
      scaffold: it.scaffold || null,
    });
  }
  return items;
}

function getCachedContent(key) {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function setCachedContent(key, data) {
  try {
    sessionStorage.setItem(key, JSON.stringify(data));
  } catch {
    // Ignore storage quota errors
  }
}

function CountingGameplay({
  items,
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  transitionDelayMs = 1200,
}) {
  const { speakText } = useAuth();
  const [currentIndex, setCurrentIndex] = useState(0);
  const [selectedOption, setSelectedOption] = useState(null);
  const [countedCount, setCountedCount] = useState(0);
  const [tappedIndices, setTappedIndices] = useState(new Set());
  const [correctCount, setCorrectCount] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [resultSummary, setResultSummary] = useState(null);
  const [isExiting, setIsExiting] = useState(false);

  const sessionStartMsRef = useRef(Date.now());
  const correctCountRef = useRef(0);
  const incorrectCountRef = useRef(0);
  const attemptedCountRef = useRef(0);
  const errorPatternsRef = useRef([]);
  const pendingTimerRef = useRef(null);
  const pendingCompletionRef = useRef(null);

  const {
    sessionId,
    sessionStatus,
    error: sessionError,
    isStarting,
    isSubmitting,
    startSession,
    reportProgress,
    completeSession,
    abandonSession,
    resetSession,
  } = useActivitySession({
    activityId: 'math_counting',
    assignmentId,
    level,
    subLevel,
    stepsTotal: items.length,
    maxScore: items.length,
    autoStart: true,
    api: sessionApi,
  });

  const currentQuestion = items[currentIndex] || items[0] || null;
  const sessionReady =
    Boolean(sessionId) &&
    !isStarting &&
    !isExiting &&
    sessionStatus !== SESSION_CLIENT_STATES.ABANDONED;

  useEffect(() => {
    if (currentQuestion) {
      speakCurrent();
    }
  }, [currentIndex]);

  useEffect(() => {
    return () => {
      if (pendingTimerRef.current) {
        clearTimeout(pendingTimerRef.current);
        pendingTimerRef.current = null;
      }
    };
  }, []);

  const speakCurrent = () => {
    if (currentQuestion) {
      speakText(
        currentQuestion.audio ||
          `How many ${currentQuestion.name} can you count? Tap each one.`
      );
    }
  };

  const handleItemTap = (idx) => {
    if (!sessionReady || tappedIndices.has(idx)) return;
    const newSet = new Set(tappedIndices);
    newSet.add(idx);
    setTappedIndices(newSet);
    const newCount = countedCount + 1;
    setCountedCount(newCount);
    speakText(`${newCount}`);
  };

  const handleSelectOption = async (opt) => {
    if (!sessionReady || selectedOption !== null || !currentQuestion) return;
    setSelectedOption(opt);
    const isCorrect = opt === currentQuestion.target;
    const nextAttempted = attemptedCountRef.current + 1;
    const nextCorrect = correctCountRef.current + (isCorrect ? 1 : 0);
    const nextIncorrect = incorrectCountRef.current + (isCorrect ? 0 : 1);

    attemptedCountRef.current = nextAttempted;
    correctCountRef.current = nextCorrect;
    incorrectCountRef.current = nextIncorrect;

    if (isCorrect) {
      setCorrectCount(nextCorrect);
      speakText('Correct! Great counting.');
    } else {
      if (!errorPatternsRef.current.includes('COUNTING_TARGET_MISMATCH')) {
        errorPatternsRef.current = [...errorPatternsRef.current, 'COUNTING_TARGET_MISMATCH'];
      }
      speakText(`Nice try! There were ${currentQuestion.target} ${currentQuestion.name}.`);
    }

    const cumulativeAccuracy = Math.round((nextCorrect / nextAttempted) * 100) / 100;
    const errorPatternsSnapshot = [...errorPatternsRef.current];

    reportProgress({
      event_id: `counting_q_${currentIndex}`,
      steps_completed: nextAttempted,
      steps_total: items.length,
      items_attempted: nextAttempted,
      items_correct: nextCorrect,
      items_incorrect: nextIncorrect,
      score: nextCorrect,
      max_score: items.length,
      accuracy: cumulativeAccuracy,
      error_patterns: errorPatternsSnapshot,
      activity_metrics: {
        question_index: currentIndex,
        target: currentQuestion.target,
        selected_option: opt,
        is_correct: isCorrect,
        tapped_items_count: countedCount,
      },
    }).catch(() => {});

    if (pendingTimerRef.current) {
      clearTimeout(pendingTimerRef.current);
    }
    pendingTimerRef.current = setTimeout(async () => {
      pendingTimerRef.current = null;
      if (currentIndex + 1 < items.length) {
        setCurrentIndex((prev) => prev + 1);
        setSelectedOption(null);
        setCountedCount(0);
        setTappedIndices(new Set());
      } else {
        const totalTime = Math.max(
          1,
          Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
        );
        const accuracy = Math.round((nextCorrect / items.length) * 100) / 100;
        const completionPayload = {
          score: nextCorrect,
          max_score: items.length,
          attempts_count: 1,
          items_attempted: nextAttempted,
          items_correct: nextCorrect,
          items_incorrect: nextIncorrect,
          accuracy,
          steps_completed: items.length,
          steps_total: items.length,
          error_patterns: errorPatternsSnapshot,
          activity_metrics: {
            client_duration_seconds: totalTime,
            questions_total: items.length,
            correct_answers: nextCorrect,
            incorrect_answers: nextIncorrect,
          },
        };
        pendingCompletionRef.current = {
          payload: completionPayload,
          accuracy,
          time_spent_seconds: totalTime,
        };

        try {
          const res = await completeSession(completionPayload);
          setResultSummary(
            buildConfirmedFeedbackResult(res, {
              accuracy,
              time_spent_seconds: totalTime,
            })
          );
          setModalOpen(true);
        } catch (err) {
          setResultSummary(
            buildFailedFeedbackResult(err, {
              accuracy,
              time_spent_seconds: totalTime,
            })
          );
          setModalOpen(true);
        }
      }
    }, transitionDelayMs);
  };

  const handleRetrySubmission = async () => {
    const pending = pendingCompletionRef.current;
    if (!pending) return;
    try {
      const res = await completeSession(pending.payload);
      setResultSummary(
        buildConfirmedFeedbackResult(res, {
          accuracy: pending.accuracy,
          time_spent_seconds: pending.time_spent_seconds,
        })
      );
    } catch (err) {
      setResultSummary(
        buildFailedFeedbackResult(err, {
          accuracy: pending.accuracy,
          time_spent_seconds: pending.time_spent_seconds,
        })
      );
    }
  };

  const handleRetry = () => {
    if (pendingTimerRef.current) {
      clearTimeout(pendingTimerRef.current);
      pendingTimerRef.current = null;
    }
    pendingCompletionRef.current = null;
    correctCountRef.current = 0;
    incorrectCountRef.current = 0;
    attemptedCountRef.current = 0;
    errorPatternsRef.current = [];
    sessionStartMsRef.current = Date.now();
    setModalOpen(false);
    setResultSummary(null);
    setCurrentIndex(0);
    setSelectedOption(null);
    setCountedCount(0);
    setTappedIndices(new Set());
    setCorrectCount(0);
    resetSession();
    speakCurrent();
  };

  const handleExit = async () => {
    if (isExiting) return;
    if (pendingTimerRef.current) {
      clearTimeout(pendingTimerRef.current);
      pendingTimerRef.current = null;
    }
    if (
      sessionId &&
      sessionStatus !== SESSION_CLIENT_STATES.COMPLETED &&
      sessionStatus !== SESSION_CLIENT_STATES.ABANDONED
    ) {
      setIsExiting(true);
      try {
        await abandonSession('CHILD_BACK_BUTTON');
      } catch {
        // Navigate even if offline abandonment call fails
      } finally {
        setIsExiting(false);
      }
    }
    onBack();
  };

  return (
    <div className="max-w-4xl mx-auto p-4 sm:p-6">
      {/* Activity Navigation Header */}
      <div className="flex items-center justify-between mb-6">
        <button
          type="button"
          onClick={handleExit}
          disabled={isExiting}
          className="flex items-center space-x-2 px-4 py-2.5 rounded-2xl bg-white border border-slate-200 text-slate-700 font-bold hover:bg-slate-50 transition-all touch-target-child disabled:opacity-60"
        >
          <ArrowLeft className="w-5 h-5" />
          <span>Back</span>
        </button>

        <div className="text-center">
          <span className="text-xs font-black uppercase tracking-wider text-blue-600 bg-blue-50 px-3 py-1 rounded-full">
            Mathematics • {level} {subLevel ? `(Sub-level ${subLevel})` : ''}
          </span>
          <h1 className="text-xl sm:text-2xl font-black text-slate-900 mt-1">
            Count the Animals
          </h1>
        </div>

        <button
          type="button"
          onClick={speakCurrent}
          className="p-3 rounded-2xl bg-blue-50 border border-blue-200 text-blue-700 hover:bg-blue-100 transition-all touch-target-child"
          title="Repeat Instruction"
        >
          <Volume2 className="w-5 h-5" />
        </button>
      </div>

      {/* Session Initialization Gate */}
      {!sessionId && (
        <div
          role="status"
          className={`mb-4 rounded-2xl p-4 border flex flex-col sm:flex-row items-center justify-between gap-3 ${
            sessionError
              ? 'bg-rose-50 border-rose-200 text-rose-900'
              : 'bg-blue-50 border-blue-200 text-blue-900'
          }`}
        >
          <p className="text-sm font-bold">
            {isStarting
              ? 'Starting your tracked practice session...'
              : sessionError?.message || 'Unable to start practice session.'}
          </p>
          {sessionError && !isStarting && (
            <button
              type="button"
              onClick={() => startSession().catch(() => {})}
              className="px-4 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-sm font-bold flex items-center space-x-2 touch-target-child"
            >
              <RotateCcw className="w-4 h-4" />
              <span>Retry Start Session</span>
            </button>
          )}
        </div>
      )}

      {/* Main Task Canvas */}
      <div className="bg-white rounded-3xl p-6 sm:p-10 border-2 border-slate-200 shadow-sm text-center mb-6">
        {currentQuestion.scaffold && (
          <div className="mb-4">
            <span className="inline-block bg-blue-50 text-blue-700 text-xs sm:text-sm font-black px-4 py-1.5 rounded-full border border-blue-200">
              💡 {currentQuestion.scaffold}
            </span>
          </div>
        )}

        <p className="text-lg sm:text-xl font-bold text-slate-700 mb-6">
          Tap each {currentQuestion.name} to count them:
        </p>

        {/* Counter items */}
        <div className="flex flex-wrap items-center justify-center gap-6 sm:gap-8 my-8 min-h-[160px]">
          {Array.from({ length: currentQuestion.target }).map((_, idx) => {
            const isTapped = tappedIndices.has(idx);
            return (
              <button
                key={idx}
                type="button"
                onClick={() => handleItemTap(idx)}
                disabled={!sessionReady}
                className={`text-6xl sm:text-7xl p-4 sm:p-6 rounded-3xl transition-all transform active:scale-95 touch-target-child disabled:opacity-60 ${
                  isTapped
                    ? 'bg-blue-100 border-4 border-blue-500 scale-105 ring-4 ring-blue-200'
                    : 'bg-slate-50 border-2 border-dashed border-slate-300 hover:bg-slate-100'
                }`}
              >
                {currentQuestion.item}
                {isTapped && (
                  <span className="block text-xs font-black text-blue-700 mt-1">
                    ✓ Counted
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <div className="inline-block bg-slate-100 px-6 py-2 rounded-full font-bold text-slate-700 mb-8">
          Counted so far: <span className="text-blue-600 font-black text-xl">{countedCount}</span>
        </div>

        {/* Multiple Choice Options */}
        <div>
          <p className="text-sm font-semibold text-slate-500 mb-3">
            How many did you count in total?
          </p>
          <div className="flex items-center justify-center gap-4 sm:gap-6">
            {currentQuestion.options.map((opt) => {
              const isSelected = selectedOption === opt;
              const isCorrect = opt === currentQuestion.target;
              return (
                <button
                  key={opt}
                  type="button"
                  onClick={() => handleSelectOption(opt)}
                  disabled={!sessionReady || selectedOption !== null}
                  className={`w-20 h-20 sm:w-24 sm:h-24 text-3xl font-black rounded-3xl border-3 transition-all flex items-center justify-center shadow-md touch-target-child disabled:opacity-70 ${
                    isSelected
                      ? isCorrect
                        ? 'bg-emerald-500 border-emerald-600 text-white ring-4 ring-emerald-200'
                        : 'bg-amber-500 border-amber-600 text-white ring-4 ring-amber-200'
                      : 'bg-white border-slate-300 text-slate-800 hover:border-blue-500 hover:bg-blue-50 active:scale-95'
                  }`}
                >
                  {opt}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Feedback Modal */}
      <FeedbackModal
        isOpen={modalOpen}
        result={resultSummary}
        onClose={handleExit}
        onRetry={handleRetry}
        onRetrySubmission={handleRetrySubmission}
        isRetryingSubmission={isSubmitting}
      />
    </div>
  );
}

export default function CountingActivity({
  onBack,
  activityData,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  contentApi = fetchActivityContent,
  initialContent = null,
  transitionDelayMs = 1200,
}) {
  const [contentStatus, setContentStatus] = useState(() => {
    if (initialContent) {
      const normalized = normalizeCountingItems(initialContent.items || initialContent);
      if (normalized) {
        return { loading: false, error: null, items: normalized };
      }
    }
    return { loading: true, error: null, items: [] };
  });

  useEffect(() => {
    let isCancelled = false;

    async function loadContent() {
      if (initialContent) return;

      const cacheKey = `nirmaan_content_math_counting_${level}_${subLevel || 'none'}`;
      const cached = getCachedContent(cacheKey);

      try {
        const fetchFn = contentApi || fetchActivityContent;
        const res = await fetchFn('math_counting', level, subLevel);
        if (isCancelled) return;

        const rawItems = res?.content?.items || res?.items;
        const validItems = normalizeCountingItems(rawItems);

        if (!validItems) {
          throw new Error('Invalid content structure received from server');
        }

        setCachedContent(cacheKey, validItems);
        setContentStatus({ loading: false, error: null, items: validItems });
      } catch (err) {
        if (isCancelled) return;

        // Check cache for matching difficulty first
        if (cached) {
          const validCached = normalizeCountingItems(cached);
          if (validCached) {
            setContentStatus({ loading: false, error: null, items: validCached });
            return;
          }
        }

        // Strict Level 1 / null offline fallback
        if (level === 'Level 1' && !subLevel) {
          setContentStatus({
            loading: false,
            error: null,
            items: CANONICAL_LEVEL_1_COUNTING_ITEMS,
          });
          return;
        }

        // For Level 1-A, Level 2, or unsupported combinations: block launch without fallback to Level 1
        setContentStatus({
          loading: false,
          error: {
            status: err?.status || 0,
            message:
              err?.status === 404
                ? 'This difficulty level is not currently available.'
                : 'Unable to load content for this activity. Please check your connection and try again.',
          },
          items: [],
        });
      }
    }

    loadContent();

    return () => {
      isCancelled = true;
    };
  }, [level, subLevel, initialContent, contentApi]);

  // 1. Loading State
  if (contentStatus.loading) {
    return (
      <div className="max-w-4xl mx-auto p-4 sm:p-6 text-center">
        <div role="status" className="bg-white rounded-3xl p-10 border-2 border-slate-200">
          <p className="text-lg font-bold text-slate-700">Loading activity content...</p>
        </div>
      </div>
    );
  }

  // 2. Content Unavailable State (Strict blocking for Level 1-A, Level 2, or unsupported)
  if (contentStatus.error) {
    return (
      <div className="max-w-4xl mx-auto p-4 sm:p-6 text-center">
        <div role="alert" className="bg-white rounded-3xl p-10 border-2 border-rose-200 bg-rose-50/50 shadow-sm">
          <h2 className="text-xl font-black text-rose-900 mb-2">Content Unavailable</h2>
          <p className="text-slate-700 mb-6 font-medium">
            {contentStatus.error.message}
          </p>
          <button
            type="button"
            onClick={onBack}
            className="px-6 py-3 rounded-2xl bg-blue-600 hover:bg-blue-700 text-white font-bold transition-all touch-target-child"
          >
            Back to Dashboard
          </button>
        </div>
      </div>
    );
  }

  return (
    <CountingGameplay
      items={contentStatus.items}
      onBack={onBack}
      level={level}
      subLevel={subLevel}
      assignmentId={assignmentId}
      sessionApi={sessionApi}
      transitionDelayMs={transitionDelayMs}
    />
  );
}
