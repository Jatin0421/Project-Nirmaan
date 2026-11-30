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
import { ArrowLeft, Volume2, Coins, RotateCcw } from 'lucide-react';

const CANONICAL_LEVEL_1_MONEY_SCENARIOS = [
  {
    item: 'Fresh Apple',
    emoji: '🍎',
    price: 5,
    given: 10,
    options: [3, 5, 2],
    correctChange: 5,
    currency: '₹',
  },
  {
    item: 'Drawing Pencil',
    emoji: '✏️',
    price: 2,
    given: 5,
    options: [2, 3, 4],
    correctChange: 3,
    currency: '₹',
  },
  {
    item: 'Toy Bus',
    emoji: '🚌',
    price: 10,
    given: 20,
    options: [5, 10, 15],
    correctChange: 10,
    currency: '₹',
  },
];

function normalizeMoneyScenarios(rawScenarios) {
  if (!Array.isArray(rawScenarios) || rawScenarios.length === 0) return null;
  const scenarios = [];
  for (const s of rawScenarios) {
    if (typeof s !== 'object' || s === null) return null;
    const item = String(s.item_name || s.item || 'Item');
    const emoji = String(s.emoji || '🛍️');
    const price = Number(s.price);
    const given = Number(s.given);
    const options = Array.isArray(s.change_options || s.options)
      ? (s.change_options || s.options).map(Number)
      : [];
    const correctChange =
      s.correct_change !== undefined
        ? Number(s.correct_change)
        : s.correctChange !== undefined
        ? Number(s.correctChange)
        : given - price;
    const currency = String(s.currency || '₹');
    const visualHint = s.visual_hint || null;

    if (!Number.isFinite(price) || !Number.isFinite(given) || options.length === 0) {
      return null;
    }

    scenarios.push({
      item,
      emoji,
      price,
      given,
      options,
      correctChange,
      currency,
      visualHint,
    });
  }
  return scenarios;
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
    // Ignore quota errors
  }
}

