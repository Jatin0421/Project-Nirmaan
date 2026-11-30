/**
 * Central Frontend Activity Session Tracking Service & React Hook — Project Nirmaan (Phase 4 Step 3).
 *
 * Orchestrates the child activity-session lifecycle against the FastAPI Step 2 backend APIs:
 *   - POST   /api/activity-sessions/start
 *   - PATCH  /api/activity-sessions/{session_id}/progress
 *   - POST   /api/activity-sessions/{session_id}/heartbeat
 *   - POST   /api/activity-sessions/{session_id}/complete
 *   - POST   /api/activity-sessions/{session_id}/end
 *
 * Security & Integrity Guarantees:
 *   - Learner identity comes strictly from backend Firebase token verification (never client child_id).
 *   - Preserves persisted assignment_id, activity_id, level, and sub_level context.
 *   - Never invents persisted session IDs; backend remains the single source of truth.
 *   - Never marks completion successful when the backend rejects or fails.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  startActivitySession as defaultStartApi,
  updateActivitySessionProgress as defaultProgressApi,
  recordActivitySessionHeartbeat as defaultHeartbeatApi,
  completeActivitySession as defaultCompleteApi,
  endActivitySession as defaultEndApi,
} from './api';

export const SESSION_CLIENT_STATES = Object.freeze({
  IDLE: 'IDLE',
  STARTING: 'STARTING',
  STARTED: 'STARTED',
  IN_PROGRESS: 'IN_PROGRESS',
  COMPLETING: 'COMPLETING',
  COMPLETED: 'COMPLETED',
  ABANDONING: 'ABANDONING',
  ABANDONED: 'ABANDONED',
  INTERRUPTED: 'INTERRUPTED',
  ERROR: 'ERROR',
});

const TERMINAL_STATES = new Set([
  SESSION_CLIENT_STATES.COMPLETED,
  SESSION_CLIENT_STATES.ABANDONED,
]);

function generateClientId(prefix = 'id') {
  if (typeof globalThis.crypto !== 'undefined' && typeof globalThis.crypto.randomUUID === 'function') {
    return `${prefix}_${globalThis.crypto.randomUUID()}`;
  }
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

function normalizeError(err) {
  if (!err) return { message: 'Unknown session error', status: null, retryable: false };
  return {
    message: err.message || 'Activity session request failed',
    status: err.status ?? null,
    detail: err.detail || err.message || null,
    isNetworkError: Boolean(err.isNetworkError || err.status === 0),
    retryable: Boolean(err.retryable || err.status === 0 || (err.status && err.status >= 500)),
  };
}

/**
 * Create a framework-agnostic activity session tracker for one activity run.
 */
