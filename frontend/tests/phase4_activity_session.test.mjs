import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./test_loader.mjs', import.meta.url);

// Lightweight browser-like globals for React 19 client rendering & lifecycle listener tests
function createEventHub() {
  const listeners = new Map();
  return {
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      const list = Array.from(listeners.get(event.type) || []);
      for (const fn of list) fn(event);
    },
    listenerCount(type) {
      return listeners.get(type)?.size || 0;
    },
  };
}

class FakeNode {
  constructor(nodeType, tagName = null) {
    this.nodeType = nodeType;
    this.tagName = tagName ? tagName.toUpperCase() : null;
    this.nodeName = this.tagName || (nodeType === 3 ? '#text' : '#document');
    this.childNodes = [];
    this.parentNode = null;
    this.style = {};
    this.attributes = new Map();
    this.listeners = new Map();
    this._textContent = '';
  }
  get firstChild() {
    return this.childNodes[0] || null;
  }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx >= 0 ? this.parentNode.childNodes[idx + 1] || null : null;
  }
  get textContent() {
    if (this.nodeType === 3) return this._textContent;
    return this.childNodes.map((c) => c.textContent).join('');
  }
  set textContent(val) {
    this._textContent = String(val ?? '');
    if (this.nodeType === 1) {
      this.childNodes = [];
      if (this._textContent) {
        this.appendChild(new FakeNode(3));
        this.childNodes[0]._textContent = this._textContent;
      }
    }
  }
  get nodeValue() {
    return this._textContent;
  }
  set nodeValue(val) {
    this._textContent = String(val ?? '');
  }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  insertBefore(child, ref) {
    if (!ref) return this.appendChild(child);
    if (child.parentNode) child.parentNode.removeChild(child);
    const idx = this.childNodes.indexOf(ref);
    child.parentNode = this;
    if (idx === -1) this.childNodes.push(child);
    else this.childNodes.splice(idx, 0, child);
    return child;
  }
  removeChild(child) {
    const idx = this.childNodes.indexOf(child);
    if (idx >= 0) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
  }
  getAttribute(k) {
    return this.attributes.has(k) ? this.attributes.get(k) : null;
  }
  removeAttribute(k) {
    this.attributes.delete(k);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(evt) {
    const event = typeof evt === 'string' ? { type: evt, target: this, currentTarget: this } : evt;
    if (!event.target) event.target = this;
    event.currentTarget = this;
    if (!event.preventDefault) event.preventDefault = () => {};
    if (!event.stopPropagation) event.stopPropagation = () => {};
    for (const fn of Array.from(this.listeners.get(event.type) || [])) {
      fn(event);
    }
    return true;
  }
}

function setupFakeDom() {
  const windowHub = createEventHub();
  const docHub = createEventHub();
  const docEl = new FakeNode(1, 'html');
  const body = new FakeNode(1, 'body');
  docEl.appendChild(body);

  const fakeDocument = {
    nodeType: 9,
    documentElement: docEl,
    body,
    activeElement: body,
    defaultView: null,
    visibilityState: 'visible',
    createElement: (tag) => {
      const el = new FakeNode(1, tag);
      el.ownerDocument = fakeDocument;
      return el;
    },
    createElementNS: (_ns, tag) => {
      const el = new FakeNode(1, tag);
      el.ownerDocument = fakeDocument;
      return el;
    },
    createTextNode: (text) => {
      const t = new FakeNode(3);
      t._textContent = String(text ?? '');
      t.ownerDocument = fakeDocument;
      return t;
    },
    createComment: (text) => {
      const c = new FakeNode(8);
      c._textContent = String(text ?? '');
      c.ownerDocument = fakeDocument;
      return c;
    },
    addEventListener: docHub.addEventListener,
    removeEventListener: docHub.removeEventListener,
    dispatchEvent: docHub.dispatchEvent,
    _hub: docHub,
  };

  class FakeHTMLIFrameElement extends FakeNode {}

  const fakeWindow = {
    document: fakeDocument,
    HTMLIFrameElement: FakeHTMLIFrameElement,
    HTMLElement: FakeNode,
    Element: FakeNode,
    SVGElement: FakeNode,
    Node: FakeNode,
    addEventListener: windowHub.addEventListener,
    removeEventListener: windowHub.removeEventListener,
    dispatchEvent: windowHub.dispatchEvent,
    _hub: windowHub,
    IS_REACT_ACT_ENVIRONMENT: true,
  };
  fakeDocument.defaultView = fakeWindow;

  globalThis.window = fakeWindow;
  globalThis.document = fakeDocument;
  globalThis.HTMLIFrameElement = FakeHTMLIFrameElement;
  globalThis.HTMLElement = FakeNode;
  globalThis.Element = FakeNode;
  globalThis.SVGElement = FakeNode;
  globalThis.Node = FakeNode;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  if (!globalThis.navigator) {
    Object.defineProperty(globalThis, 'navigator', {
      value: { sendBeacon: () => true },
      configurable: true,
    });
  }

  return { fakeWindow, fakeDocument, windowHub, docHub };
}

