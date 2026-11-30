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
import { ArrowLeft, Volume2, RotateCcw } from 'lucide-react';

const CANONICAL_LEVEL_1_PHONICS_ITEMS = [
  {
    letter: 'A',
    sound: 'ah',
    spokenPrompt: 'A makes the sound Ah. Which word begins with Ah?',
    correctWord: 'Apple',
    correctEmoji: '🍎',
    options: [
      { word: 'Apple', emoji: '🍎' },
      { word: 'Ball', emoji: '⚽' },
      { word: 'Cat', emoji: '🐱' },
    ],
  },
  {
    letter: 'B',
    sound: 'buh',
    spokenPrompt: 'B makes the sound Buh. Which word begins with Buh?',
    correctWord: 'Ball',
    correctEmoji: '⚽',
    options: [
      { word: 'Dog', emoji: '🐶' },
      { word: 'Ball', emoji: '⚽' },
      { word: 'Duck', emoji: '🦆' },
    ],
  },
  {
    letter: 'C',
    sound: 'kuh',
    spokenPrompt: 'C makes the sound Kuh. Which word begins with Kuh?',
    correctWord: 'Cat',
    correctEmoji: '🐱',
    options: [
      { word: 'Apple', emoji: '🍎' },
      { word: 'Fish', emoji: '🐟' },
      { word: 'Cat', emoji: '🐱' },
    ],
  },
];