export function createActivitySessionTracker(config = {}) {
  const {
    activity_id,
    assignment_id = null,
    level = 'Level 1',
    sub_level = null,
    steps_total = 0,
    max_score = null,
    idempotency_key = generateClientId('run'),
    heartbeatIntervalMs = 15000,
    autoAttachLifecycle = true,
    onStateChange = null,
    api = {},
  } = config || {};

  const apiClient = {
    startActivitySession: api.startActivitySession || defaultStartApi,
    updateActivitySessionProgress: api.updateActivitySessionProgress || defaultProgressApi,
    recordActivitySessionHeartbeat: api.recordActivitySessionHeartbeat || defaultHeartbeatApi,
    completeActivitySession: api.completeActivitySession || defaultCompleteApi,
    endActivitySession: api.endActivitySession || defaultEndApi,
  };

  let status = SESSION_CLIENT_STATES.IDLE;
  let sessionId = null;
  let session = null;
  let completionResult = null;
  let lastError = null;
  let isStarting = false;
  let isSubmitting = false;
  let disposed = false;

  let pendingStartPromise = null;
  let pendingHeartbeatPromise = null;
  let pendingCompletionPromise = null;
  let pendingEndPromise = null;
  const sentEventIds = new Set();
  const inFlightEventPromises = new Map();
  let mutationChain = Promise.resolve();

  let heartbeatTimerId = null;
  let lifecycleAttached = false;

  function enqueueMutation(fn) {
    const run = mutationChain.then(fn, fn);
    mutationChain = run.catch(() => {});
    return run;
  }

  function emitState() {
    if (typeof onStateChange === 'function') {
      onStateChange(getState());
    }
  }

  function getState() {
    return {
      status,
      sessionId,
      session,
      completionResult,
      lastError,
      isStarting,
      isSubmitting,
      disposed,
      idempotencyKey: idempotency_key,
      context: {
        activity_id: activity_id || null,
        assignment_id: assignment_id || null,
        level: level || 'Level 1',
        sub_level: sub_level ?? null,
      },
    };
  }

  function stopHeartbeatTimer() {
    if (heartbeatTimerId !== null) {
      clearInterval(heartbeatTimerId);
      heartbeatTimerId = null;
    }
  }

  function startHeartbeatTimer() {
    stopHeartbeatTimer();
    if (disposed || TERMINAL_STATES.has(status) || !sessionId) return;
    if (!heartbeatIntervalMs || heartbeatIntervalMs <= 0) return;

    heartbeatTimerId = setInterval(() => {
      if (disposed || TERMINAL_STATES.has(status) || !sessionId) {
        stopHeartbeatTimer();
        return;
      }
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return;
      }
      heartbeat().catch(() => {
        // Periodic heartbeat failure is surfaced via lastError without crashing the activity UI
      });
    }, heartbeatIntervalMs);
  }

  function handleVisibilityChange() {
    if (disposed || !sessionId) return;
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
      // Do NOT mark ABANDONED merely because tab was hidden; pause heartbeat timer only.
      stopHeartbeatTimer();
      return;
    }
    if (!TERMINAL_STATES.has(status)) {
      startHeartbeatTimer();
    }
  }

  function handlePageExit() {
    if (disposed || !sessionId) return;
    if (
      TERMINAL_STATES.has(status) ||
      status === SESSION_CLIENT_STATES.COMPLETING ||
      status === SESSION_CLIENT_STATES.ABANDONING
    ) {
      return;
    }
    // Best-effort authenticated keepalive fetch (never sendBeacon, which drops Bearer headers)
    interrupt('BROWSER_PAGE_EXIT', { keepalive: true }).catch(() => {});
  }

  function attachLifecycleListeners() {
    if (!autoAttachLifecycle || lifecycleAttached || disposed) return;
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
      document.addEventListener('visibilitychange', handleVisibilityChange);
    }
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('pagehide', handlePageExit);
      window.addEventListener('beforeunload', handlePageExit);
    }
    lifecycleAttached = true;
  }

  function detachLifecycleListeners() {
    if (!lifecycleAttached) return;
    if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    }
    if (typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('pagehide', handlePageExit);
      window.removeEventListener('beforeunload', handlePageExit);
    }
    lifecycleAttached = false;
  }

  async function start(overrides = {}) {
    if (disposed) {
      throw new Error('Cannot start a disposed activity session tracker.');
    }
    if (!activity_id) {
      throw new Error('activity_id is required to start an activity session.');
    }
    if (TERMINAL_STATES.has(status)) {
      throw new Error(`Cannot start a session that is already ${status}.`);
    }
    if (sessionId && (status === SESSION_CLIENT_STATES.STARTED || status === SESSION_CLIENT_STATES.IN_PROGRESS)) {
      return session;
    }
    if (pendingStartPromise) {
      return pendingStartPromise;
    }

    isStarting = true;
    status = SESSION_CLIENT_STATES.STARTING;
    lastError = null;
    emitState();

    const startPayload = {
      activity_id,
      assignment_id: overrides.assignment_id !== undefined ? overrides.assignment_id : assignment_id,
      level: overrides.level !== undefined ? overrides.level : level,
      sub_level: overrides.sub_level !== undefined ? overrides.sub_level : sub_level,
      steps_total: overrides.steps_total !== undefined ? overrides.steps_total : steps_total,
      max_score: overrides.max_score !== undefined ? overrides.max_score : max_score,
      idempotency_key,
    };

    pendingStartPromise = (async () => {
      try {
        const res = await apiClient.startActivitySession(startPayload);
        const startedSession = res?.session || null;
        const resolvedId = res?.session_id || startedSession?.session_id || null;
        if (!resolvedId) {
          throw new Error('Backend did not return a valid session_id.');
        }

        sessionId = resolvedId;
        session = startedSession;
        status = startedSession?.status === 'IN_PROGRESS'
          ? SESSION_CLIENT_STATES.IN_PROGRESS
          : SESSION_CLIENT_STATES.STARTED;
        isStarting = false;
        lastError = null;

        attachLifecycleListeners();
        startHeartbeatTimer();
        emitState();
        return startedSession || { session_id: resolvedId, status };
      } catch (err) {
        isStarting = false;
        lastError = normalizeError(err);
        status = SESSION_CLIENT_STATES.ERROR;
        emitState();
        throw err;
      } finally {
        pendingStartPromise = null;
      }
    })();

    return pendingStartPromise;
  }

  async function reportProgress(progressPayload = {}) {
    if (disposed) {
      throw new Error('Cannot report progress on a disposed session tracker.');
    }
    if (
      TERMINAL_STATES.has(status) ||
      status === SESSION_CLIENT_STATES.COMPLETING ||
      status === SESSION_CLIENT_STATES.ABANDONING
    ) {
      throw new Error(`Cannot report progress when session is ${status}.`);
    }
    if (!sessionId) {
      throw new Error('Activity session has not started yet.');
    }

    const eventId = progressPayload?.event_id ? String(progressPayload.event_id).trim() : null;
    if (eventId) {
      if (sentEventIds.has(eventId)) {
        return session;
      }
      if (inFlightEventPromises.has(eventId)) {
        return inFlightEventPromises.get(eventId);
      }
    }

    const promise = enqueueMutation(async () => {
      if (
        disposed ||
        TERMINAL_STATES.has(status) ||
        status === SESSION_CLIENT_STATES.ABANDONING
      ) {
        return session;
      }
      try {
        const payload = eventId ? { ...progressPayload, event_id: eventId } : { ...progressPayload };
        const res = await apiClient.updateActivitySessionProgress(sessionId, payload);
        if (eventId) {
          sentEventIds.add(eventId);
        }
        if (res?.session) {
          session = res.session;
        }
        if (!TERMINAL_STATES.has(status) && status !== SESSION_CLIENT_STATES.COMPLETING) {
          status = SESSION_CLIENT_STATES.IN_PROGRESS;
        }
        lastError = null;
        emitState();
        return res?.session || session;
      } catch (err) {
        lastError = normalizeError(err);
        emitState();
        throw err;
      } finally {
        if (eventId) {
          inFlightEventPromises.delete(eventId);
        }
      }
    });

    if (eventId) {
      inFlightEventPromises.set(eventId, promise);
    }
    return promise;
  }

  async function heartbeat(payload = {}, options = {}) {
    if (
      disposed ||
      !sessionId ||
      TERMINAL_STATES.has(status) ||
      status === SESSION_CLIENT_STATES.COMPLETING ||
      status === SESSION_CLIENT_STATES.ABANDONING
    ) {
      return null;
    }
    if (pendingHeartbeatPromise) {
      return pendingHeartbeatPromise;
    }

    pendingHeartbeatPromise = enqueueMutation(async () => {
      if (
        disposed ||
        !sessionId ||
        TERMINAL_STATES.has(status) ||
        status === SESSION_CLIENT_STATES.COMPLETING ||
        status === SESSION_CLIENT_STATES.ABANDONING
      ) {
        return null;
      }
      try {
        const res = await apiClient.recordActivitySessionHeartbeat(sessionId, payload, options);
        if (res?.session) {
          session = res.session;
        }
        if (status === SESSION_CLIENT_STATES.STARTED || status === SESSION_CLIENT_STATES.INTERRUPTED) {
          status = SESSION_CLIENT_STATES.IN_PROGRESS;
        }
        lastError = null;
        emitState();
        return res;
      } catch (err) {
        lastError = normalizeError(err);
        if (err?.status === 409) {
          stopHeartbeatTimer();
        }
        emitState();
        throw err;
      } finally {
        pendingHeartbeatPromise = null;
      }
    });

    return pendingHeartbeatPromise;
  }

  async function complete(finalPayload = {}) {
    if (disposed) {
      throw new Error('Cannot complete a disposed session tracker.');
    }
    if (status === SESSION_CLIENT_STATES.ABANDONED || status === SESSION_CLIENT_STATES.ABANDONING) {
      throw new Error('Cannot complete a session after it has been abandoned.');
    }
    if (status === SESSION_CLIENT_STATES.COMPLETED && completionResult) {
      return completionResult;
    }
    if (pendingCompletionPromise) {
      return pendingCompletionPromise;
    }
    if (!sessionId) {
      throw new Error('Activity session has not started yet.');
    }

    stopHeartbeatTimer();
    const previousStatus = status;
    isSubmitting = true;
    status = SESSION_CLIENT_STATES.COMPLETING;
    lastError = null;
    emitState();

    pendingCompletionPromise = enqueueMutation(async () => {
      try {
        const res = await apiClient.completeActivitySession(sessionId, finalPayload);
        if (!res || res.status === 'error' || res.session?.status !== 'COMPLETED') {
          throw new Error(res?.message || 'Backend did not confirm session completion.');
        }

        session = res.session;
        completionResult = res;
        status = SESSION_CLIENT_STATES.COMPLETED;
        isSubmitting = false;
        lastError = null;
        detachLifecycleListeners();
        emitState();
        return res;
      } catch (err) {
        isSubmitting = false;
        lastError = normalizeError(err);
        status = SESSION_CLIENT_STATES.ERROR;
        // Preserve ability to retry completion cleanly unless rejected as terminal 409/403
        if (err?.status === 409 && previousStatus === SESSION_CLIENT_STATES.ABANDONED) {
          status = SESSION_CLIENT_STATES.ABANDONED;
        }
        emitState();
        throw err;
      } finally {
        pendingCompletionPromise = null;
      }
    });

    return pendingCompletionPromise;
  }

  async function abandon(reason = 'USER_EXITED', options = {}) {
    if (status === SESSION_CLIENT_STATES.COMPLETED || status === SESSION_CLIENT_STATES.COMPLETING) {
      throw new Error('Cannot abandon a session that is completed or completing.');
    }
    if (status === SESSION_CLIENT_STATES.ABANDONED) {
      return session;
    }
    if (pendingEndPromise) {
      return pendingEndPromise;
    }
    stopHeartbeatTimer();
    if (!sessionId) {
      status = SESSION_CLIENT_STATES.ABANDONED;
      detachLifecycleListeners();
      emitState();
      return null;
    }

    status = SESSION_CLIENT_STATES.ABANDONING;
    isSubmitting = true;
    lastError = null;
    emitState();

    const runAbandon = async () => {
      try {
        const res = await apiClient.endActivitySession(
          sessionId,
          { outcome: 'ABANDONED', reason },
          options
        );
        session = res?.session || session;
        status = SESSION_CLIENT_STATES.ABANDONED;
        isSubmitting = false;
        detachLifecycleListeners();
        emitState();
        return session;
      } catch (err) {
        isSubmitting = false;
        lastError = normalizeError(err);
        status = SESSION_CLIENT_STATES.ERROR;
        emitState();
        throw err;
      } finally {
        pendingEndPromise = null;
      }
    };
    pendingEndPromise = options?.keepalive ? runAbandon() : enqueueMutation(runAbandon);

    return pendingEndPromise;
  }

  async function interrupt(reason = 'SESSION_INTERRUPTED', options = { keepalive: true }) {
    if (
      TERMINAL_STATES.has(status) ||
      status === SESSION_CLIENT_STATES.COMPLETING ||
      status === SESSION_CLIENT_STATES.ABANDONING
    ) {
      return session;
    }
    stopHeartbeatTimer();
    if (!sessionId) {
      return null;
    }

    try {
      const res = await apiClient.endActivitySession(
        sessionId,
        { outcome: 'INTERRUPTED', reason },
        options
      );
      if (!TERMINAL_STATES.has(status)) {
        session = res?.session || session;
        status = SESSION_CLIENT_STATES.INTERRUPTED;
        lastError = null;
        emitState();
      }
      return session;
    } catch (err) {
      lastError = normalizeError(err);
      emitState();
      throw err;
    }
  }

  function reactivate() {
    disposed = false;
    if (sessionId && !TERMINAL_STATES.has(status)) {
      attachLifecycleListeners();
      startHeartbeatTimer();
    }
  }

  function dispose() {
    disposed = true;
    stopHeartbeatTimer();
    detachLifecycleListeners();
  }

  return {
    start,
    reportProgress,
    heartbeat,
    complete,
    abandon,
    interrupt,
    getState,
    reactivate,
    dispose,
  };
}