function findNodes(root, predicate, acc = []) {
  if (!root) return acc;
  if (predicate(root)) acc.push(root);
  for (const child of root.childNodes || []) {
    findNodes(child, predicate, acc);
  }
  return acc;
}

const { fakeDocument, fakeWindow, windowHub, docHub } = setupFakeDom();

const React = (await import('react')).default;
const { act } = await import('react');
const { createRoot } = await import('react-dom/client');

const api = await import('../src/services/api.js');
const { SESSION_CLIENT_STATES, createActivitySessionTracker, useActivitySession } = await import(
  '../src/services/activitySessionTracker.js'
);
const FeedbackModalModule = await import('../src/components/common/FeedbackModal.jsx');
const FeedbackModal = FeedbackModalModule.default;
const { deriveFeedbackPresentation } = FeedbackModalModule;
const ChildDashboard = (await import('../src/components/child/ChildDashboard.jsx')).default;

// =========================================================================
// SUITE A: API Client Contracts (frontend/src/services/api.js)
// =========================================================================

test('api: startActivitySession sends Bearer token, omits client child_id, and returns session_id', async () => {
  const fetchCalls = [];
  globalThis.fetch = async (url, init) => {
    fetchCalls.push({ url, init });
    return new Response(
      JSON.stringify({
        status: 'success',
        session_id: 'sess_backend_123',
        session: { session_id: 'sess_backend_123', status: 'STARTED', child_id: 'child_1' },
      }),
      { status: 201, headers: { 'Content-Type': 'application/json' } }
    );
  };
  api.setAuthToken('jwt_child_token');

  const res = await api.startActivitySession({
    child_id: 'attacker_spoofed_child',
    activity_id: 'counting',
    assignment_id: 'assign_001',
    level: 'Level 2',
    sub_level: '2A',
    steps_total: 5,
    max_score: 100,
    idempotency_key: 'run_key_1',
  });

  assert.equal(res.session_id, 'sess_backend_123');
  assert.equal(fetchCalls.length, 1);
  assert.equal(fetchCalls[0].url, '/api/activity-sessions/start');
  assert.equal(fetchCalls[0].init.method, 'POST');
  assert.equal(fetchCalls[0].init.headers.Authorization, 'Bearer jwt_child_token');
  const sentBody = JSON.parse(fetchCalls[0].init.body);
  assert.equal('child_id' in sentBody, false);
  assert.equal(sentBody.assignment_id, 'assign_001');
  assert.equal(sentBody.activity_id, 'counting');
  assert.equal(sentBody.level, 'Level 2');
  assert.equal(sentBody.sub_level, '2A');
  assert.equal(sentBody.idempotency_key, 'run_key_1');
});