function normalizePhonicsItems(rawQuestions) {
  const list = Array.isArray(rawQuestions)
    ? rawQuestions
    : Array.isArray(rawQuestions?.questions)
    ? rawQuestions.questions
    : null;

  if (!list || list.length === 0) return null;

  const questions = [];
  for (const it of list) {
    if (typeof it !== 'object' || it === null) return null;
    const letter = String(it.letter || '').trim();
    const sound = String(it.sound || '').trim();
    const spokenPrompt = String(it.spokenPrompt || it.spoken_prompt || '').trim();
    const correctWord = String(it.correctWord || it.correct_word || '').trim();
    const correctEmoji = String(it.correctEmoji || it.correct_emoji || '').trim();
    const optionsRaw = Array.isArray(it.options) ? it.options : [];

    if (!letter || !sound || !correctWord || optionsRaw.length === 0) {
      return null;
    }

    const options = optionsRaw.map((opt) => ({
      word: String(opt.word || '').trim(),
      emoji: String(opt.emoji || '').trim(),
    }));

    questions.push({
      letter,
      sound,
      spokenPrompt: spokenPrompt || `Letter ${letter} says ${sound}. Which word begins with this sound?`,
      correctWord,
      correctEmoji,
      options,
    });
  }

  return questions;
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

function PhonicsGameplay({
  questions,
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  transitionDelayMs = 1300,
}) {
  const { speakText } = useAuth();
  const [currentIndex, setCurrentIndex] = useState(0);
  const [selectedWord, setSelectedWord] = useState(null);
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
    activityId: 'lit_phonics',
    assignmentId,
    level,
    subLevel,
    stepsTotal: questions.length,
    maxScore: questions.length,
    autoStart: true,
    api: sessionApi,
  });

  const currentQ = questions[currentIndex] || questions[0];
  const sessionReady =
    Boolean(sessionId) &&
    !isStarting &&
    !isExiting &&
    sessionStatus !== SESSION_CLIENT_STATES.ABANDONED;

  useEffect(() => {
    speakCurrent();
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
    if (currentQ) {
      speakText(currentQ.spokenPrompt);
    }
  };

  const handleSelect = async (opt) => {
    if (!sessionReady || selectedWord !== null) return;
    setSelectedWord(opt.word);
    const isCorrect = opt.word === currentQ.correctWord;
    const nextAttempted = attemptedCountRef.current + 1;
    const nextCorrect = correctCountRef.current + (isCorrect ? 1 : 0);
    const nextIncorrect = incorrectCountRef.current + (isCorrect ? 0 : 1);

    attemptedCountRef.current = nextAttempted;
    correctCountRef.current = nextCorrect;
    incorrectCountRef.current = nextIncorrect;

    if (isCorrect) {
      setCorrectCount(nextCorrect);
      speakText(`Yes! ${currentQ.letter} is for ${currentQ.correctWord}.`);
    } else {
      if (!errorPatternsRef.current.includes('PHONIC_LETTER_MISMATCH')) {
        errorPatternsRef.current = [...errorPatternsRef.current, 'PHONIC_LETTER_MISMATCH'];
      }
      speakText(`Good try! ${currentQ.letter} is for ${currentQ.correctWord}.`);
    }

    const cumulativeAccuracy = Math.round((nextCorrect / nextAttempted) * 100) / 100;
    const errorPatternsSnapshot = [...errorPatternsRef.current];

    reportProgress({
      event_id: `phonics_q_${currentIndex}`,
      steps_completed: nextAttempted,
      steps_total: questions.length,
      items_attempted: nextAttempted,
      items_correct: nextCorrect,
      items_incorrect: nextIncorrect,
      score: nextCorrect,
      max_score: questions.length,
      accuracy: cumulativeAccuracy,
      error_patterns: errorPatternsSnapshot,
      activity_metrics: {
        question_index: currentIndex,
        letter: currentQ.letter,
        sound: currentQ.sound,
        selected_word: opt.word,
        correct_word: currentQ.correctWord,
        is_correct: isCorrect,
      },
    }).catch(() => {});

    if (pendingTimerRef.current) {
      clearTimeout(pendingTimerRef.current);
    }
    pendingTimerRef.current = setTimeout(async () => {
      pendingTimerRef.current = null;
      if (currentIndex + 1 < questions.length) {
        setCurrentIndex((prev) => prev + 1);
        setSelectedWord(null);
      } else {
        const totalTime = Math.max(
          1,
          Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
        );
        const accuracy = Math.round((nextCorrect / questions.length) * 100) / 100;
        const completionPayload = {
          score: nextCorrect,
          max_score: questions.length,
          attempts_count: 1,
          items_attempted: nextAttempted,
          items_correct: nextCorrect,
          items_incorrect: nextIncorrect,
          accuracy,
          steps_completed: questions.length,
          steps_total: questions.length,
          error_patterns: errorPatternsSnapshot,
          activity_metrics: {
            client_duration_seconds: totalTime,
            questions_total: questions.length,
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
    setSelectedWord(null);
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
          <span className="text-xs font-black uppercase tracking-wider text-blue-600 bg-blue-50 px-3 py-1 rounded-full">
            Literacy • Phonics & Sound Explorer
          </span>
          <h1 className="text-xl sm:text-2xl font-black text-slate-900 mt-1">
            Letter Sound Matching
          </h1>
        </div>

        <button
          type="button"
          onClick={speakCurrent}
          className="p-3 rounded-2xl bg-blue-50 border border-blue-200 text-blue-700 hover:bg-blue-100 transition-all touch-target-child"
          title="Repeat Spoken Sound"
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

      {/* Main Phonics Display */}
      <div className="bg-white rounded-3xl p-6 sm:p-10 border-2 border-slate-200 shadow-sm text-center mb-6">
        {/* Letter & Sound Banner */}
        <div className="flex flex-col items-center justify-center mb-8">
          <div className="w-32 h-32 rounded-3xl bg-blue-600 text-white flex items-center justify-center font-black text-7xl shadow-lg border-4 border-blue-700">
            {currentQ.letter}
          </div>
          <p className="text-xl font-bold text-slate-800 mt-4">
            Letter <span className="text-blue-600 font-extrabold">{currentQ.letter}</span> says{' '}
            <span className="text-emerald-600 font-black">"{currentQ.sound}"</span>
          </p>
        </div>

        {/* Word and Picture Options */}
        <p className="text-slate-500 font-medium mb-4">
          Tap the picture that begins with this letter sound:
        </p>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 sm:gap-6">
          {currentQ.options.map((opt) => {
            const isSelected = selectedWord === opt.word;
            const isCorrect = opt.word === currentQ.correctWord;
            return (
              <button
                key={opt.word}
                type="button"
                onClick={() => handleSelect(opt)}
                disabled={!sessionReady || selectedWord !== null}
                className={`p-6 rounded-3xl border-3 transition-all flex flex-col items-center justify-center shadow-sm touch-target-child disabled:opacity-70 ${
                  isSelected
                    ? isCorrect
                      ? 'bg-emerald-500 border-emerald-600 text-white ring-4 ring-emerald-200'
                      : 'bg-amber-500 border-amber-600 text-white ring-4 ring-amber-200'
                    : 'bg-slate-50 border-slate-200 text-slate-800 hover:bg-blue-50 hover:border-blue-400 active:scale-95'
                }`}
              >
                <span className="text-6xl mb-3">{opt.emoji}</span>
                <span className="text-2xl font-black">{opt.word}</span>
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

export default function PhonicsActivity({
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  contentApi,
  initialContent,
  transitionDelayMs = 1300,
}) {
  const [contentStatus, setContentStatus] = useState({
    loading: true,
    error: null,
    questions: [],
  });

  useEffect(() => {
    let isCancelled = false;
    const cacheKey = `nirmaan_content_lit_phonics_${level}_${subLevel || 'default'}`;

    async function loadContent() {
      if (initialContent) {
        const validInitial = normalizePhonicsItems(initialContent);
        if (validInitial) {
          setContentStatus({ loading: false, error: null, questions: validInitial });
          return;
        }
      }

      const cached = getCachedContent(cacheKey);

      try {
        const fetchFn = contentApi || fetchActivityContent;
        const res = await fetchFn('lit_phonics', level, subLevel);
        if (isCancelled) return;

        const rawQuestions = res?.content?.questions || res?.content || res?.questions;
        const validQuestions = normalizePhonicsItems(rawQuestions);

        if (!validQuestions) {
          throw new Error('Invalid content structure received from server');
        }

        setCachedContent(cacheKey, validQuestions);
        setContentStatus({ loading: false, error: null, questions: validQuestions });
      } catch (err) {
        if (isCancelled) return;

        // Check cache for matching difficulty first
        if (cached) {
          const validCached = normalizePhonicsItems(cached);
          if (validCached) {
            setContentStatus({ loading: false, error: null, questions: validCached });
            return;
          }
        }

        // Strict Level 1 / null offline fallback
        if (level === 'Level 1' && !subLevel) {
          setContentStatus({
            loading: false,
            error: null,
            questions: CANONICAL_LEVEL_1_PHONICS_ITEMS,
          });
          return;
        }

        // For Level 2 or unsupported combinations: block launch without fallback to Level 1
        setContentStatus({
          loading: false,
          error: {
            status: err?.status || 0,
            message:
              err?.status === 404
                ? 'This difficulty level is not currently available.'
                : 'Unable to load content for this activity. Please check your connection and try again.',
          },
          questions: [],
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

  // 2. Content Unavailable State (Strict blocking for Level 2 or unsupported)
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
    <PhonicsGameplay
      questions={contentStatus.questions}
      onBack={onBack}
      level={level}
      subLevel={subLevel}
      assignmentId={assignmentId}
      sessionApi={sessionApi}
      transitionDelayMs={transitionDelayMs}
    />
  );
}