/**
 * Build confirmed FeedbackModal payload strictly from backend-confirmed completion data.
 */
export function buildConfirmedFeedbackResult(completionRes, fallback = {}) {
  const attempt = completionRes?.attempt || null;
  const sessionRecord = completionRes?.session || null;
  return {
    status: 'success',
    submissionFailed: false,
    accuracy: attempt?.accuracy ?? sessionRecord?.accuracy ?? fallback.accuracy ?? 0,
    time_spent_seconds:
      attempt?.time_spent_seconds ??
      sessionRecord?.duration_seconds ??
      fallback.time_spent_seconds ??
      1,
    path_accuracy: attempt?.path_accuracy ?? completionRes?.path_accuracy,
    deviation_score: attempt?.deviation_score ?? completionRes?.deviation_score,
    recommendation: completionRes?.recommendation || null,
    attempt,
    session: sessionRecord,
  };
}

/**
 * Build failed FeedbackModal payload so failed submissions never celebrate as complete.
 */
export function buildFailedFeedbackResult(err, fallback = {}) {
  return {
    status: 'error',
    submissionFailed: true,
    message:
      err?.detail ||
      err?.message ||
      'We could not save this session right now. Please try saving again.',
    accuracy: fallback.accuracy ?? null,
    time_spent_seconds: fallback.time_spent_seconds ?? 0,
  };
}

