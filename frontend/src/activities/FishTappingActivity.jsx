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
import { ArrowLeft, ShieldAlert, RotateCcw } from 'lucide-react';

const CANONICAL_LEVEL_1_FISH_CONFIG = {
  speed: 0.9,
  target_size: 70,
  fish_count: 3,
  distractor_count: 5,
  distractor_type: 'bubbles',
  duration_seconds: 25,
  tick_interval_ms: 1000,
};

function normalizeFishConfig(rawConfig) {
  if (!rawConfig || typeof rawConfig !== 'object') return null;

  const content = rawConfig.content || rawConfig;

  const speed = Number(content.speed);
  const targetSize = Number(content.target_size ?? content.targetSize);
  const fishCount = Number(content.fish_count ?? content.fishCount);
  const distractorCount = Number(content.distractor_count ?? content.distractorCount ?? 5);
  const durationSeconds = Number(content.duration_seconds ?? content.durationSeconds ?? 25);
  const tickIntervalMs = Number(content.tick_interval_ms ?? content.tickIntervalMs ?? 1000);

  if (
    !Number.isFinite(speed) ||
    !Number.isFinite(targetSize) ||
    !Number.isFinite(fishCount) ||
    speed <= 0 ||
    targetSize <= 0 ||
    fishCount <= 0
  ) {
    return null;
  }

  return {
    speed,
    target_size: targetSize,
    fish_count: fishCount,
    distractor_count: Number.isFinite(distractorCount) ? distractorCount : 5,
    distractor_type: content.distractor_type || 'bubbles',
    duration_seconds: Number.isFinite(durationSeconds) ? durationSeconds : 25,
    tick_interval_ms: Number.isFinite(tickIntervalMs) ? tickIntervalMs : 1000,
  };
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

function buildInitialFish(count, spd) {
  const initial = [];
  for (let i = 0; i < count; i++) {
    initial.push({
      id: i,
      x: Math.random() * 80 + 10, // percentage
      y: Math.random() * 60 + 20,
      vx: (Math.random() > 0.5 ? 1 : -1) * (spd * 0.15),
      vy: (Math.random() > 0.5 ? 1 : -1) * (spd * 0.08),
      emoji: ['🐠', '🐟', '🐡'][i % 3],
    });
  }
  return initial;
}

function buildInitialBubbles(count) {
  const bubbleList = [];
  for (let j = 0; j < count; j++) {
    bubbleList.push({
      id: j,
      x: Math.random() * 90,
      y: Math.random() * 90,
      size: Math.random() * 20 + 10,
    });
  }
  return bubbleList;
}

function FishTappingGameplay({
  config,
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  durationSeconds: propDurationSeconds,
  tickIntervalMs: propTickIntervalMs,
}) {
  const { speakText } = useAuth();

  const speed = config.speed;
  const targetSize = config.target_size;
  const fishCount = config.fish_count;
  const distractorCount = config.distractor_count;
  const durationSeconds = propDurationSeconds || config.duration_seconds;
  const tickIntervalMs = propTickIntervalMs || config.tick_interval_ms;

  const [score, setScore] = useState(0);
  const [misses, setMisses] = useState(0);
  const [timeLeft, setTimeLeft] = useState(durationSeconds);
  const [isActive, setIsActive] = useState(true);
  const [fishList, setFishList] = useState(() => buildInitialFish(fishCount, speed));
  const [bubbles, setBubbles] = useState(() => buildInitialBubbles(distractorCount));
  const [modalOpen, setModalOpen] = useState(false);
  const [resultSummary, setResultSummary] = useState(null);
  const [isExiting, setIsExiting] = useState(false);

  const containerRef = useRef(null);
  const scoreRef = useRef(0);
  const missesRef = useRef(0);
  const finishedRef = useRef(false);
  const timeLeftRef = useRef(durationSeconds);
  const sessionStartMsRef = useRef(Date.now());
  const progressSeqRef = useRef(0);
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
    activityId: 'vm_fish_tap',
    assignmentId,
    level,
    subLevel,
    stepsTotal: durationSeconds,
    maxScore: null,
    autoStart: true,
    api: sessionApi,
  });

  const sessionReady =
    Boolean(sessionId) &&
    !isStarting &&
    !isExiting &&
    isActive &&
    !finishedRef.current &&
    sessionStatus !== SESSION_CLIENT_STATES.ABANDONED;

  useEffect(() => {
    speakText('Tap the swimming fish with your finger as they move!');
    initFish();
  }, []);

  // Mark true gameplay clock start once persisted session is active
  useEffect(() => {
    if (sessionId && isActive && !finishedRef.current) {
      sessionStartMsRef.current = Date.now();
    }
  }, [sessionId]);

  // Countdown interval managed cleanly by active + persisted session state (restarts on Retry)
  useEffect(() => {
    if (!isActive || !sessionId || finishedRef.current || isExiting) {
      return undefined;
    }

    const timer = setInterval(() => {
      const prev = timeLeftRef.current;
      if (prev <= 1) {
        clearInterval(timer);
        timeLeftRef.current = 0;
        setTimeLeft(0);
        if (!finishedRef.current) {
          finishedRef.current = true;
          finishSession();
        }
        return;
      }

      const nextRemaining = prev - 1;
      timeLeftRef.current = nextRemaining;
      setTimeLeft(nextRemaining);
      const elapsedTicks = durationSeconds - nextRemaining;
      if (elapsedTicks > 0 && elapsedTicks % 5 === 0) {
        emitBoundedProgress(elapsedTicks);
      }
    }, tickIntervalMs);

    return () => clearInterval(timer);
  }, [isActive, sessionId, isExiting, tickIntervalMs, durationSeconds]);

  const emitBoundedProgress = (elapsedTicks = null) => {
    if (!sessionId || finishedRef.current || isExiting) return;
    const hits = scoreRef.current;
    const missCount = missesRef.current;
    const totalTaps = hits + missCount;
    const currentAccuracy = totalTaps > 0 ? Math.round((hits / totalTaps) * 100) / 100 : 0;
    progressSeqRef.current += 1;
    const seq = progressSeqRef.current;
    const measuredElapsed = Math.max(
      0,
      Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
    );

    reportProgress({
      event_id: `fish_cp_${seq}`,
      steps_completed: elapsedTicks ?? Math.min(durationSeconds, Math.round(measuredElapsed)),
      steps_total: durationSeconds,
      items_attempted: totalTaps,
      items_correct: hits,
      items_incorrect: missCount,
      score: hits,
      accuracy: currentAccuracy,
      error_patterns: missCount > hits ? ['MISSED_TARGET_ACCURACY'] : [],
      activity_metrics: {
        hits,
        misses: missCount,
        total_taps: totalTaps,
        elapsed_client_seconds: measuredElapsed,
        speed,
        target_size_px: targetSize,
        fish_count: fishCount,
      },
    }).catch(() => {});
  };

  const initFish = () => {
    setFishList(buildInitialFish(fishCount, speed));
    setBubbles(buildInitialBubbles(distractorCount));
  };

  // Animation frame loop for fish movement
  useEffect(() => {
    if (!isActive || typeof requestAnimationFrame !== 'function') return undefined;
    let animationFrame;

    const update = () => {
      setFishList((prevFish) =>
        prevFish.map((f) => {
          let nx = f.x + f.vx;
          let ny = f.y + f.vy;
          let nvx = f.vx;
          let nvy = f.vy;

          if (nx < 5 || nx > 85) nvx = -nvx;
          if (ny < 15 || ny > 75) nvy = -nvy;

          return { ...f, x: nx, y: ny, vx: nvx, vy: nvy };
        })
      );
      animationFrame = requestAnimationFrame(update);
    };

    animationFrame = requestAnimationFrame(update);
    return () => cancelAnimationFrame(animationFrame);
  }, [isActive]);

  const handleFishTap = (id) => {
    if (!sessionReady) return;
    const nextScore = scoreRef.current + 1;
    scoreRef.current = nextScore;
    setScore(nextScore);
    speakText('Got one!');
    // Respawn fish on opposite side
    setFishList((prev) =>
      prev.map((f) => (f.id === id ? { ...f, x: Math.random() * 80 + 5, y: Math.random() * 60 + 15 } : f))
    );

    const totalTaps = nextScore + missesRef.current;
    if (totalTaps === 1 || totalTaps % 5 === 0) {
      emitBoundedProgress();
    }
  };

  const handleMiss = (e) => {
    if (!sessionReady) return;
    if (e.target === containerRef.current) {
      const nextMisses = missesRef.current + 1;
      missesRef.current = nextMisses;
      setMisses(nextMisses);
      const totalTaps = scoreRef.current + nextMisses;
      if (totalTaps === 1 || totalTaps % 5 === 0) {
        emitBoundedProgress();
      }
    }
  };

  const finishSession = async () => {
    setIsActive(false);
    const hits = scoreRef.current;
    const missCount = missesRef.current;
    const totalTaps = hits + missCount;
    const accuracy = totalTaps > 0 ? Math.round((hits / totalTaps) * 100) / 100 : 0;
    const totalTime = Math.max(
      1,
      Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
    );
    const errorPatterns = missCount > hits ? ['MISSED_TARGET_ACCURACY'] : [];

    const completionPayload = {
      score: hits,
      max_score: totalTaps > 0 ? totalTaps : 1,
      attempts_count: 1,
      items_attempted: totalTaps,
      items_correct: hits,
      items_incorrect: missCount,
      accuracy,
      steps_completed: durationSeconds,
      steps_total: durationSeconds,
      error_patterns: errorPatterns,
      activity_metrics: {
        client_duration_seconds: totalTime,
        configured_duration_seconds: durationSeconds,
        hits,
        misses: missCount,
        total_taps: totalTaps,
        speed,
        target_size_px: targetSize,
        fish_count: fishCount,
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
    pendingCompletionRef.current = null;
    scoreRef.current = 0;
    missesRef.current = 0;
    finishedRef.current = false;
    timeLeftRef.current = durationSeconds;
    progressSeqRef.current = 0;
    sessionStartMsRef.current = Date.now();
    setModalOpen(false);
    setResultSummary(null);
    setScore(0);
    setMisses(0);
    setTimeLeft(durationSeconds);
    setIsActive(true);
    initFish();
    resetSession();
  };

  const handleExit = async () => {
    if (isExiting) return;
    setIsActive(false);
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
      <div className="flex items-center justify-between mb-4">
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
          <span className="text-xs font-black uppercase tracking-wider text-cyan-800 bg-cyan-50 px-3 py-1 rounded-full">
            Supportive Visual-Motor • Target Tracking
          </span>
          <h1 className="text-xl sm:text-2xl font-black text-slate-900 mt-1">
            Fish Tapping
          </h1>
        </div>

        <div className="bg-blue-600 text-white font-black px-4 py-2 rounded-2xl text-lg">
          {timeLeft}s
        </div>
      </div>

      {/* Session Initialization Gate */}
      {!sessionId && (
        <div
          role="status"
          className={`mb-4 rounded-2xl p-4 border flex flex-col sm:flex-row items-center justify-between gap-3 ${
            sessionError
              ? 'bg-rose-50 border-rose-200 text-rose-900'
              : 'bg-cyan-50 border-cyan-200 text-cyan-900'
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

      {/* Safety Notice per Brand Guidelines */}
      <div className="bg-cyan-50 border border-cyan-200 rounded-2xl p-3 mb-4 flex items-center space-x-2 text-xs text-cyan-900 font-medium">
        <ShieldAlert className="w-4 h-4 text-cyan-700 shrink-0" />
        <span>
          Supportive visual-motor practice for visual tracking. Used under professional supervision; not a medical cure.
        </span>
      </div>

      {/* Underwater Interactive Aquarium */}
      <div
        ref={containerRef}
        onClick={handleMiss}
        data-testid="aquarium-container"
        className="relative bg-gradient-to-b from-sky-200 via-blue-300 to-indigo-500 rounded-3xl h-[420px] sm:h-[480px] overflow-hidden border-4 border-cyan-400 shadow-lg cursor-pointer select-none"
      >
        {/* Bubbles */}
        {bubbles.map((b) => (
          <div
            key={b.id}
            data-testid="bubble-distractor"
            className="absolute rounded-full bg-white/30 border border-white/40 pointer-events-none animate-pulse"
            style={{
              left: `${b.x}%`,
              top: `${b.y}%`,
              width: `${b.size}px`,
              height: `${b.size}px`,
            }}
          />
        ))}

        {/* Swimming Fish Targets */}
        {fishList.map((fish) => (
          <button
            key={fish.id}
            type="button"
            data-testid="fish-target"
            disabled={!sessionReady}
            onClick={(e) => {
              e.stopPropagation();
              handleFishTap(fish.id);
            }}
            className="absolute transform -translate-x-1/2 -translate-y-1/2 transition-transform active:scale-125 focus:outline-none touch-target-child disabled:opacity-60"
            style={{
              left: `${fish.x}%`,
              top: `${fish.y}%`,
              fontSize: `${targetSize}px`,
              transform: fish.vx < 0 ? 'scaleX(-1)' : 'scaleX(1)',
            }}
          >
            {fish.emoji}
          </button>
        ))}

        {/* Score indicator */}
        <div className="absolute top-4 left-4 bg-white/90 backdrop-blur-xs px-4 py-2 rounded-2xl font-black text-slate-800 text-sm shadow-sm">
          Tapped Fish: <span className="text-blue-600 text-lg">{score}</span>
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

export default function FishTappingActivity({
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  contentApi,
  initialContent,
  durationSeconds = 25,
  tickIntervalMs = 1000,
}) {
  const [contentStatus, setContentStatus] = useState({
    loading: true,
    error: null,
    config: null,
  });

  useEffect(() => {
    let isCancelled = false;
    const cacheKey = `nirmaan_content_vm_fish_tap_${level}_${subLevel || 'default'}`;

    async function loadContent() {
      if (initialContent) {
        const validInitial = normalizeFishConfig(initialContent);
        if (validInitial) {
          setContentStatus({ loading: false, error: null, config: validInitial });
          return;
        }
      }

      const cached = getCachedContent(cacheKey);

      try {
        const fetchFn = contentApi || fetchActivityContent;
        const res = await fetchFn('vm_fish_tap', level, subLevel);
        if (isCancelled) return;

        const rawConfig = res?.content || res;
        const validConfig = normalizeFishConfig(rawConfig);

        if (!validConfig) {
          throw new Error('Invalid content structure received from server');
        }

        setCachedContent(cacheKey, validConfig);
        setContentStatus({ loading: false, error: null, config: validConfig });
      } catch (err) {
        if (isCancelled) return;

        // Check cache for matching difficulty first
        if (cached) {
          const validCached = normalizeFishConfig(cached);
          if (validCached) {
            setContentStatus({ loading: false, error: null, config: validCached });
            return;
          }
        }

        // Strict Level 1 / null offline fallback
        if (level === 'Level 1' && !subLevel) {
          setContentStatus({
            loading: false,
            error: null,
            config: CANONICAL_LEVEL_1_FISH_CONFIG,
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
          config: null,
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
  if (contentStatus.error || !contentStatus.config) {
    return (
      <div className="max-w-4xl mx-auto p-4 sm:p-6 text-center">
        <div role="alert" className="bg-white rounded-3xl p-10 border-2 border-rose-200 bg-rose-50/50 shadow-sm">
          <h2 className="text-xl font-black text-rose-900 mb-2">Content Unavailable</h2>
          <p className="text-slate-700 mb-6 font-medium">
            {contentStatus.error?.message || 'This difficulty level is not currently available.'}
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
    <FishTappingGameplay
      config={contentStatus.config}
      onBack={onBack}
      level={level}
      subLevel={subLevel}
      assignmentId={assignmentId}
      sessionApi={sessionApi}
      durationSeconds={durationSeconds}
      tickIntervalMs={tickIntervalMs}
    />
  );
}