test('api: progress, heartbeat, complete, end (keepalive), and history match Step 2 contracts', async () => {
  const fetchCalls = [];
  globalThis.fetch = async (url, init) => {
    fetchCalls.push({ url, init });
    return new Response(JSON.stringify({ status: 'success', sessions: [], session: { session_id: 's1', status: 'COMPLETED' } }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };
  api.setAuthToken('jwt_child_token');

  await api.updateActivitySessionProgress('s1', { completed_steps: 2, total_steps: 5, event_id: 'ev_2' });
  await api.recordActivitySessionHeartbeat('s1', { elapsed_seconds: 15 });
  await api.completeActivitySession('s1', { score: 90, accuracy: 0.9, time_spent_seconds: 24 });
  await api.endActivitySession('s1', { outcome: 'INTERRUPTED', reason: 'BROWSER_PAGE_EXIT' }, { keepalive: true });
  await api.getChildActivitySessionHistory('child_1', { limit: 10, status: 'COMPLETED', activity_id: 'counting' });

  assert.equal(fetchCalls[0].url, '/api/activity-sessions/s1/progress');
  assert.equal(fetchCalls[0].init.method, 'PATCH');
  assert.equal(fetchCalls[1].url, '/api/activity-sessions/s1/heartbeat');
  assert.equal(fetchCalls[1].init.method, 'POST');
  assert.equal(fetchCalls[2].url, '/api/activity-sessions/s1/complete');
  assert.equal(fetchCalls[2].init.method, 'POST');
  assert.equal(fetchCalls[3].url, '/api/activity-sessions/s1/end');
  assert.equal(fetchCalls[3].init.method, 'POST');
  assert.equal(fetchCalls[3].init.keepalive, true);
  assert.equal(
    fetchCalls[4].url,
    '/api/activity-sessions/child/child_1?status=COMPLETED&activity_id=counting&limit=10'
  );
  assert.equal(fetchCalls[4].init.method || 'GET', 'GET');
});

test('api: parses 401, 403, 409, 500, and network failures accurately', async () => {
  api.setAuthToken('jwt_token');

  for (const statusCode of [401, 403, 409, 500]) {
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: `Error ${statusCode}` }), {
        status: statusCode,
        headers: { 'Content-Type': 'application/json' },
      });
    await assert.rejects(
      () => api.completeActivitySession('s1', { score: 10, accuracy: 0.5, time_spent_seconds: 5 }),
      (err) => {
        assert.equal(err.status, statusCode);
        assert.equal(err.detail, `Error ${statusCode}`);
        assert.equal(err.retryable, statusCode >= 500);
        assert.equal(err.isNetworkError, false);
        return true;
      }
    );
  }

  globalThis.fetch = async () => {
    throw new TypeError('Failed to fetch');
  };
  await assert.rejects(
    () => api.startActivitySession({ activity_id: 'counting' }),
    (err) => {
      assert.equal(err.status, 0);
      assert.equal(err.isNetworkError, true);
      assert.equal(err.retryable, true);
      return true;
    }
  );
});

// =========================================================================
// SUITE B: Central Tracker Lifecycle, Deduplication, Recovery, Exit Events
// =========================================================================

test('tracker: start creates 1 session, retains backend session_id, deduplicates concurrent start()', async () => {
  let startCount = 0;
  const mockApi = {
    startActivitySession: async (payload) => {
      startCount += 1;
      await new Promise((r) => setTimeout(r, 10));
      return {
        session_id: 'srv_sess_100',
        session: {
          session_id: 'srv_sess_100',
          status: 'STARTED',
          assignment_id: payload.assignment_id,
          activity_id: payload.activity_id,
        },
      };
    },
    recordActivitySessionHeartbeat: async () => ({ status: 'success' }),
  };

  const tracker = createActivitySessionTracker({
    activity_id: 'counting',
    assignment_id: 'assign_77',
    level: 'Level 1',
    sub_level: '1B',
    heartbeatIntervalMs: 0,
    autoAttachLifecycle: false,
    api: mockApi,
  });

  const [r1, r2] = await Promise.all([tracker.start(), tracker.start()]);
  assert.equal(startCount, 1);
  assert.equal(r1.session_id, 'srv_sess_100');
  assert.equal(r2.session_id, 'srv_sess_100');
  assert.equal(tracker.getState().sessionId, 'srv_sess_100');
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.STARTED);

  // Calling start() again after already started does not create a second session
  await tracker.start();
  assert.equal(startCount, 1);
  tracker.dispose();
});

