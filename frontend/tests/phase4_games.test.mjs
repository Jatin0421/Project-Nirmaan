import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./test_loader.mjs', import.meta.url);

// Shared minimal DOM shim for React 19 game integration tests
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
      for (const fn of Array.from(listeners.get(event.type) || [])) fn(event);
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
    this.width = 480;
    this.height = 360;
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
        const t = new FakeNode(3);
        t._textContent = this._textContent;
        t.parentNode = this;
        this.childNodes.push(t);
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
  getBoundingClientRect() {
    return { left: 0, top: 0, width: this.width, height: this.height };
  }
  getContext() {
    return {
      lineCap: 'round',
      lineJoin: 'round',
      strokeStyle: '#000',
      fillStyle: '#fff',
      lineWidth: 12,
      clearRect() {},
      fillRect() {},
      strokeRect() {},
      setLineDash() {},
      beginPath() {},
      moveTo() {},
      lineTo() {},
      stroke() {},
      arc() {},
    };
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
    for (const fn of Array.from(this.listeners.get(event.type) || [])) fn(event);
    return true;
  }
}

function setupDom() {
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
  return { fakeDocument, fakeWindow, windowHub, docHub };
}

function findNodes(root, predicate, acc = []) {
  if (!root) return acc;
  if (predicate(root)) acc.push(root);
  for (const child of root.childNodes || []) findNodes(child, predicate, acc);
  return acc;
}

function getReactProps(node) {
  const key = Object.keys(node).find((k) => k.startsWith('__reactProps$'));
  return key ? node[key] : null;
}

function createMockSessionApi(options = {}) {
  const calls = { start: [], progress: [], heartbeat: [], complete: [], end: [] };
  let sessionSeq = 0;
  let failStartCount = options.failStartCount || 0;
  let failCompleteCount = options.failCompleteCount || 0;

  return {
    calls,
    api: {
      startActivitySession: async (payload) => {
        calls.start.push(payload);
        if (failStartCount > 0) {
          failStartCount -= 1;
          const err = new Error('Start session unavailable');
          err.status = 503;
          err.retryable = true;
          throw err;
        }
        sessionSeq += 1;
        const sid = `sess_${sessionSeq}`;
        return {
          status: 'success',
          session_id: sid,
          session: { session_id: sid, status: 'STARTED', ...payload },
        };
      },
      updateActivitySessionProgress: async (sid, payload) => {
        calls.progress.push({ sid, payload });
        return { status: 'success', session: { session_id: sid, status: 'IN_PROGRESS', ...payload } };
      },
      recordActivitySessionHeartbeat: async (sid, payload) => {
        calls.heartbeat.push({ sid, payload });
        return { status: 'success', session: { session_id: sid, status: 'IN_PROGRESS' } };
      },
      completeActivitySession: async (sid, payload) => {
        calls.complete.push({ sid, payload });
        if (failCompleteCount > 0) {
          failCompleteCount -= 1;
          const err = new Error('Temporary completion failure');
          err.status = 503;
          err.retryable = true;
          throw err;
        }
        const pathAcc = options.pathAccuracy ?? (payload.path_points ? 0.88 : undefined);
        const devScore = options.deviationScore ?? (payload.path_points ? 4.2 : undefined);
        return {
          status: 'success',
          already_completed: false,
          session: {
            session_id: sid,
            status: 'COMPLETED',
            accuracy: payload.accuracy,
            duration_seconds: 12,
          },
          attempt: {
            attempt_id: `att_${sid}`,
            accuracy: payload.accuracy,
            time_spent_seconds: 12,
            ...(pathAcc !== undefined ? { path_accuracy: pathAcc, deviation_score: devScore } : {}),
          },
          recommendation: {
            recommended_action: 'MAINTAIN',
            target_level: 'Level 1',
            reason: 'Steady progress.',
          },
        };
      },
      endActivitySession: async (sid, payload) => {
        calls.end.push({ sid, payload });
        return {
          status: 'success',
          session: { session_id: sid, status: payload.outcome },
        };
      },
    },
  };
}

const { fakeDocument } = setupDom();
const React = (await import('react')).default;
const { act } = await import('react');
const { createRoot } = await import('react-dom/client');

