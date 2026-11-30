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
import { ArrowLeft, HelpCircle, RotateCcw } from 'lucide-react';

// ============================================================================
// CANONICAL LEVEL 1 BASELINE CONTENT CONTRACT (Phase 2B.1 / 2B.5)
// ============================================================================
export const CANONICAL_L1_MEMORY_CONTENT = {
  cards: [
    { id: 'c1', pair_id: 'p1', label: 'Cat', emoji: '🐱' },
    { id: 'c2', pair_id: 'p1', label: 'Cat', emoji: '🐱' },
    { id: 'c3', pair_id: 'p2', label: 'Dog', emoji: '🐶' },
    { id: 'c4', pair_id: 'p2', label: 'Dog', emoji: '🐶' },
    { id: 'c5', pair_id: 'p3', label: 'Car', emoji: '🚗' },
    { id: 'c6', pair_id: 'p3', label: 'Car', emoji: '🚗' },
  ],
  total_pairs: 3,
  mismatch_delay_ms: 900,
  ideal_flips_baseline: 6,
};

// ============================================================================
// CONTENT VALIDATION & NORMALIZATION
// ============================================================================
export function normalizeMemoryContent(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const cardsRaw = Array.isArray(raw.cards) ? raw.cards : null;
  if (!cardsRaw || cardsRaw.length < 2 || cardsRaw.length % 2 !== 0) return null;

  const cards = cardsRaw.map((c) => ({
    id: String(c.id),
    pairId: String(c.pair_id || c.pairId || c.id),
    name: String(c.label || c.name || ''),
    emoji: String(c.emoji || '❓'),
  }));

  const totalPairs =
    typeof raw.total_pairs === 'number' && raw.total_pairs > 0
      ? raw.total_pairs
      : Math.floor(cards.length / 2);

  const mismatchDelayMs =
    typeof raw.mismatch_delay_ms === 'number' && raw.mismatch_delay_ms > 0
      ? raw.mismatch_delay_ms
      : 900;

  const idealFlipsBaseline =
    typeof raw.ideal_flips_baseline === 'number' && raw.ideal_flips_baseline > 0
      ? raw.ideal_flips_baseline
      : totalPairs * 2;

  return {
    cards,
    total_pairs: totalPairs,
    mismatch_delay_ms: mismatchDelayMs,
    ideal_flips_baseline: idealFlipsBaseline,
  };
}

// SessionStorage Cache Helpers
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