test('tracker: progress event_id deduplicates in-flight and completed events', async () => {
  const progressCalls = [];
  const tracker = createActivitySessionTracker({
    activity_id: 'counting',
    heartbeatIntervalMs: 0,
    autoAttachLifecycle: false,
    api: {
      startActivitySession: async () => ({
        session_id: 'srv_sess_prog',
        session: { session_id: 'srv_sess_prog', status: 'STARTED' },
      }),
      updateActivitySessionProgress: async (sid, payload) => {
        progressCalls.push({ sid, payload });
        await new Promise((r) => setTimeout(r, 10));
        return { session: { session_id: sid, status: 'IN_PROGRESS', completed_steps: payload.completed_steps } };
      },
    },
  });

  await tracker.start();
  await Promise.all([
    tracker.reportProgress({ event_id: 'step_1', completed_steps: 1, total_steps: 3 }),
    tracker.reportProgress({ event_id: 'step_1', completed_steps: 1, total_steps: 3 }),
  ]);
  await tracker.reportProgress({ event_id: 'step_1', completed_steps: 1, total_steps: 3 });
  assert.equal(progressCalls.length, 1);
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.IN_PROGRESS);
  tracker.dispose();
});

test('tracker: completion stops heartbeats, blocks duplicate complete() and post-complete abandon()', async () => {
  let completeCount = 0;
  let endCount = 0;
  let heartbeatCount = 0;
  const tracker = createActivitySessionTracker({
    activity_id: 'money',
    heartbeatIntervalMs: 15,
    autoAttachLifecycle: false,
    api: {
      startActivitySession: async () => ({
        session_id: 'srv_sess_done',
        session: { session_id: 'srv_sess_done', status: 'STARTED' },
      }),
      recordActivitySessionHeartbeat: async () => {
        heartbeatCount += 1;
        return { session: { session_id: 'srv_sess_done', status: 'IN_PROGRESS' } };
      },
      completeActivitySession: async () => {
        completeCount += 1;
        return {
          status: 'success',
          session: { session_id: 'srv_sess_done', status: 'COMPLETED' },
          recommendation: { recommended_action: 'MAINTAIN', reason: 'Keep practicing.' },
        };
      },
      endActivitySession: async () => {
        endCount += 1;
        return { session: { session_id: 'srv_sess_done', status: 'ABANDONED' } };
      },
    },
  });

  await tracker.start();
  await new Promise((r) => setTimeout(r, 40));
  const beatsBeforeComplete = heartbeatCount;
  assert.ok(beatsBeforeComplete >= 1);

  const compRes = await tracker.complete({ score: 85, accuracy: 0.85, time_spent_seconds: 20 });
  assert.equal(compRes.session.status, 'COMPLETED');
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.COMPLETED);

  // Heartbeat must remain stopped after completion
  await new Promise((r) => setTimeout(r, 45));
  assert.equal(heartbeatCount, beatsBeforeComplete);

  // Duplicate complete() returns cached result without extra backend call
  await tracker.complete({ score: 85, accuracy: 0.85, time_spent_seconds: 20 });
  assert.equal(completeCount, 1);

  // Abandon after completion must be blocked
  await assert.rejects(() => tracker.abandon('LATE_EXIT'), /completed/i);
  assert.equal(endCount, 0);
  tracker.dispose();
});

test('tracker: abandon blocks subsequent complete() and stops heartbeats', async () => {
  let completeCount = 0;
  const tracker = createActivitySessionTracker({
    activity_id: 'tracing',
    heartbeatIntervalMs: 0,
    autoAttachLifecycle: false,
    api: {
      startActivitySession: async () => ({
        session_id: 'srv_sess_abn',
        session: { session_id: 'srv_sess_abn', status: 'STARTED' },
      }),
      endActivitySession: async (_sid, body) => {
        assert.equal(body.outcome, 'ABANDONED');
        return { session: { session_id: 'srv_sess_abn', status: 'ABANDONED' } };
      },
      completeActivitySession: async () => {
        completeCount += 1;
        return {};
      },
    },
  });

  await tracker.start();
  await tracker.abandon('CHILD_BACK_BUTTON');
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.ABANDONED);

  await assert.rejects(() => tracker.complete({ score: 100, accuracy: 1, time_spent_seconds: 5 }), /abandoned/i);
  assert.equal(completeCount, 0);
  tracker.dispose();
});