/**
 * Reusable React hook wrapping createActivitySessionTracker for Step 4 game integration.
 * Survives React StrictMode development mount/unmount cycles without creating duplicate persisted sessions.
 */
export function useActivitySession(options = {}) {
  const {
    activityId,
    assignmentId = null,
    level = 'Level 1',
    subLevel = null,
    stepsTotal = 0,
    maxScore = null,
    heartbeatIntervalMs = 15000,
    autoStart = false,
    api = {},
  } = options || {};

  const trackerRef = useRef(null);
  const [runSequence, setRunSequence] = useState(0);
  const contextKey = `${activityId || ''}|${assignmentId || ''}|${level || ''}|${subLevel || ''}|${runSequence}`;
  const lastContextKeyRef = useRef(contextKey);

  const [trackerState, setTrackerState] = useState({
    status: SESSION_CLIENT_STATES.IDLE,
    sessionId: null,
    session: null,
    completionResult: null,
    lastError: null,
    isStarting: false,
    isSubmitting: false,
  });

  if (!trackerRef.current || lastContextKeyRef.current !== contextKey) {
    if (trackerRef.current) {
      trackerRef.current.dispose();
    }
    lastContextKeyRef.current = contextKey;
    trackerRef.current = createActivitySessionTracker({
      activity_id: activityId,
      assignment_id: assignmentId,
      level,
      sub_level: subLevel,
      steps_total: stepsTotal,
      max_score: maxScore,
      heartbeatIntervalMs,
      api,
      onStateChange: (nextState) => {
        setTrackerState({
          status: nextState.status,
          sessionId: nextState.sessionId,
          session: nextState.session,
          completionResult: nextState.completionResult,
          lastError: nextState.lastError,
          isStarting: nextState.isStarting,
          isSubmitting: nextState.isSubmitting,
        });
      },
    });
  }

  useEffect(() => {
    const tracker = trackerRef.current;
    if (!tracker) return undefined;

    tracker.reactivate();

    if (autoStart && activityId && tracker.getState().status === SESSION_CLIENT_STATES.IDLE) {
      tracker.start().catch(() => {
        // Error surfaced cleanly via trackerState.lastError
      });
    }

    return () => {
      tracker.dispose();
    };
  }, [contextKey, autoStart, activityId]);

  const startSession = useCallback(
    (overrides) => trackerRef.current?.start(overrides),
    []
  );
  const reportProgress = useCallback(
    (payload) => trackerRef.current?.reportProgress(payload),
    []
  );
  const sendHeartbeat = useCallback(
    (payload, reqOptions) => trackerRef.current?.heartbeat(payload, reqOptions),
    []
  );
  const completeSession = useCallback(
    (payload) => trackerRef.current?.complete(payload),
    []
  );
  const abandonSession = useCallback(
    (reason, reqOptions) => trackerRef.current?.abandon(reason, reqOptions),
    []
  );
  const interruptSession = useCallback(
    (reason, reqOptions) => trackerRef.current?.interrupt(reason, reqOptions),
    []
  );
  const resetSession = useCallback(() => {
    setTrackerState({
      status: SESSION_CLIENT_STATES.IDLE,
      sessionId: null,
      session: null,
      completionResult: null,
      lastError: null,
      isStarting: false,
      isSubmitting: false,
    });
    setRunSequence((prev) => prev + 1);
  }, []);

  return {
    sessionId: trackerState.sessionId,
    sessionStatus: trackerState.status,
    session: trackerState.session,
    completionResult: trackerState.completionResult,
    error: trackerState.lastError,
    isStarting: trackerState.isStarting,
    isSubmitting: trackerState.isSubmitting,
    startSession,
    reportProgress,
    sendHeartbeat,
    completeSession,
    abandonSession,
    interruptSession,
    resetSession,
  };
}