// ============================================================================
// GAMEPLAY COMPONENT
// ============================================================================
export function MemoryCardsGameplay({
  content,
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  mismatchDelayMs: propMismatchDelayMs,
  initialCards = null,
}) {
  const { speakText } = useAuth();

  const totalPairsCount = content.total_pairs;
  const mismatchDelayMs = propMismatchDelayMs || content.mismatch_delay_ms || 900;
  const idealFlipsBaseline = content.ideal_flips_baseline || totalPairsCount * 2;

  const buildDeck = () => {
    if (Array.isArray(initialCards) && initialCards.length === content.cards.length) {
      return [...initialCards];
    }
    return [...content.cards].sort(() => Math.random() - 0.5);
  };

  const [cards, setCards] = useState(() => buildDeck());
  const [flippedIndices, setFlippedIndices] = useState([]);
  const [matchedPairs, setMatchedPairs] = useState(new Set());
  const [totalFlips, setTotalFlips] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [resultSummary, setResultSummary] = useState(null);
  const [isExiting, setIsExiting] = useState(false);

  const sessionStartMsRef = useRef(Date.now());
  const totalFlipsRef = useRef(0);
  const incorrectMatchesRef = useRef(0);
  const progressSeqRef = useRef(0);
  const finishedRef = useRef(false);
  const mismatchTimerRef = useRef(null);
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
    activityId: 'mem_cards',
    assignmentId,
    level,
    subLevel,
    stepsTotal: totalPairsCount,
    maxScore: 100,
    autoStart: true,
    api: sessionApi,
  });

  const sessionReady =
    Boolean(sessionId) &&
    !isStarting &&
    !isExiting &&
    !finishedRef.current &&
    sessionStatus !== SESSION_CLIENT_STATES.ABANDONED;

  useEffect(() => {
    speakText('Find and match the pairs of animals and vehicles!');
    sessionStartMsRef.current = Date.now();
    return () => {
      if (mismatchTimerRef.current) {
        clearTimeout(mismatchTimerRef.current);
        mismatchTimerRef.current = null;
      }
    };
  }, []);

  const computeAccuracy = (flipsCount) =>
    Math.round(
      Math.max(
        0.5,
        Math.min(1.0, idealFlipsBaseline / Math.max(idealFlipsBaseline, flipsCount))
      ) * 100
    ) / 100;

  const handleCardClick = (idx) => {
    if (
      !sessionReady ||
      flippedIndices.length === 2 ||
      flippedIndices.includes(idx) ||
      matchedPairs.has(cards[idx].pairId)
    ) {
      return;
    }

    const nextFlipped = [...flippedIndices, idx];
    const nextTotalFlips = totalFlipsRef.current + 1;
    totalFlipsRef.current = nextTotalFlips;
    setFlippedIndices(nextFlipped);
    setTotalFlips(nextTotalFlips);

    if (nextFlipped.length === 2) {
      const card1 = cards[nextFlipped[0]];
      const card2 = cards[nextFlipped[1]];

      if (card1.pairId === card2.pairId) {
        // Match!
        const nextMatched = new Set(matchedPairs);
        nextMatched.add(card1.pairId);
        setMatchedPairs(nextMatched);
        setFlippedIndices([]);
        speakText(`Match found! ${card1.name}.`);

        progressSeqRef.current += 1;
        const seq = progressSeqRef.current;
        const pairsChecked = nextMatched.size + incorrectMatchesRef.current;
        const runningAcc = computeAccuracy(nextTotalFlips);

        reportProgress({
          event_id: `mem_pair_${seq}`,
          steps_completed: nextMatched.size,
          steps_total: totalPairsCount,
          items_attempted: pairsChecked,
          items_correct: nextMatched.size,
          items_incorrect: incorrectMatchesRef.current,
          score: Math.round(runningAcc * 100),
          max_score: 100,
          accuracy: runningAcc,
          error_patterns:
            nextTotalFlips > idealFlipsBaseline * 2 ? ['EXTRA_MEMORY_RECALL_ATTEMPTS'] : [],
          activity_metrics: {
            matched_pairs: nextMatched.size,
            total_pairs: totalPairsCount,
            total_flips: nextTotalFlips,
            incorrect_matches: incorrectMatchesRef.current,
            last_matched_pair: card1.pairId,
          },
        }).catch(() => {});

        // Check completion using synchronous refs (eliminates final-flip stale state race)
        if (nextMatched.size === totalPairsCount && !finishedRef.current) {
          finishedRef.current = true;
          finishActivity(nextMatched.size, nextTotalFlips, incorrectMatchesRef.current);
        }
      } else {
        // Mismatch: track incorrect pair check & flip back cleanly
        incorrectMatchesRef.current += 1;
        const nextIncorrect = incorrectMatchesRef.current;
        progressSeqRef.current += 1;
        const seq = progressSeqRef.current;

        reportProgress({
          event_id: `mem_pair_${seq}`,
          steps_completed: matchedPairs.size,
          steps_total: totalPairsCount,
          items_attempted: matchedPairs.size + nextIncorrect,
          items_correct: matchedPairs.size,
          items_incorrect: nextIncorrect,
          error_patterns:
            nextTotalFlips > idealFlipsBaseline * 2 ? ['EXTRA_MEMORY_RECALL_ATTEMPTS'] : [],
          activity_metrics: {
            matched_pairs: matchedPairs.size,
            total_pairs: totalPairsCount,
            total_flips: nextTotalFlips,
            incorrect_matches: nextIncorrect,
          },
        }).catch(() => {});

        if (mismatchTimerRef.current) {
          clearTimeout(mismatchTimerRef.current);
        }
        mismatchTimerRef.current = setTimeout(() => {
          mismatchTimerRef.current = null;
          setFlippedIndices([]);
        }, mismatchDelayMs);
      }
    }
  };

  const finishActivity = async (matchesFound, finalFlips, finalIncorrectMatches) => {
    const totalTime = Math.max(
      1,
      Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
    );
    const accuracy = computeAccuracy(finalFlips);
    const errorPatterns =
      finalFlips > idealFlipsBaseline * 2 ? ['EXTRA_MEMORY_RECALL_ATTEMPTS'] : [];
    const pairsEvaluated = matchesFound + finalIncorrectMatches;

    const completionPayload = {
      score: Math.round(accuracy * 100),
      max_score: 100,
      attempts_count: 1,
      items_attempted: pairsEvaluated,
      items_correct: matchesFound,
      items_incorrect: finalIncorrectMatches,
      accuracy,
      steps_completed: matchesFound,
      steps_total: totalPairsCount,
      error_patterns: errorPatterns,
      activity_metrics: {
        client_duration_seconds: totalTime,
        matched_pairs: matchesFound,
        total_pairs: totalPairsCount,
        total_flips: finalFlips,
        incorrect_matches: finalIncorrectMatches,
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
    if (mismatchTimerRef.current) {
      clearTimeout(mismatchTimerRef.current);
      mismatchTimerRef.current = null;
    }
    pendingCompletionRef.current = null;
    totalFlipsRef.current = 0;
    incorrectMatchesRef.current = 0;
    progressSeqRef.current = 0;
    finishedRef.current = false;
    sessionStartMsRef.current = Date.now();
    setModalOpen(false);
    setResultSummary(null);
    setFlippedIndices([]);
    setMatchedPairs(new Set());
    setTotalFlips(0);
    setCards(buildDeck());
    resetSession();
    speakText('Find and match the pairs!');
  };

  const handleExit = async () => {
    if (isExiting) return;
    if (mismatchTimerRef.current) {
      clearTimeout(mismatchTimerRef.current);
      mismatchTimerRef.current = null;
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
        // Navigate even if offline abandonment fails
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
          <span className="text-xs font-black uppercase tracking-wider text-amber-700 bg-amber-50 px-3 py-1 rounded-full">
            Cognitive & Memory • Animals & Vehicles
          </span>
          <h1 className="text-xl sm:text-2xl font-black text-slate-900 mt-1">Card Matching</h1>
        </div>

        <div
          data-testid="matches-indicator"
          className="bg-amber-100 text-amber-900 font-bold px-4 py-2 rounded-2xl text-sm"
        >
          Matches: {matchedPairs.size} / {totalPairsCount}
        </div>
      </div>

      {/* Session Initialization Gate */}
      {!sessionId && (
        <div
          role="status"
          className={`mb-4 rounded-2xl p-4 border flex flex-col sm:flex-row items-center justify-between gap-3 ${
            sessionError
              ? 'bg-rose-50 border-rose-200 text-rose-900'
              : 'bg-amber-50 border-amber-200 text-amber-900'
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

      {/* Cards Grid */}
      <div className="bg-white rounded-3xl p-6 sm:p-10 border-2 border-slate-200 shadow-sm text-center mb-6">
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-4 sm:gap-6 max-w-2xl mx-auto">
          {cards.map((card, idx) => {
            const isFlipped = flippedIndices.includes(idx) || matchedPairs.has(card.pairId);
            const isMatched = matchedPairs.has(card.pairId);

            return (
              <button
                key={card.id}
                type="button"
                data-testid="memory-card"
                data-testid-card-id={card.id}
                disabled={!sessionReady}
                onClick={() => handleCardClick(idx)}
                className={`h-36 sm:h-44 rounded-3xl text-5xl sm:text-6xl flex flex-col items-center justify-center transition-all duration-300 transform shadow-md touch-target-child disabled:opacity-70 ${
                  isFlipped
                    ? isMatched
                      ? 'bg-emerald-100 border-4 border-emerald-500 scale-95 ring-2 ring-emerald-300'
                      : 'bg-white border-4 border-blue-500 scale-105'
                    : 'bg-gradient-to-br from-blue-500 to-indigo-600 border-4 border-blue-400 text-white hover:brightness-110 active:scale-95'
                }`}
              >
                {isFlipped ? (
                  <>
                    <span>{card.emoji}</span>
                    <span className="text-xs font-black text-slate-700 mt-2">{card.name}</span>
                  </>
                ) : (
                  <HelpCircle className="w-12 h-12 text-blue-200 opacity-80" />
                )}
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

// ============================================================================
// ACTIVITY CONTAINER (DEFAULT EXPORT)
// ============================================================================
export default function MemoryCardsActivity({
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  initialContent = null,
  initialCards = null,
  contentApi = null,
  mismatchDelayMs = 900,
}) {
  const [contentStatus, setContentStatus] = useState({
    loading: true,
    error: null,
    content: null,
  });

  useEffect(() => {
    let isCancelled = false;
    const cacheKey = `nirmaan_content_mem_cards_${level}_${subLevel || 'default'}`;

    async function loadContent() {
      // 1. Initial content override (e.g. tests)
      if (initialContent) {
        const validInitial = normalizeMemoryContent(initialContent);
        if (validInitial) {
          setContentStatus({ loading: false, error: null, content: validInitial });
          return;
        }
      }

      // If initialCards prop was passed directly (legacy tests)
      if (Array.isArray(initialCards) && initialCards.length >= 2) {
        const cards = initialCards.map((c) => ({
          id: String(c.id),
          pairId: String(c.pairId || c.pair_id || c.id),
          name: String(c.name || c.label || ''),
          emoji: String(c.emoji || '❓'),
        }));
        setContentStatus({
          loading: false,
          error: null,
          content: {
            cards,
            total_pairs: Math.floor(cards.length / 2),
            mismatch_delay_ms: mismatchDelayMs,
            ideal_flips_baseline: cards.length,
          },
        });
        return;
      }

      const cached = getCachedContent(cacheKey);

      try {
        const fetchFn = contentApi || fetchActivityContent;
        const res = await fetchFn('mem_cards', level, subLevel);
        if (isCancelled) return;

        const rawContent = res?.content || res;
        const validContent = normalizeMemoryContent(rawContent);

        if (!validContent) {
          throw new Error('Invalid memory cards content structure received from server');
        }

        setCachedContent(cacheKey, validContent);
        setContentStatus({ loading: false, error: null, content: validContent });
      } catch (err) {
        if (isCancelled) return;

        // Check sessionStorage cache for matching difficulty
        if (cached) {
          const validCached = normalizeMemoryContent(cached);
          if (validCached) {
            setContentStatus({ loading: false, error: null, content: validCached });
            return;
          }
        }

        // Strict Level 1 / null offline fallback
        if (level === 'Level 1' && !subLevel) {
          setContentStatus({
            loading: false,
            error: null,
            content: normalizeMemoryContent(CANONICAL_L1_MEMORY_CONTENT),
          });
          return;
        }

        // For Level 2, Level 3, or Sub-levels: block launch without fallback to Level 1
        setContentStatus({
          loading: false,
          error: {
            status: err?.status || 0,
            message:
              err?.status === 404
                ? 'This difficulty level is not currently available.'
                : 'Unable to load content for this activity. Please check your connection and try again.',
          },
          content: null,
        });
      }
    }

    loadContent();

    return () => {
      isCancelled = true;
    };
  }, [level, subLevel, initialContent, initialCards, contentApi, mismatchDelayMs]);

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

  // 2. Content Unavailable State (Strict blocking for Level 2 or unsupported)
  if (contentStatus.error) {
    return (
      <div className="max-w-4xl mx-auto p-4 sm:p-6 text-center">
        <div
          role="alert"
          className="bg-white rounded-3xl p-10 border-2 border-rose-200 bg-rose-50/50 shadow-sm"
        >
          <h2 className="text-xl font-black text-rose-900 mb-2">Content Unavailable</h2>
          <p className="text-slate-700 mb-6 font-medium">{contentStatus.error.message}</p>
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
    <MemoryCardsGameplay
      content={contentStatus.content}
      onBack={onBack}
      level={level}
      subLevel={subLevel}
      assignmentId={assignmentId}
      sessionApi={sessionApi}
      mismatchDelayMs={mismatchDelayMs}
      initialCards={initialCards}
    />
  );
}