test('tracker: network/5xx completion error is recoverable on retry, and non-COMPLETED response never fakes COMPLETED', async () => {
  let attempt = 0;
  const tracker = createActivitySessionTracker({
    activity_id: 'clocks',
    heartbeatIntervalMs: 0,
    autoAttachLifecycle: false,
    api: {
      startActivitySession: async () => ({
        session_id: 'srv_sess_retry',
        session: { session_id: 'srv_sess_retry', status: 'STARTED' },
      }),
      completeActivitySession: async () => {
        attempt += 1;
        if (attempt === 1) {
          const err = new Error('Server overloaded');
          err.status = 503;
          err.retryable = true;
          throw err;
        }
        if (attempt === 2) {
          return { status: 'error', message: 'Rejected' };
        }
        return {
          status: 'success',
          session: { session_id: 'srv_sess_retry', status: 'COMPLETED' },
        };
      },
    },
  });

  await tracker.start();

  // Attempt 1 fails with 503
  await assert.rejects(() => tracker.complete({ score: 80, accuracy: 0.8, time_spent_seconds: 30 }));
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.ERROR);
  assert.equal(tracker.getState().lastError.retryable, true);
  assert.equal(tracker.getState().completionResult, null);

  // Attempt 2 returns malformed/error payload -> rejected cleanly
  await assert.rejects(() => tracker.complete({ score: 80, accuracy: 0.8, time_spent_seconds: 30 }));
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.ERROR);

  // Attempt 3 succeeds
  const res = await tracker.complete({ score: 80, accuracy: 0.8, time_spent_seconds: 30 });
  assert.equal(res.session.status, 'COMPLETED');
  assert.equal(tracker.getState().status, SESSION_CLIENT_STATES.COMPLETED);
  tracker.dispose();
});

test('tracker: visibilitychange hidden pauses heartbeats without abandoning; pagehide uses keepalive interrupt', async () => {
  const endCalls = [];
  let heartbeatCount = 0;
  let sendBeaconCalled = false;
  globalThis.navigator.sendBeacon = () => {
    sendBeaconCalled = true;
    return true;
  };

  fakeDocument.visibilityState = 'visible';
  const tracker = createActivitySessionTracker({
    activity_id: 'memory',
    heartbeatIntervalMs: 20,
    autoAttachLifecycle: true,
    api: {
      startActivitySession: async () => ({
        session_id: 'srv_sess_vis',
        session: { session_id: 'srv_sess_vis', status: 'STARTED' },
      }),
      recordActivitySessionHeartbeat: async () => {
        heartbeatCount += 1;
        return { session: { session_id: 'srv_sess_vis', status: 'IN_PROGRESS' } };
      },
      endActivitySession: async (_sid, body, opts) => {
        endCalls.push({ body, opts });
        return { session: { session_id: 'srv_sess_vis', status: body.outcome } };
      },
      completeActivitySession: async () => ({
        status: 'success',
        session: { session_id: 'srv_sess_vis', status: 'COMPLETED' },
      }),
    },
  });

  await tracker.start();
  assert.equal(docHub.listenerCount('visibilitychange'), 1);
  assert.equal(windowHub.listenerCount('pagehide'), 1);

  // Hide tab -> pauses heartbeats, does NOT call endActivitySession
  fakeDocument.visibilityState = 'hidden';
  fakeDocument.dispatchEvent({ type: 'visibilitychange' });
  const beatsWhileHidden = heartbeatCount;
  await new Promise((r) => setTimeout(r, 50));
  assert.equal(heartbeatCount, beatsWhileHidden);
  assert.equal(endCalls.length, 0);

  // Restore tab -> resumes heartbeats
  fakeDocument.visibilityState = 'visible';
  fakeDocument.dispatchEvent({ type: 'visibilitychange' });
  await new Promise((r) => setTimeout(r, 35));
  assert.ok(heartbeatCount > beatsWhileHidden);

  // Fire pagehide while active -> calls endActivitySession with INTERRUPTED + keepalive: true
  fakeWindow.dispatchEvent({ type: 'pagehide' });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(sendBeaconCalled, false);
  assert.equal(endCalls.length, 1);
  assert.deepEqual(endCalls[0].body, { outcome: 'INTERRUPTED', reason: 'BROWSER_PAGE_EXIT' });
  assert.equal(endCalls[0].opts.keepalive, true);

  // After completion, pagehide must NEVER call endActivitySession again & listeners removed
  await tracker.complete({ score: 90, accuracy: 0.9, time_spent_seconds: 15 });
  assert.equal(windowHub.listenerCount('pagehide'), 0);
  fakeWindow.dispatchEvent({ type: 'pagehide' });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(endCalls.length, 1);
  tracker.dispose();
});