function MoneyChangeGameplay({
  scenarios,
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  transitionDelayMs = 1400,
}) {
  const { speakText } = useAuth();
  const [currentIndex, setCurrentIndex] = useState(0);
  const [selectedOption, setSelectedOption] = useState(null);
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
    activityId: 'math_money',
    assignmentId,
    level,
    subLevel,
    stepsTotal: scenarios.length,
    maxScore: scenarios.length,
    autoStart: true,
    api: sessionApi,
  });

  const scenario = scenarios[currentIndex] || scenarios[0] || null;
  const sessionReady =
    Boolean(sessionId) &&
    !isStarting &&
    !isExiting &&
    sessionStatus !== SESSION_CLIENT_STATES.ABANDONED;

  useEffect(() => {
    if (scenario) {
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
    if (scenario) {
      speakText(
        `The ${scenario.item} costs ${scenario.currency}${scenario.price}. You pay with ${scenario.currency}${scenario.given}. How much change should you get back?`
      );
    }
  };

  const handleSelect = async (opt) => {
    if (!sessionReady || selectedOption !== null || !scenario) return;
    setSelectedOption(opt);
    const isCorrect = opt === scenario.correctChange;
    const nextAttempted = attemptedCountRef.current + 1;
    const nextCorrect = correctCountRef.current + (isCorrect ? 1 : 0);
    const nextIncorrect = incorrectCountRef.current + (isCorrect ? 0 : 1);

    attemptedCountRef.current = nextAttempted;
    correctCountRef.current = nextCorrect;
    incorrectCountRef.current = nextIncorrect;

    if (isCorrect) {
      setCorrectCount(nextCorrect);
      speakText(
        `Correct! ${scenario.currency}${scenario.given} minus ${scenario.currency}${scenario.price} is ${scenario.currency}${scenario.correctChange}.`
      );
    } else {
      if (!errorPatternsRef.current.includes('CHANGE_ARITHMETIC_ERROR')) {
        errorPatternsRef.current = [...errorPatternsRef.current, 'CHANGE_ARITHMETIC_ERROR'];
      }
      speakText(
        `Nice try! ${scenario.currency}${scenario.given} minus ${scenario.currency}${scenario.price} equals ${scenario.currency}${scenario.correctChange}.`
      );
    }

    const cumulativeAccuracy = Math.round((nextCorrect / nextAttempted) * 100) / 100;
    const errorPatternsSnapshot = [...errorPatternsRef.current];

    reportProgress({
      event_id: `money_s_${currentIndex}`,
      steps_completed: nextAttempted,
      steps_total: scenarios.length,
      items_attempted: nextAttempted,
      items_correct: nextCorrect,
      items_incorrect: nextIncorrect,
      score: nextCorrect,
      max_score: scenarios.length,
      accuracy: cumulativeAccuracy,
      error_patterns: errorPatternsSnapshot,
      activity_metrics: {
        scenario_index: currentIndex,
        item: scenario.item,
        price: scenario.price,
        given: scenario.given,
        selected_change: opt,
        correct_change: scenario.correctChange,
        is_correct: isCorrect,
      },
    }).catch(() => {});

    if (pendingTimerRef.current) {
      clearTimeout(pendingTimerRef.current);
    }
    pendingTimerRef.current = setTimeout(async () => {
      pendingTimerRef.current = null;
      if (currentIndex + 1 < scenarios.length) {
        setCurrentIndex((prev) => prev + 1);
        setSelectedOption(null);
      } else {
        const totalTime = Math.max(
          1,
          Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
        );
        const accuracy = Math.round((nextCorrect / scenarios.length) * 100) / 100;
        const completionPayload = {
          score: nextCorrect,
          max_score: scenarios.length,
          attempts_count: 1,
          items_attempted: nextAttempted,
          items_correct: nextCorrect,
          items_incorrect: nextIncorrect,
          accuracy,
          steps_completed: scenarios.length,
          steps_total: scenarios.length,
          error_patterns: errorPatternsSnapshot,
          activity_metrics: {
            client_duration_seconds: totalTime,
            scenarios_total: scenarios.length,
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
        // Allow user exit even if offline
      } finally {
        setIsExiting(false);
      }
    }
    onBack();
  };

  return (
    <div className="max-w-4xl mx-auto p-4 sm:p-6">
      {/* Header */}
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
          <span className="text-xs font-black uppercase tracking-wider text-emerald-700 bg-emerald-50 px-3 py-1 rounded-full">
            Practical Mathematics • {level} {subLevel ? `(Sub-level ${subLevel})` : ''}
          </span>
          <h1 className="text-xl sm:text-2xl font-black text-slate-900 mt-1">
            Market Store
          </h1>
        </div>

        <button
          type="button"
          onClick={speakCurrent}
          className="p-3 rounded-2xl bg-emerald-50 border border-emerald-200 text-emerald-700 hover:bg-emerald-100 transition-all touch-target-child"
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
              : 'bg-emerald-50 border-emerald-200 text-emerald-900'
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

      {/* Main Market Scene */}
      <div className="bg-white rounded-3xl p-6 sm:p-10 border-2 border-slate-200 shadow-sm text-center mb-6">
        {scenario.visualHint && (
          <div className="mb-6">
            <span className="inline-block bg-emerald-50 text-emerald-800 text-xs sm:text-sm font-black px-4 py-1.5 rounded-full border border-emerald-200">
              💡 {scenario.visualHint}
            </span>
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 items-center mb-8">
          {/* Item Card */}
          <div className="bg-slate-50 p-6 rounded-3xl border border-slate-200 flex flex-col items-center justify-center">
            <span className="text-7xl mb-3">{scenario.emoji}</span>
            <h3 className="text-xl font-bold text-slate-900">{scenario.item}</h3>
            <div className="mt-2 inline-flex items-center space-x-1.5 bg-emerald-100 text-emerald-800 px-4 py-1.5 rounded-full font-black text-lg">
              <Coins className="w-4 h-4" />
              <span>Price: {scenario.currency}{scenario.price}</span>
            </div>
          </div>

          {/* Payment Card */}
          <div className="bg-slate-50 p-6 rounded-3xl border border-slate-200 flex flex-col items-center justify-center">
            <div className="w-36 h-20 bg-emerald-600 text-white rounded-2xl flex flex-col items-center justify-center font-black shadow-md mb-3 border-2 border-emerald-700">
              <span className="text-xs opacity-90">RESERVE BANK OF INDIA</span>
              <span className="text-2xl tracking-wider">{scenario.currency}{scenario.given}</span>
            </div>
            <p className="text-sm font-bold text-slate-600">
              You paid with {scenario.currency}{scenario.given} note
            </p>
          </div>
        </div>

        {/* Change calculation prompt */}
        <div className="bg-blue-50 border border-blue-200 rounded-2xl p-4 mb-8">
          <p className="text-lg font-bold text-blue-950">
            How much change should the shopkeeper return?
          </p>
          <p className="text-sm text-blue-700">
            {scenario.currency}{scenario.given} (Paid) − {scenario.currency}{scenario.price} (Price) = ?
          </p>
        </div>

        {/* Change Options */}
        <div className="flex items-center justify-center gap-4 sm:gap-6">
          {scenario.options.map((opt) => {
            const isSelected = selectedOption === opt;
            const isCorrect = opt === scenario.correctChange;
            return (
              <button
                key={opt}
                type="button"
                onClick={() => handleSelect(opt)}
                disabled={!sessionReady || selectedOption !== null}
                className={`w-24 h-24 sm:w-28 sm:h-28 text-2xl font-black rounded-3xl border-3 transition-all flex flex-col items-center justify-center shadow-md touch-target-child disabled:opacity-70 ${
                  isSelected
                    ? isCorrect
                      ? 'bg-emerald-500 border-emerald-600 text-white ring-4 ring-emerald-200'
                      : 'bg-amber-500 border-amber-600 text-white ring-4 ring-amber-200'
                    : 'bg-white border-slate-300 text-slate-800 hover:border-emerald-500 hover:bg-emerald-50 active:scale-95'
                }`}
              >
                <Coins className="w-5 h-5 mb-1 opacity-75" />
                <span>{scenario.currency}{opt}</span>
              </button>
            );
          })}
        </div>
      </div>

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

export default function MoneyChangeActivity({
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  contentApi = fetchActivityContent,
  initialContent = null,
  transitionDelayMs = 1400,
}) {
  const [contentStatus, setContentStatus] = useState(() => {
    if (initialContent) {
      const normalized = normalizeMoneyScenarios(
        initialContent.scenarios || initialContent
      );
      if (normalized) {
        return { loading: false, error: null, scenarios: normalized };
      }
    }
    return { loading: true, error: null, scenarios: [] };
  });

  useEffect(() => {
    let isCancelled = false;

    async function loadContent() {
      if (initialContent) return;

      const cacheKey = `nirmaan_content_math_money_${level}_${subLevel || 'none'}`;
      const cached = getCachedContent(cacheKey);

      try {
        const fetchFn = contentApi || fetchActivityContent;
        const res = await fetchFn('math_money', level, subLevel);
        if (isCancelled) return;

        const rawScenarios = res?.content?.scenarios || res?.scenarios;
        const validScenarios = normalizeMoneyScenarios(rawScenarios);

        if (!validScenarios) {
          throw new Error('Invalid content structure received from server');
        }

        setCachedContent(cacheKey, validScenarios);
        setContentStatus({ loading: false, error: null, scenarios: validScenarios });
      } catch (err) {
        if (isCancelled) return;

        // Check cache for matching difficulty first
        if (cached) {
          const validCached = normalizeMoneyScenarios(cached);
          if (validCached) {
            setContentStatus({ loading: false, error: null, scenarios: validCached });
            return;
          }
        }

        // Strict Level 1 / null offline fallback
        if (level === 'Level 1' && !subLevel) {
          setContentStatus({
            loading: false,
            error: null,
            scenarios: CANONICAL_LEVEL_1_MONEY_SCENARIOS,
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
          scenarios: [],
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
            className="px-6 py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold transition-all touch-target-child"
          >
            Back to Dashboard
          </button>
        </div>
      </div>
    );
  }

  return (
    <MoneyChangeGameplay
      scenarios={contentStatus.scenarios}
      onBack={onBack}
      level={level}
      subLevel={subLevel}
      assignmentId={assignmentId}
      sessionApi={sessionApi}
      transitionDelayMs={transitionDelayMs}
    />
  );
}
