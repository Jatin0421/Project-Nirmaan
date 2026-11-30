import React, { useState, useRef, useEffect } from 'react';
import { useAuth } from '../context/AuthContext';
import { analyzeTraceWithVision, fetchActivityContent } from '../services/api';
import {
  SESSION_CLIENT_STATES,
  buildConfirmedFeedbackResult,
  buildFailedFeedbackResult,
  useActivitySession,
} from '../services/activitySessionTracker';
import FeedbackModal from '../components/common/FeedbackModal';
import { ArrowLeft, RotateCcw, Check, Sparkles, Volume2 } from 'lucide-react';

const CANONICAL_LEVEL_1_TRACING_CONFIG = {
  templates: [
    { id: 'circle', name: 'Circle', prompt: 'Trace smoothly along the circle with your finger.' },
    { id: 'square', name: 'Square', prompt: 'Trace the four sides of the square.' },
    { id: 'letter_A', name: 'Letter A', prompt: 'Trace letter A from top to bottom.' },
  ],
  guide_width: 14,
  stroke_width: 10,
  min_accuracy_threshold: 0.60,
  line_dash: [12, 12],
};

function normalizeTracingConfig(rawConfig) {
  if (!rawConfig || typeof rawConfig !== 'object') return null;

  const content = rawConfig.content || rawConfig;
  const rawTemplates = Array.isArray(content.templates) ? content.templates : null;

  if (!rawTemplates || rawTemplates.length === 0) return null;

  const templates = [];
  for (const t of rawTemplates) {
    if (typeof t !== 'object' || t === null) return null;
    const id = String(t.id || '').trim();
    const name = String(t.name || id).trim();
    const prompt = String(t.prompt || `Trace ${name} with your finger.`).trim();
    if (!id) return null;
    templates.push({ id, name, prompt });
  }

  const guideWidth = Number(content.guide_width ?? content.guideWidth ?? 14);
  const strokeWidth = Number(content.stroke_width ?? content.strokeWidth ?? 10);
  const minAccuracyThreshold = Number(
    content.min_accuracy_threshold ?? content.minAccuracyThreshold ?? 0.60
  );
  const lineDash = Array.isArray(content.line_dash) ? content.line_dash : [12, 12];

  return {
    templates,
    guide_width: Number.isFinite(guideWidth) ? guideWidth : 14,
    stroke_width: Number.isFinite(strokeWidth) ? strokeWidth : 10,
    min_accuracy_threshold: Number.isFinite(minAccuracyThreshold) ? minAccuracyThreshold : 0.60,
    line_dash: lineDash,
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

function TracingGameplay({
  config,
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  visionAnalyzer = analyzeTraceWithVision,
}) {
  const { speakText } = useAuth();
  const templates = config.templates;
  const guideWidth = config.guide_width;
  const strokeWidth = config.stroke_width;
  const minAccuracyThreshold = config.min_accuracy_threshold;
  const lineDash = config.line_dash;

  const [currentTemplateIndex, setCurrentTemplateIndex] = useState(0);
  const [isDrawing, setIsDrawing] = useState(false);
  const [strokePoints, setStrokePoints] = useState([]);
  const [liveVisionResult, setLiveVisionResult] = useState(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [resultSummary, setResultSummary] = useState(null);
  const [isExiting, setIsExiting] = useState(false);

  const canvasRef = useRef(null);
  const isDrawingRef = useRef(false);
  const sessionStartMsRef = useRef(Date.now());
  const strokePointsRef = useRef([]);
  const strokeAttemptCountRef = useRef(0);
  const clearCountRef = useRef(0);
  const templateSwitchCountRef = useRef(0);
  const pendingCompletionRef = useRef(null);

  const activeTemplate = templates[currentTemplateIndex] || templates[0];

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
    activityId: 'motor_trace',
    assignmentId,
    level,
    subLevel,
    stepsTotal: 1,
    maxScore: 100,
    autoStart: true,
    api: sessionApi,
  });

  const sessionReady =
    Boolean(sessionId) &&
    !isStarting &&
    !isExiting &&
    sessionStatus !== SESSION_CLIENT_STATES.ABANDONED;

  useEffect(() => {
    drawCanvas();
    if (activeTemplate) {
      speakText(activeTemplate.prompt);
    }
  }, [currentTemplateIndex]);

  // Draw canonical template on canvas
  const drawCanvas = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const w = canvas.width;
    const h = canvas.height;
    const cx = w / 2;
    const cy = h / 2;

    ctx.clearRect(0, 0, w, h);

    // Canvas background
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, w, h);

    // Template Guide styling
    ctx.strokeStyle = '#94A3B8';
    ctx.lineWidth = guideWidth;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.setLineDash(lineDash); // Dashed guide corridor

    if (activeTemplate.id === 'circle') {
      const radius = Math.min(w, h) * 0.35;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.stroke();
    } else if (activeTemplate.id === 'square') {
      const side = Math.min(w, h) * 0.6;
      ctx.strokeRect(cx - side / 2, cy - side / 2, side, side);
    } else if (activeTemplate.id === 'letter_A') {
      const top = [cx, h * 0.2];
      const bLeft = [w * 0.25, h * 0.8];
      const bRight = [w * 0.75, h * 0.8];
      const cLeft = [w * 0.38, h * 0.55];
      const cRight = [w * 0.62, h * 0.55];

      ctx.beginPath();
      ctx.moveTo(bLeft[0], bLeft[1]);
      ctx.lineTo(top[0], top[1]);
      ctx.lineTo(bRight[0], bRight[1]);
      ctx.moveTo(cLeft[0], cLeft[1]);
      ctx.lineTo(cRight[0], cRight[1]);
      ctx.stroke();
    }

    ctx.setLineDash([]); // Reset dash for user stroke
  };

  const getCanvasCoords = (e) => {
    const canvas = canvasRef.current;
    const rect = canvas.getBoundingClientRect();
    const clientX = e.touches ? e.touches[0].clientX : e.clientX;
    const clientY = e.touches ? e.touches[0].clientY : e.clientY;
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;

    return {
      x: (clientX - rect.left) * scaleX,
      y: (clientY - rect.top) * scaleY,
    };
  };

  const handleStart = (e) => {
    if (!sessionReady) return;
    if (e && typeof e.preventDefault === 'function') e.preventDefault();
    isDrawingRef.current = true;
    setIsDrawing(true);
    const pt = getCanvasCoords(e);
    strokePointsRef.current = [pt];
    setStrokePoints([pt]);

    const canvas = canvasRef.current;
    const ctx = canvas.getContext('2d');
    ctx.strokeStyle = '#2563EB'; // Brand calm blue
    ctx.lineWidth = strokeWidth;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    ctx.moveTo(pt.x, pt.y);
  };

  const handleMove = (e) => {
    if (!isDrawingRef.current || !sessionReady) return;
    if (e && typeof e.preventDefault === 'function') e.preventDefault();
    const pt = getCanvasCoords(e);
    strokePointsRef.current = [...strokePointsRef.current, pt];
    setStrokePoints(strokePointsRef.current);

    const canvas = canvasRef.current;
    const ctx = canvas.getContext('2d');
    ctx.lineTo(pt.x, pt.y);
    ctx.stroke();
  };

  const handleEnd = async () => {
    if (!isDrawingRef.current) return;
    isDrawingRef.current = false;
    setIsDrawing(false);

    const pts = strokePointsRef.current;
    // Bounded stroke-completion checkpoint (never sends raw move stream)
    if (pts.length >= 5) {
      const nextStrokeCount = strokeAttemptCountRef.current + 1;
      strokeAttemptCountRef.current = nextStrokeCount;

      let res = null;
      try {
        res = await visionAnalyzer(activeTemplate.id, pts, 500, 500);
        if (res) {
          setLiveVisionResult(res);
        }
      } catch {
        res = null;
      }

      if (sessionReady) {
        reportProgress({
          event_id: `trace_stroke_${nextStrokeCount}`,
          steps_completed: 0,
          steps_total: 1,
          items_attempted: nextStrokeCount,
          retry_count: clearCountRef.current,
          ...(typeof res?.path_accuracy === 'number'
            ? {
                accuracy: Math.max(0, Math.min(1, res.path_accuracy)),
                score: Math.round(res.path_accuracy * 100),
                max_score: 100,
              }
            : {}),
          activity_metrics: {
            template_id: activeTemplate.id,
            template_name: activeTemplate.name,
            points_count: pts.length,
            stroke_attempts: nextStrokeCount,
            clear_count: clearCountRef.current,
            template_switches: templateSwitchCountRef.current,
            live_path_accuracy: res?.path_accuracy ?? null,
            live_deviation_score: res?.mean_deviation_pixels ?? null,
          },
        }).catch(() => {});
      }
    }
  };

  const handleClear = () => {
    clearCountRef.current += 1;
    strokePointsRef.current = [];
    setStrokePoints([]);
    setLiveVisionResult(null);
    drawCanvas();

    if (sessionReady) {
      reportProgress({
        event_id: `trace_clear_${clearCountRef.current}`,
        retry_count: clearCountRef.current,
        items_attempted: strokeAttemptCountRef.current,
        activity_metrics: {
          template_id: activeTemplate.id,
          clear_count: clearCountRef.current,
          stroke_attempts: strokeAttemptCountRef.current,
        },
      }).catch(() => {});
    }
  };

  const handleFinish = async () => {
    const pts = strokePointsRef.current.length >= 5 ? strokePointsRef.current : strokePoints;
    if (!sessionReady || pts.length < 5 || isSubmitting) {
      if (pts.length < 5) {
        speakText('Please trace along the lines first!');
      }
      return;
    }

    const totalTime = Math.max(
      1,
      Math.round(((Date.now() - sessionStartMsRef.current) / 1000) * 100) / 100
    );
    const priorAccuracy = liveVisionResult ? liveVisionResult.path_accuracy : 0.7;
    const finalStrokeCount = Math.max(1, strokeAttemptCountRef.current);
    const isPassing = priorAccuracy >= minAccuracyThreshold;

    const completionPayload = {
      score: Math.round(priorAccuracy * 100),
      max_score: 100,
      attempts_count: finalStrokeCount,
      items_attempted: finalStrokeCount,
      items_correct: isPassing ? 1 : 0,
      items_incorrect: isPassing ? 0 : 1,
      accuracy: priorAccuracy,
      steps_completed: 1,
      steps_total: 1,
      path_points: pts,
      notes: activeTemplate.id,
      error_patterns: !isPassing ? ['PATH_DEVIATION_ERROR'] : [],
      activity_metrics: {
        client_duration_seconds: totalTime,
        template_id: activeTemplate.id,
        template_name: activeTemplate.name,
        stroke_attempts: finalStrokeCount,
        clear_count: clearCountRef.current,
        template_switches: templateSwitchCountRef.current,
        points_count: pts.length,
        live_path_accuracy: liveVisionResult?.path_accuracy ?? null,
        live_deviation_score: liveVisionResult?.mean_deviation_pixels ?? null,
      },
    };

    pendingCompletionRef.current = {
      payload: completionPayload,
      accuracy: priorAccuracy,
      path_accuracy: liveVisionResult?.path_accuracy,
      deviation_score: liveVisionResult?.mean_deviation_pixels,
      time_spent_seconds: totalTime,
    };

    try {
      const res = await completeSession(completionPayload);
      setResultSummary(
        buildConfirmedFeedbackResult(res, {
          accuracy: priorAccuracy,
          path_accuracy: liveVisionResult?.path_accuracy,
          deviation_score: liveVisionResult?.mean_deviation_pixels,
          time_spent_seconds: totalTime,
        })
      );
      setModalOpen(true);
    } catch (err) {
      setResultSummary(
        buildFailedFeedbackResult(err, {
          accuracy: priorAccuracy,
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
          path_accuracy: pending.path_accuracy,
          deviation_score: pending.deviation_score,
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

  const handleRetryPractice = () => {
    pendingCompletionRef.current = null;
    strokePointsRef.current = [];
    strokeAttemptCountRef.current = 0;
    clearCountRef.current = 0;
    templateSwitchCountRef.current = 0;
    sessionStartMsRef.current = Date.now();
    setModalOpen(false);
    setResultSummary(null);
    setStrokePoints([]);
    setLiveVisionResult(null);
    drawCanvas();
    resetSession();
    if (activeTemplate) {
      speakText(activeTemplate.prompt);
    }
  };

  const handleExit = async () => {
    if (isExiting) return;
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
          <span className="text-xs font-black uppercase tracking-wider text-purple-700 bg-purple-50 px-3 py-1 rounded-full">
            Fine-Motor & Tracing • OpenCV Path Analysis
          </span>
          <h1 className="text-xl sm:text-2xl font-black text-slate-900 mt-1">
            {activeTemplate.name} Tracing
          </h1>
        </div>

        <button
          type="button"
          onClick={() => speakText(activeTemplate.prompt)}
          className="p-3 rounded-2xl bg-purple-50 border border-purple-200 text-purple-700 hover:bg-purple-100 transition-all touch-target-child"
          title="Repeat Prompt"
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
              : 'bg-purple-50 border-purple-200 text-purple-900'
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

      {/* Canvas Area */}
      <div className="bg-white rounded-3xl p-4 sm:p-6 border-2 border-slate-200 shadow-sm flex flex-col items-center">
        <p className="text-base sm:text-lg font-bold text-slate-700 mb-4">
          Use your finger or pointer to trace inside the dotted guide:
        </p>

        {/* Responsive Canvas Container */}
        <div className="relative border-4 border-slate-200 rounded-3xl overflow-hidden shadow-inner touch-none bg-white">
          <canvas
            ref={canvasRef}
            width={500}
            height={500}
            className="w-[340px] h-[340px] sm:w-[480px] sm:h-[480px] cursor-crosshair"
            onMouseDown={handleStart}
            onMouseMove={handleMove}
            onMouseUp={handleEnd}
            onMouseLeave={handleEnd}
            onTouchStart={handleStart}
            onTouchMove={handleMove}
            onTouchEnd={handleEnd}
          />
        </div>

        {/* Live OpenCV metrics badge */}
        {liveVisionResult && (
          <div className="mt-4 inline-flex items-center space-x-2 bg-blue-50 text-blue-900 px-4 py-2 rounded-2xl border border-blue-200 text-sm font-semibold">
            <Sparkles className="w-4 h-4 text-blue-600" />
            <span>OpenCV Contour Accuracy: {Math.round(liveVisionResult.path_accuracy * 100)}%</span>
            <span className="text-xs text-blue-700">({liveVisionResult.feedback_message})</span>
          </div>
        )}

        {/* Canvas Controls */}
        <div className="flex items-center gap-4 mt-6 w-full max-w-md">
          <button
            type="button"
            onClick={handleClear}
            disabled={!sessionReady}
            className="flex-1 py-3.5 px-4 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-2xl transition-all flex items-center justify-center space-x-2 touch-target-child disabled:opacity-60"
          >
            <RotateCcw className="w-5 h-5" />
            <span>Clear Canvas</span>
          </button>

          <button
            type="button"
            onClick={handleFinish}
            disabled={!sessionReady || isSubmitting || strokePoints.length < 5}
            className={`flex-1 py-3.5 px-4 font-bold rounded-2xl transition-all flex items-center justify-center space-x-2 shadow-md touch-target-child ${
              sessionReady && strokePoints.length >= 5
                ? 'bg-blue-600 hover:bg-blue-700 text-white'
                : 'bg-slate-200 text-slate-400 cursor-not-allowed'
            }`}
          >
            <Check className="w-5 h-5" />
            <span>Submit Stroke</span>
          </button>
        </div>

        {/* Template Selector Bar */}
        <div className="flex items-center gap-2 mt-6">
          <span className="text-xs font-bold text-slate-400 uppercase mr-2">Templates:</span>
          {templates.map((t, idx) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                if (idx !== currentTemplateIndex) {
                  templateSwitchCountRef.current += 1;
                }
                strokePointsRef.current = [];
                setCurrentTemplateIndex(idx);
                setStrokePoints([]);
                setLiveVisionResult(null);
              }}
              className={`px-4 py-2 rounded-xl text-sm font-bold transition-all ${
                currentTemplateIndex === idx
                  ? 'bg-purple-600 text-white shadow-xs'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              {t.name}
            </button>
          ))}
        </div>
      </div>

      <FeedbackModal
        isOpen={modalOpen}
        result={resultSummary}
        onClose={handleExit}
        onRetry={handleRetryPractice}
        onRetrySubmission={handleRetrySubmission}
        isRetryingSubmission={isSubmitting}
      />
    </div>
  );
}

export default function TracingActivity({
  onBack,
  level = 'Level 1',
  subLevel = null,
  assignmentId = null,
  sessionApi,
  contentApi,
  initialContent,
  visionAnalyzer = analyzeTraceWithVision,
}) {
  const [contentStatus, setContentStatus] = useState({
    loading: true,
    error: null,
    config: null,
  });

  useEffect(() => {
    let isCancelled = false;
    const cacheKey = `nirmaan_content_motor_trace_${level}_${subLevel || 'default'}`;

    async function loadContent() {
      if (initialContent) {
        const validInitial = normalizeTracingConfig(initialContent);
        if (validInitial) {
          setContentStatus({ loading: false, error: null, config: validInitial });
          return;
        }
      }

      const cached = getCachedContent(cacheKey);

      try {
        const fetchFn = contentApi || fetchActivityContent;
        const res = await fetchFn('motor_trace', level, subLevel);
        if (isCancelled) return;

        const rawConfig = res?.content || res;
        const validConfig = normalizeTracingConfig(rawConfig);

        if (!validConfig) {
          throw new Error('Invalid content structure received from server');
        }

        setCachedContent(cacheKey, validConfig);
        setContentStatus({ loading: false, error: null, config: validConfig });
      } catch (err) {
        if (isCancelled) return;

        // Check cache for matching difficulty first
        if (cached) {
          const validCached = normalizeTracingConfig(cached);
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
            config: CANONICAL_LEVEL_1_TRACING_CONFIG,
          });
          return;
        }

        // For Level 2, Level 1-A, or unsupported combinations: block launch without fallback to Level 1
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

  // 2. Content Unavailable State (Strict blocking for Level 2 or unsupported)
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
    <TracingGameplay
      config={contentStatus.config}
      onBack={onBack}
      level={level}
      subLevel={subLevel}
      assignmentId={assignmentId}
      sessionApi={sessionApi}
      visionAnalyzer={visionAnalyzer}
    />
  );
}