// =========================================================================
// SUITE C: React Hook useActivitySession & React StrictMode Remount Safety
// =========================================================================

test('hook: useActivitySession under React.StrictMode starts only once and propagates assignment_id', async () => {
  const startedPayloads = [];
  const hookApi = {
    startActivitySession: async (payload) => {
      startedPayloads.push(payload);
      await new Promise((r) => setTimeout(r, 15));
      return {
        session_id: 'srv_strict_1',
        session: { session_id: 'srv_strict_1', status: 'STARTED', assignment_id: payload.assignment_id },
      };
    },
    completeActivitySession: async () => ({
      status: 'success',
      session: { session_id: 'srv_strict_1', status: 'COMPLETED' },
    }),
  };

  let latestHook = null;
  function TestHarness() {
    latestHook = useActivitySession({
      activityId: 'counting',
      assignmentId: 'assign_strict_9',
      level: 'Level 2',
      subLevel: '2A',
      stepsTotal: 4,
      heartbeatIntervalMs: 0,
      autoStart: true,
      api: hookApi,
    });
    return React.createElement('div', null, latestHook.sessionStatus);
  }

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(React.createElement(React.StrictMode, null, React.createElement(TestHarness)));
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 40));
  });

  assert.equal(startedPayloads.length, 1);
  assert.equal(startedPayloads[0].assignment_id, 'assign_strict_9');
  assert.equal(startedPayloads[0].activity_id, 'counting');
  assert.equal(latestHook.sessionId, 'srv_strict_1');
  assert.equal(latestHook.sessionStatus, SESSION_CLIENT_STATES.STARTED);

  await act(async () => {
    await latestHook.completeSession({ score: 100, accuracy: 1, time_spent_seconds: 12 });
  });
  assert.equal(latestHook.sessionStatus, SESSION_CLIENT_STATES.COMPLETED);

  await act(async () => {
    root.unmount();
  });
});

// =========================================================================
// SUITE D: FeedbackModal Failure vs Success Rendering & Retry Safety
// =========================================================================