const CountingActivity = (await import('../src/activities/CountingActivity.jsx')).default;
const MoneyChangeActivity = (await import('../src/activities/MoneyChangeActivity.jsx')).default;
const PhonicsActivity = (await import('../src/activities/PhonicsActivity.jsx')).default;
const TracingActivity = (await import('../src/activities/TracingActivity.jsx')).default;
const FishTappingActivity = (await import('../src/activities/FishTappingActivity.jsx')).default;
const MemoryCardsActivity = (await import('../src/activities/MemoryCardsActivity.jsx')).default;

// =========================================================================
// GAME 1: COUNTING ACTIVITY (math_counting)
// =========================================================================

test('CountingActivity: tracks full-session lifecycle, cumulative errors, duration, and single completion without legacy submitAttempt', async () => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/lit_phonics/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'lit_phonics',
          level: 'Level 1',
          sub_level: 'B',
          content: {
            questions: [
              {
                letter: 'A',
                sound: 'ah',
                spoken_prompt: 'A makes the sound Ah. Which word begins with Ah?',
                correct_word: 'Apple',
                correct_emoji: '🍎',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
              {
                letter: 'B',
                sound: 'buh',
                spoken_prompt: 'B makes the sound Buh. Which word begins with Buh?',
                correct_word: 'Ball',
                correct_emoji: '⚽',
                options: [
                  { word: 'Dog', emoji: '🐶' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Duck', emoji: '🦆' },
                ],
              },
              {
                letter: 'C',
                sound: 'kuh',
                spoken_prompt: 'C makes the sound Kuh. Which word begins with Kuh?',
                correct_word: 'Cat',
                correct_emoji: '🐱',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Fish', emoji: '🐟' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  let legacyAttemptsCalled = 0;
  globalThis.fetch = async (url) => {
    if (url.includes('/api/attempts')) legacyAttemptsCalled += 1;
    if (url.includes('/api/activities/math_counting/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'math_counting',
          level: 'Level 2',
          sub_level: '2A',
          content: {
            items: [
              { target: 3, item: '🦁', name: 'lions', options: [2, 3, 4] },
              { target: 4, item: '🐘', name: 'elephants', options: [3, 4, 5] },
              { target: 2, item: '🦒', name: 'giraffes', options: [1, 2, 3] },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => { backCalled += 1; },
        level: 'Level 2',
        subLevel: '2A',
        assignmentId: 'assign_cnt_1',
        sessionApi: mockApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'math_counting');
  assert.equal(calls.start[0].assignment_id, 'assign_cnt_1');
  assert.equal(calls.start[0].level, 'Level 2');
  assert.equal(calls.start[0].sub_level, '2A');
  assert.equal(calls.start[0].steps_total, 3);

  // Q1 (target 3): pick 3 (correct)
  let optionBtns = findNodes(container, (n) => n.tagName === 'BUTTON' && ['2', '3', '4'].includes(n.textContent.trim()));
  await act(async () => {
    getReactProps(optionBtns.find((b) => b.textContent.trim() === '3')).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  // Q2 (target 4): pick 3 (incorrect -> records COUNTING_TARGET_MISMATCH cumulative error!)
  optionBtns = findNodes(container, (n) => n.tagName === 'BUTTON' && ['3', '4', '5'].includes(n.textContent.trim()));
  await act(async () => {
    getReactProps(optionBtns.find((b) => b.textContent.trim() === '3')).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  // Q3 (target 2): pick 2 (correct) after slight pause to verify cumulative duration across questions
  await new Promise((r) => setTimeout(r, 30));
  optionBtns = findNodes(container, (n) => n.tagName === 'BUTTON' && ['1', '2', '3'].includes(n.textContent.trim()));
  await act(async () => {
    getReactProps(optionBtns.find((b) => b.textContent.trim() === '2')).onClick({});
    await new Promise((r) => setTimeout(r, 25));
  });

  assert.equal(calls.progress.length, 3);
  assert.deepEqual(calls.progress.map((p) => p.payload.event_id), ['counting_q_0', 'counting_q_1', 'counting_q_2']);
  assert.equal(calls.progress[1].payload.items_incorrect, 1);
  assert.deepEqual(calls.progress[1].payload.error_patterns, ['COUNTING_TARGET_MISMATCH']);

  assert.equal(calls.complete.length, 1);
  const compPayload = calls.complete[0].payload;
  assert.equal(compPayload.items_attempted, 3);
  assert.equal(compPayload.items_correct, 2);
  assert.equal(compPayload.items_incorrect, 1);
  assert.equal(compPayload.accuracy, 0.67);
  assert.deepEqual(compPayload.error_patterns, ['COUNTING_TARGET_MISMATCH']);
  assert.ok(compPayload.activity_metrics.client_duration_seconds >= 1);
  assert.equal(legacyAttemptsCalled, 0);
  assert.ok(container.textContent.includes('Great Practice!'));

  // Clicking My Activities after confirmed completion must NOT trigger abandonment
  const myActivitiesBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('My Activities'))[0];
  await act(async () => {
    await getReactProps(myActivitiesBtn).onClick({});
  });
  assert.equal(calls.end.length, 0);
  assert.equal(backCalled, 1);

  await act(async () => { root.unmount(); });

});

test('CountingActivity: handles start retry, recoverable complete retry, Practice Again new run, and Back abandonment', async () => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/lit_phonics/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'lit_phonics',
          level: 'Level 1',
          sub_level: 'B',
          content: {
            questions: [
              {
                letter: 'A',
                sound: 'ah',
                spoken_prompt: 'A makes the sound Ah. Which word begins with Ah?',
                correct_word: 'Apple',
                correct_emoji: '🍎',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
              {
                letter: 'B',
                sound: 'buh',
                spoken_prompt: 'B makes the sound Buh. Which word begins with Buh?',
                correct_word: 'Ball',
                correct_emoji: '⚽',
                options: [
                  { word: 'Dog', emoji: '🐶' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Duck', emoji: '🦆' },
                ],
              },
              {
                letter: 'C',
                sound: 'kuh',
                spoken_prompt: 'C makes the sound Kuh. Which word begins with Kuh?',
                correct_word: 'Cat',
                correct_emoji: '🐱',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Fish', emoji: '🐟' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  const { calls, api: mockApi } = createMockSessionApi({ failStartCount: 1, failCompleteCount: 1 });
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => { backCalled += 1; },
        assignmentId: 'assign_cnt_2',
        sessionApi: mockApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  // Initial start failed -> Retry Start Session button visible & gameplay disabled
  assert.ok(container.textContent.includes('Retry Start Session'));
  const retryStartBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Retry Start Session'))[0];
  await act(async () => {
    await getReactProps(retryStartBtn).onClick({});
  });
  assert.equal(calls.start.length, 2);

  // Finish all 3 questions with failure on 1st completion
  for (const ans of ['3', '4', '2']) {
    const btns = findNodes(container, (n) => n.tagName === 'BUTTON' && ['1', '2', '3', '4', '5'].includes(n.textContent.trim()));
    await act(async () => {
      getReactProps(btns.find((b) => b.textContent.trim() === ans)).onClick({});
      await new Promise((r) => setTimeout(r, 20));
    });
  }

  assert.equal(globalThis.__CONFETTI_CALLS__.length, 0);
  assert.ok(container.textContent.includes('Progress Not Saved Yet'));

  // Retry submission reuses SAME session sess_2
  const retrySaveBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Try Saving Again'))[0];
  await act(async () => {
    await getReactProps(retrySaveBtn).onClick({});
  });
  assert.equal(calls.complete.length, 2);
  assert.equal(calls.complete[0].sid, calls.complete[1].sid);
  assert.equal(globalThis.__CONFETTI_CALLS__.length, 1);

  // Click Practice Again -> creates NEW session with NEW idempotency_key
  const practiceAgainBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Practice Again'))[0];
  await act(async () => {
    getReactProps(practiceAgainBtn).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });
  assert.equal(calls.start.length, 3);
  assert.notEqual(calls.start[2].idempotency_key, calls.start[1].idempotency_key);

  // Click Back mid-run -> abandons new session sess_2 (sess_1 was already completed)
  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back'))[0];
  await act(async () => {
    await getReactProps(backBtn).onClick({});
  });
  assert.equal(calls.end.length, 1);
  assert.equal(calls.end[0].sid, 'sess_2');
  assert.equal(calls.end[0].payload.outcome, 'ABANDONED');
  assert.equal(backCalled, 1);

  await act(async () => { root.unmount(); });

});

// =========================================================================
// GAME 2: MONEY CHANGE ACTIVITY (math_money)
// =========================================================================

test('MoneyChangeActivity: tracks all 3 scenarios, cumulative change errors, full duration, and single completion', async () => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/math_money/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'math_money',
          level: 'Level 1',
          sub_level: 'A',
          content: {
            scenarios: [
              { item_name: 'Fresh Apple', emoji: '🍎', price: 5, given: 10, change_options: [3, 5, 2], correct_change: 5 },
              { item_name: 'Drawing Pencil', emoji: '✏️', price: 2, given: 5, change_options: [2, 3, 4], correct_change: 3 },
              { item_name: 'Toy Bus', emoji: '🚌', price: 10, given: 20, change_options: [5, 10, 15], correct_change: 10 },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => { backCalled += 1; },
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_money_1',
        sessionApi: mockApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'math_money');
  assert.equal(calls.start[0].assignment_id, 'assign_money_1');
  assert.equal(calls.start[0].sub_level, 'A');

  // S1: Apple price 5, paid 10 -> pick ₹3 (incorrect! accumulates CHANGE_ARITHMETIC_ERROR)
  let opts = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('₹'));
  await act(async () => {
    getReactProps(opts.find((b) => b.textContent.trim() === '₹3')).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  // S2: Pencil price 2, paid 5 -> pick ₹3 (correct)
  opts = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('₹'));
  await act(async () => {
    getReactProps(opts.find((b) => b.textContent.trim() === '₹3')).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  // S3: Toy Bus price 10, paid 20 -> pick ₹10 (correct even after prior error -> error_patterns must persist!)
  opts = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('₹'));
  await act(async () => {
    getReactProps(opts.find((b) => b.textContent.trim() === '₹10')).onClick({});
    await new Promise((r) => setTimeout(r, 25));
  });

  assert.equal(calls.progress.length, 3);
  assert.deepEqual(calls.progress.map((p) => p.payload.event_id), ['money_s_0', 'money_s_1', 'money_s_2']);
  assert.equal(calls.complete.length, 1);
  const compPayload = calls.complete[0].payload;
  assert.equal(compPayload.items_attempted, 3);
  assert.equal(compPayload.items_correct, 2);
  assert.equal(compPayload.items_incorrect, 1);
  assert.equal(compPayload.accuracy, 0.67);
  assert.deepEqual(compPayload.error_patterns, ['CHANGE_ARITHMETIC_ERROR']);
  assert.equal(calls.end.length, 0);

  // Back after completion -> no abandon call
  const myActivitiesBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('My Activities'))[0];
  await act(async () => {
    await getReactProps(myActivitiesBtn).onClick({});
  });
  assert.equal(calls.end.length, 0);
  assert.equal(backCalled, 1);

  await act(async () => { root.unmount(); });

});

test('MoneyChangeActivity: records ABANDONED on Back exit mid-activity', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => { backCalled += 1; },
        assignmentId: 'assign_money_2',
        sessionApi: mockApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back'))[0];
  await act(async () => {
    await getReactProps(backBtn).onClick({});
  });
  assert.equal(calls.end.length, 1);
  assert.equal(calls.end[0].payload.outcome, 'ABANDONED');
  assert.equal(calls.complete.length, 0);
  assert.equal(backCalled, 1);

  await act(async () => { root.unmount(); });

});

// =========================================================================
// GAME 3: PHONICS ACTIVITY (lit_phonics)
// =========================================================================

test('PhonicsActivity: tracks 3 letter-sound questions, cumulative errors, full duration, and single completion', async () => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/lit_phonics/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'lit_phonics',
          level: 'Level 1',
          sub_level: 'B',
          content: {
            questions: [
              {
                letter: 'A',
                sound: 'ah',
                spoken_prompt: 'A makes the sound Ah. Which word begins with Ah?',
                correct_word: 'Apple',
                correct_emoji: '🍎',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
              {
                letter: 'B',
                sound: 'buh',
                spoken_prompt: 'B makes the sound Buh. Which word begins with Buh?',
                correct_word: 'Ball',
                correct_emoji: '⚽',
                options: [
                  { word: 'Dog', emoji: '🐶' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Duck', emoji: '🦆' },
                ],
              },
              {
                letter: 'C',
                sound: 'kuh',
                spoken_prompt: 'C makes the sound Kuh. Which word begins with Kuh?',
                correct_word: 'Cat',
                correct_emoji: '🐱',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Fish', emoji: '🐟' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(PhonicsActivity, {
        onBack: () => { backCalled += 1; },
        level: 'Level 1',
        subLevel: 'B',
        assignmentId: 'assign_phonics_1',
        sessionApi: mockApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'lit_phonics');
  assert.equal(calls.start[0].assignment_id, 'assign_phonics_1');

  // Q1 (A): pick Ball (incorrect!)
  let btns = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Ball'));
  await act(async () => {
    getReactProps(btns[0]).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  // Q2 (B): pick Ball (correct)
  btns = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Ball'));
  await act(async () => {
    getReactProps(btns[0]).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  // Q3 (C): pick Cat (correct)
  btns = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Cat'));
  await act(async () => {
    getReactProps(btns[0]).onClick({});
    await new Promise((r) => setTimeout(r, 25));
  });

  assert.equal(calls.progress.length, 3);
  assert.deepEqual(calls.progress.map((p) => p.payload.event_id), ['phonics_q_0', 'phonics_q_1', 'phonics_q_2']);
  assert.equal(calls.complete.length, 1);
  const compPayload = calls.complete[0].payload;
  assert.equal(compPayload.items_attempted, 3);
  assert.equal(compPayload.items_correct, 2);
  assert.equal(compPayload.items_incorrect, 1);
  assert.equal(compPayload.accuracy, 0.67);
  assert.deepEqual(compPayload.error_patterns, ['PHONIC_LETTER_MISMATCH']);

  const myActivitiesBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('My Activities'))[0];
  await act(async () => {
    await getReactProps(myActivitiesBtn).onClick({});
  });
  assert.equal(calls.end.length, 0);
  assert.equal(backCalled, 1);

  await act(async () => { root.unmount(); });

});

test('PhonicsActivity: records ABANDONED on Back exit mid-activity', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(
      React.createElement(PhonicsActivity, {
        onBack: () => { backCalled += 1; },
        assignmentId: 'assign_phonics_2',
        sessionApi: mockApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back'))[0];
  await act(async () => {
    await getReactProps(backBtn).onClick({});
  });
  assert.equal(calls.end.length, 1);
  assert.equal(calls.end[0].payload.outcome, 'ABANDONED');
  assert.equal(backCalled, 1);

  await act(async () => { root.unmount(); });

});

// =========================================================================
// GAME 4: TRACING ACTIVITY (motor_trace)
// =========================================================================

test('TracingActivity: bounded stroke progress, OpenCV metrics, Clear vs Practice Again modal closure, template timing continuity', async (t) => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/motor_trace/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'motor_trace',
          level: 'Level 1',
          sub_level: '1A',
          content: {
            templates: [
              { id: 'circle', name: 'Circle', prompt: 'Trace smoothly along the circle with your finger.' },
              { id: 'square', name: 'Square', prompt: 'Trace the four sides of the square.' },
              { id: 'letter_A', name: 'Letter A', prompt: 'Trace letter A from top to bottom.' },
            ],
            guide_width: 14,
            stroke_width: 10,
            min_accuracy_threshold: 0.60,
            line_dash: [12, 12],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  let visionCalls = 0;
  const mockVision = async (templateId, pts) => {
    visionCalls += 1;
    return {
      path_accuracy: 0.86,
      mean_deviation_pixels: 5.4,
      feedback_message: `Great ${templateId} (${pts.length} pts)`,
    };
  };

  const { calls, api: mockApi } = createMockSessionApi({ pathAccuracy: 0.88, deviationScore: 4.1 });
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(TracingActivity, {
        onBack: () => { backCalled += 1; },
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_trace_1',
        sessionApi: mockApi,
        visionAnalyzer: mockVision,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'motor_trace');
  assert.equal(calls.start[0].assignment_id, 'assign_trace_1');

  const canvas = findNodes(container, (n) => n.tagName === 'CANVAS')[0];
  assert.ok(canvas);

  // Switch template to Square first (must NOT trigger completion or break session timer)
  const squareBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.trim() === 'Square')[0];
  await act(async () => {
    getReactProps(squareBtn).onClick({});
  });

  // Draw stroke 1 (6 points) -> zero progress calls during mouseMove; 1 bounded checkpoint on mouseUp
  await act(async () => {
    const props = getReactProps(canvas);
    props.onMouseDown({ clientX: 100, clientY: 100, preventDefault() {} });
    for (let i = 1; i <= 5; i += 1) {
      props.onMouseMove({ clientX: 100 + i * 20, clientY: 100 + i * 10, preventDefault() {} });
    }
  });
  assert.equal(calls.progress.length, 0);

  await act(async () => {
    await getReactProps(canvas).onMouseUp();
  });
  assert.equal(visionCalls, 1);
  assert.equal(calls.progress.length, 1);
  assert.equal(calls.progress[0].payload.event_id, 'trace_stroke_1');

  // Clear Canvas once -> distinguishes clear_count from completion retries
  const clearBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Clear Canvas'))[0];
  await act(async () => {
    getReactProps(clearBtn).onClick({});
  });
  assert.equal(calls.progress.length, 2);
  assert.equal(calls.progress[1].payload.event_id, 'trace_clear_1');
  assert.equal(calls.progress[1].payload.retry_count, 1);

  // Draw second stroke (7 points) then Submit Stroke
  await act(async () => {
    const props = getReactProps(canvas);
    props.onMouseDown({ clientX: 120, clientY: 120, preventDefault() {} });
    for (let i = 1; i <= 6; i += 1) {
      props.onMouseMove({ clientX: 120 + i * 15, clientY: 120, preventDefault() {} });
    }
  });
  await act(async () => {
    await getReactProps(canvas).onMouseUp();
  });
  assert.equal(calls.progress.length, 3);
  assert.equal(calls.progress[2].payload.event_id, 'trace_stroke_2');

  const submitBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Submit Stroke'))[0];
  await act(async () => {
    await getReactProps(submitBtn).onClick({});
  });

  assert.equal(calls.complete.length, 1);
  const compPayload = calls.complete[0].payload;
  assert.equal(compPayload.notes, 'square');
  assert.equal(compPayload.path_points.length, 7);
  assert.equal(compPayload.attempts_count, 2);
  assert.equal(compPayload.activity_metrics.clear_count, 1);
  assert.equal(compPayload.activity_metrics.template_switches, 1);
  assert.ok(container.textContent.includes('OpenCV Path Accuracy'));
  assert.ok(container.textContent.includes('88%'));

  // Clicking Practice Again must CLOSE the modal and start a fresh session sess_2
  const practiceAgainBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Practice Again'))[0];
  await act(async () => {
    getReactProps(practiceAgainBtn).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });
  assert.ok(!container.textContent.includes('Outstanding Work!'));
  assert.equal(calls.start.length, 2);
  assert.notEqual(calls.start[1].idempotency_key, calls.start[0].idempotency_key);

  // Exit mid-new-session -> ABANDONED
  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back'))[0];
  await act(async () => {
    await getReactProps(backBtn).onClick({});
  });
  assert.equal(calls.end.length, 1);
  assert.equal(calls.end[0].sid, 'sess_2');
  assert.equal(calls.end[0].payload.outcome, 'ABANDONED');
  assert.equal(backCalled, 1);
});

// =========================================================================
// GAME 5: FISH TAPPING ACTIVITY (vm_fish_tap)
// =========================================================================

test('FishTappingActivity: fixes stale closure (exact hits/misses & duration) and restarts timer cleanly on Retry', async (t) => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/vm_fish_tap/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'vm_fish_tap',
          level: 'Level 1',
          sub_level: null,
          content: {
            speed: 0.9,
            target_size: 70,
            fish_count: 3,
            distractor_count: 5,
            duration_seconds: 25,
            tick_interval_ms: 1000,
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
        onBack: () => { backCalled += 1; },
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_fish_1',
        sessionApi: mockApi,
        durationSeconds: 3,
        tickIntervalMs: 20,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'vm_fish_tap');
  assert.equal(calls.start[0].assignment_id, 'assign_fish_1');

  // Tap fish 3 times + 1 miss on aquarium background during the timer
  const fishBtns = findNodes(container, (n) => n.tagName === 'BUTTON' && ['🐠', '🐟', '🐡'].includes(n.textContent.trim()));
  assert.ok(fishBtns.length >= 1);
  const aquarium = findNodes(
    container,
    (n) => n.tagName === 'DIV' && n.textContent.includes('Tapped Fish:') && typeof getReactProps(n)?.onClick === 'function'
  )[0];
  assert.ok(aquarium);

  await act(async () => {
    const fProp = getReactProps(fishBtns[0]);
    fProp.onClick({ stopPropagation() {} });
    fProp.onClick({ stopPropagation() {} });
    fProp.onClick({ stopPropagation() {} });
    const aqProp = getReactProps(aquarium);
    aqProp.onClick({ target: aquarium });
  });

  // Wait for 3-tick countdown (3 * 20ms = 60ms) + buffer
  await act(async () => { await new Promise((r) => setTimeout(r, 95)); });

  assert.equal(calls.complete.length, 1);
  const compPayload = calls.complete[0].payload;
  // Stale closure would have reported 0 hits / 0 misses; verify exact 3 hits, 1 miss, 0.75 accuracy!
  assert.equal(compPayload.items_correct, 3);
  assert.equal(compPayload.items_incorrect, 1);
  assert.equal(compPayload.items_attempted, 4);
  assert.equal(compPayload.accuracy, 0.75);
  assert.equal(compPayload.activity_metrics.hits, 3);
  assert.equal(compPayload.activity_metrics.misses, 1);
  assert.ok(compPayload.activity_metrics.client_duration_seconds >= 1);
  assert.ok(container.textContent.includes('Great Practice!'));

  // Retry ("Practice Again") -> MUST restart countdown timer & start new session sess_2!
  const practiceAgainBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Practice Again'))[0];
  await act(async () => {
    getReactProps(practiceAgainBtn).onClick({});
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  assert.equal(calls.start.length, 2);

  // Wait for second run countdown to finish -> confirms Retry actually restarted the timer!
  await act(async () => { await new Promise((r) => setTimeout(r, 95)); });
  assert.equal(calls.complete.length, 2);
  assert.equal(calls.complete[1].sid, 'sess_2');
  assert.equal(calls.complete[1].payload.items_attempted, 0);
  assert.equal(calls.complete[1].payload.accuracy, 0);

  const myActivitiesBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('My Activities'))[0];
  await act(async () => {
    await getReactProps(myActivitiesBtn).onClick({});
  });
  assert.equal(calls.end.length, 0);
  assert.equal(backCalled, 1);
});

test('FishTappingActivity: records ABANDONED on Back exit mid-game', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
        onBack: () => { backCalled += 1; },
        assignmentId: 'assign_fish_2',
        sessionApi: mockApi,
        durationSeconds: 10,
        tickIntervalMs: 50,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back'))[0];
  await act(async () => {
    await getReactProps(backBtn).onClick({});
  });
  assert.equal(calls.end.length, 1);
  assert.equal(calls.end[0].payload.outcome, 'ABANDONED');
  assert.equal(backCalled, 1);
});

// =========================================================================
// GAME 6: MEMORY CARDS ACTIVITY (mem_cards)
// =========================================================================

test('MemoryCardsActivity: fixes final-flip race condition (accurate total_flips, mismatches, accuracy) and completes once', async (t) => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  globalThis.fetch = async (url) => {
    if (url.includes('/api/activities/lit_phonics/content')) {
      return new Response(
        JSON.stringify({
          activity_id: 'lit_phonics',
          level: 'Level 1',
          sub_level: 'B',
          content: {
            questions: [
              {
                letter: 'A',
                sound: 'ah',
                spoken_prompt: 'A makes the sound Ah. Which word begins with Ah?',
                correct_word: 'Apple',
                correct_emoji: '🍎',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
              {
                letter: 'B',
                sound: 'buh',
                spoken_prompt: 'B makes the sound Buh. Which word begins with Buh?',
                correct_word: 'Ball',
                correct_emoji: '⚽',
                options: [
                  { word: 'Dog', emoji: '🐶' },
                  { word: 'Ball', emoji: '⚽' },
                  { word: 'Duck', emoji: '🦆' },
                ],
              },
              {
                letter: 'C',
                sound: 'kuh',
                spoken_prompt: 'C makes the sound Kuh. Which word begins with Kuh?',
                correct_word: 'Cat',
                correct_emoji: '🐱',
                options: [
                  { word: 'Apple', emoji: '🍎' },
                  { word: 'Fish', emoji: '🐟' },
                  { word: 'Cat', emoji: '🐱' },
                ],
              },
            ],
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );
    }
    return new Response(JSON.stringify({}), { status: 200 });
  };

  const orderedDeck = [
    { id: 'c1', pairId: 'cat', emoji: '🐱', name: 'Cat' },
    { id: 'c2', pairId: 'dog', emoji: '🐶', name: 'Dog' },
    { id: 'c3', pairId: 'cat', emoji: '🐱', name: 'Cat' },
    { id: 'c4', pairId: 'dog', emoji: '🐶', name: 'Dog' },
    { id: 'c5', pairId: 'car', emoji: '🚗', name: 'Car' },
    { id: 'c6', pairId: 'car', emoji: '🚗', name: 'Car' },
  ];

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => { backCalled += 1; },
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_mem_1',
        sessionApi: mockApi,
        mismatchDelayMs: 10,
        initialCards: orderedDeck,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'mem_cards');
  assert.equal(calls.start[0].assignment_id, 'assign_mem_1');

  const getCardButtons = () =>
    findNodes(container, (n) => n.tagName === 'BUTTON' && (n.getAttribute('class') || '').includes('h-36'));

  // Step 1: flip idx 0 (Cat) + idx 1 (Dog) -> 2 flips, MISMATCH!
  await act(async () => { getReactProps(getCardButtons()[0]).onClick(); });
  await act(async () => { getReactProps(getCardButtons()[1]).onClick(); });
  await act(async () => { await new Promise((r) => setTimeout(r, 20)); });

  // Step 2: match Cat (idx 0 + idx 2) -> 4 flips
  await act(async () => { getReactProps(getCardButtons()[0]).onClick(); });
  await act(async () => { getReactProps(getCardButtons()[2]).onClick(); });

  // Step 3: match Dog (idx 1 + idx 3) -> 6 flips
  await act(async () => { getReactProps(getCardButtons()[1]).onClick(); });
  await act(async () => { getReactProps(getCardButtons()[3]).onClick(); });

  // Step 4: match Car (idx 4 + idx 5) -> 8 flips total!
  await act(async () => { getReactProps(getCardButtons()[4]).onClick(); });
  await act(async () => { getReactProps(getCardButtons()[5]).onClick(); });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.progress.length, 4);
  assert.equal(calls.complete.length, 1);
  const compPayload = calls.complete[0].payload;
  // Total flips MUST equal 8 (race would have reported 7 -> 0.86 instead of 6/8 = 0.75!)
  assert.equal(compPayload.activity_metrics.total_flips, 8);
  assert.equal(compPayload.activity_metrics.matched_pairs, 3);
  assert.equal(compPayload.activity_metrics.incorrect_matches, 1);
  assert.equal(compPayload.items_correct, 3);
  assert.equal(compPayload.items_incorrect, 1);
  assert.equal(compPayload.accuracy, 0.75);
  assert.ok(container.textContent.includes('Great Practice!'));

  // Exit after completion -> zero abandon calls
  const myActivitiesBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('My Activities'))[0];
  await act(async () => {
    await getReactProps(myActivitiesBtn).onClick({});
  });
  assert.equal(calls.end.length, 0);
  assert.equal(backCalled, 1);
});

test('MemoryCardsActivity: records ABANDONED on Back exit mid-game', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCalled = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => { backCalled += 1; },
        assignmentId: 'assign_mem_2',
        sessionApi: mockApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back'))[0];
  await act(async () => {
    await getReactProps(backBtn).onClick({});
  });
  assert.equal(calls.end.length, 1);
  assert.equal(calls.end[0].payload.outcome, 'ABANDONED');
  assert.equal(backCalled, 1);
});