test('FeedbackModal: failed backend submission suppresses confetti/praise and guards retry', async () => {
  globalThis.__CONFETTI_CALLS__ = [];
  const spoken = [];
  globalThis.__MOCK_AUTH__ = {
    speakText: (msg) => spoken.push(msg),
  };

  const errPresentation = deriveFeedbackPresentation({
    status: 'error',
    message: 'Backend unavailable (503)',
    accuracy: 0.95,
    time_spent_seconds: 18,
  });
  assert.equal(errPresentation.submissionFailed, true);
  assert.equal(errPresentation.shouldTriggerConfetti, false);
  assert.equal(errPresentation.title, 'Progress Not Saved Yet');

  let retryCalls = 0;
  let resolveRetry;
  const onRetrySubmission = () => {
    retryCalls += 1;
    return new Promise((r) => {
      resolveRetry = r;
    });
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  await act(async () => {
    root.render(
      React.createElement(FeedbackModal, {
        isOpen: true,
        result: {
          status: 'error',
          message: 'Backend unavailable (503)',
          accuracy: 0.95,
          time_spent_seconds: 18,
        },
        onClose: () => {},
        onRetry: () => {},
        onRetrySubmission,
      })
    );
  });

  // Never triggers confetti or celebratory praise
  assert.equal(globalThis.__CONFETTI_CALLS__.length, 0);
  assert.ok(spoken[0].includes('could not save'));
  assert.ok(container.textContent.includes('Progress Not Saved Yet'));
  assert.ok(container.textContent.includes('Backend unavailable (503)'));

  // Clicking Try Saving Again twice while in-flight fires onRetrySubmission only once
  const buttons = findNodes(container, (n) => n.tagName === 'BUTTON');
  const retryBtn = buttons.find((b) => b.textContent.includes('Try Saving Again'));
  assert.ok(retryBtn);

  const propKey = Object.keys(retryBtn).find((k) => k.startsWith('__reactProps$'));
  assert.ok(propKey);
  await act(async () => {
    retryBtn[propKey].onClick({ preventDefault() {}, stopPropagation() {} });
  });
  // While still in-flight, localRetrying disables repeat clicks
  const propKeyWhileBusy = Object.keys(retryBtn).find((k) => k.startsWith('__reactProps$'));
  assert.equal(retryBtn[propKeyWhileBusy].disabled, true);
  assert.ok(retryBtn.textContent.includes('Retrying Save...'));
  assert.equal(retryCalls, 1);

  await act(async () => {
    if (resolveRetry) resolveRetry();
  });
  const propKeyAfterResolve = Object.keys(retryBtn).find((k) => k.startsWith('__reactProps$'));
  assert.equal(retryBtn[propKeyAfterResolve].disabled, false);

  // Confirm retry via confirmed success modal triggers confetti once
  const okContainer = fakeDocument.createElement('div');
  const okRoot = createRoot(okContainer);
  await act(async () => {
    okRoot.render(
      React.createElement(FeedbackModal, {
        isOpen: true,
        result: {
          accuracy: 0.9,
          time_spent_seconds: 15,
          recommendation: {
            recommended_action: 'ADVANCE_SUB_LEVEL',
            target_level: 'Level 2',
            target_sub_level: '2A',
            reason: 'Strong accuracy.',
          },
        },
        onClose: () => {},
        onRetry: () => {},
      })
    );
  });

  assert.equal(globalThis.__CONFETTI_CALLS__.length, 1);
  assert.ok(okContainer.textContent.includes('Outstanding Work!'));
  assert.ok(okContainer.textContent.includes('Strong accuracy.'));

  await act(async () => {
    if (resolveRetry) resolveRetry();
    root.unmount();
    okRoot.unmount();
  });
  void retryCalls;
});

// =========================================================================
// SUITE E: ChildDashboard Assignment Context Propagation
// =========================================================================

test('ChildDashboard: forwards real assignmentId (and null without inventing IDs) on activity launch', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/children/child_1')) {
      return new Response(
        JSON.stringify({
          child_id: 'child_1',
          name: 'Aarav',
          active_assignments: [
            {
              assignment_id: 'assign_real_42',
              activity_id: 'math_counting',
              level: 'Level 2',
              sub_level: '2A',
              status: 'ACTIVE',
            },
            {
              activity_id: 'math_money',
              level: 'Level 1',
              sub_level: '1A',
              status: 'ACTIVE',
            },
          ],
          recent_history: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } });
  };
  api.setAuthToken('jwt_child_token');

  const launched = [];
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(ChildDashboard, {
        onLaunchActivity: (activityId, level, subLevel, assignmentId) => {
          launched.push({ activityId, level, subLevel, assignmentId });
        },
      })
    );
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 25));
  });

  const cardsText = container.textContent;
  assert.ok(cardsText.includes('Count Friendly Animals'));
  assert.ok(cardsText.includes('Market Store & Money'));
  const buttons = findNodes(container, (n) => n.tagName === 'BUTTON');
  const activityButtons = buttons.filter((b) =>
    Object.keys(b).some((k) => k.startsWith('__reactProps$') && typeof b[k]?.onClick === 'function') &&
    b.textContent.includes('Play Activity')
  );
  assert.equal(activityButtons.length, 2);

  await act(async () => {
    for (const btn of activityButtons) {
      const propKey = Object.keys(btn).find((k) => k.startsWith('__reactProps$'));
      btn[propKey].onClick({ preventDefault() {}, stopPropagation() {} });
    }
  });

  assert.equal(launched.length, 2);
  assert.deepEqual(launched[0], {
    activityId: 'math_counting',
    level: 'Level 2',
    subLevel: '2A',
    assignmentId: 'assign_real_42',
  });
  assert.deepEqual(launched[1], {
    activityId: 'math_money',
    level: 'Level 1',
    subLevel: '1A',
    assignmentId: null,
  });

  await act(async () => {
    root.unmount();
  });
});
