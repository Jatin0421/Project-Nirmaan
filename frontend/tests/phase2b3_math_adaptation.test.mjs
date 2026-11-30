import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./test_loader.mjs', import.meta.url);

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
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(event) {
    for (const fn of Array.from(this.listeners.get(event.type) || [])) fn(event);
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
  globalThis.sessionStorage = {
    _data: new Map(),
    getItem(k) { return this._data.get(k) || null; },
    setItem(k, v) { this._data.set(k, String(v)); },
    removeItem(k) { this._data.delete(k); },
    clear() { this._data.clear(); },
  };

  return { fakeDocument, fakeWindow };
}

function findNodes(node, predicate, out = []) {
  if (predicate(node)) out.push(node);
  for (const child of node.childNodes || []) findNodes(child, predicate, out);
  return out;
}

function getReactProps(fakeNode) {
  for (const k of Object.keys(fakeNode)) {
    if (k.startsWith('__reactProps$')) return fakeNode[k];
  }
  return {};
}

function createMockSessionApi() {
  const calls = { start: [], progress: [], heartbeat: [], complete: [], end: [] };
  let seq = 0;
  return {
    calls,
    api: {
      startActivitySession: async (payload) => {
        calls.start.push(payload);
        seq += 1;
        const sid = `sess_math_${seq}`;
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
        return {
          status: 'success',
          session: { session_id: sid, status: 'COMPLETED', accuracy: payload.accuracy, duration_seconds: 10 },
          attempt: { attempt_id: `att_${sid}`, accuracy: payload.accuracy, time_spent_seconds: 10 },
          recommendation: { recommended_action: 'MAINTAIN', target_level: 'Level 1', reason: 'Keep it up' },
        };
      },
      endActivitySession: async (sid, payload) => {
        calls.end.push({ sid, payload });
        return { status: 'success', session: { session_id: sid, status: payload.outcome } };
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

// Shared test setup
function setupTestContext() {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_aarav', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();
}

// ── 1. COUNTING LEVEL 1 BASELINE PARITY ──────────────────────────────────────
test('Phase 2B.3: Counting Level 1 baseline parity (Lions 3, Elephants 4, Giraffes 2, steps_total 3)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_counting',
    level: 'Level 1',
    sub_level: null,
    content: {
      items: [
        { target: 3, item: '🦁', name: 'lions', options: [2, 3, 4] },
        { target: 4, item: '🐘', name: 'elephants', options: [3, 4, 5] },
        { target: 2, item: '🦒', name: 'giraffes', options: [1, 2, 3] },
      ],
      touch_guidance: 'TAP_AUDIO_COUNT',
    },
  });

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        assignmentId: 'assign_cnt_l1',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].sub_level, null);
  assert.equal(calls.start[0].steps_total, 3);
  assert.ok(container.textContent.includes('lions'));
  assert.ok(container.textContent.includes('🦁'));

  await act(async () => { root.unmount(); });
});

// ── 2. COUNTING LEVEL 1-A RENDERING & SCAFFOLDING ────────────────────────────
test('Phase 2B.3: Counting Level 1-A rendering (Puppies 2, scaffold, steps_total 1)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_counting',
    level: 'Level 1',
    sub_level: 'A',
    content: {
      items: [
        { target: 2, item: '🐶', name: 'puppies', options: [1, 2], audio: 'Count the two puppies.', scaffold: 'Tap each puppy one by one.' },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_cnt_1a',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].sub_level, 'A');
  assert.equal(calls.start[0].steps_total, 1);
  assert.ok(container.textContent.includes('puppies'));
  assert.ok(container.textContent.includes('🐶'));
  assert.ok(container.textContent.includes('Tap each puppy one by one.'));

  await act(async () => { root.unmount(); });
});

// ── 3. COUNTING LEVEL 2 RENDERING ────────────────────────────────────────────
test('Phase 2B.3: Counting Level 2 rendering (Cars 6, Trains 7, steps_total 2)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_counting',
    level: 'Level 2',
    sub_level: null,
    content: {
      items: [
        { target: 6, item: '🚗', name: 'cars', options: [5, 6, 7], audio: 'Count the six cars.' },
        { target: 7, item: '🚂', name: 'trains', options: [6, 7, 8], audio: 'Count the seven trains.' },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        assignmentId: 'assign_cnt_l2',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 2');
  assert.equal(calls.start[0].sub_level, null);
  assert.equal(calls.start[0].steps_total, 2);
  assert.ok(container.textContent.includes('cars'));
  assert.ok(container.textContent.includes('🚗'));

  await act(async () => { root.unmount(); });
});

// ── 4. MONEY LEVEL 1 BASELINE PARITY ─────────────────────────────────────────
test('Phase 2B.3: Money Level 1 baseline parity (Apple, Pencil, Toy Bus 🚌, steps_total 3)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_money',
    level: 'Level 1',
    sub_level: null,
    content: {
      scenarios: [
        { item_name: 'Apple', emoji: '🍎', price: 5, given: 10, change_options: [3, 5, 2], correct_change: 5, currency: '₹' },
        { item_name: 'Pencil', emoji: '✏️', price: 2, given: 5, change_options: [2, 3, 4], correct_change: 3, currency: '₹' },
        { item_name: 'Toy Bus', emoji: '🚌', price: 10, given: 20, change_options: [5, 10, 15], correct_change: 10, currency: '₹' },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        assignmentId: 'assign_money_l1',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].sub_level, null);
  assert.equal(calls.start[0].steps_total, 3);
  assert.ok(container.textContent.includes('Apple'));
  assert.ok(container.textContent.includes('🍎'));
  assert.ok(container.textContent.includes('Price: ₹5'));

  await act(async () => { root.unmount(); });
});

// ── 5. MONEY LEVEL 1-A RENDERING & VISUAL HINT ───────────────────────────────
test('Phase 2B.3: Money Level 1-A rendering (Toffee 🍬, visual hint, steps_total 1)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_money',
    level: 'Level 1',
    sub_level: 'A',
    content: {
      scenarios: [
        { item_name: 'Toffee', emoji: '🍬', price: 1, given: 2, change_options: [1, 2], correct_change: 1, currency: '₹', visual_hint: '2 minus 1 leaves 1 coin.' },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_money_1a',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].sub_level, 'A');
  assert.equal(calls.start[0].steps_total, 1);
  assert.ok(container.textContent.includes('Toffee'));
  assert.ok(container.textContent.includes('🍬'));
  assert.ok(container.textContent.includes('2 minus 1 leaves 1 coin.'));

  await act(async () => { root.unmount(); });
});

// ── 6. MONEY LEVEL 2 RENDERING ───────────────────────────────────────────────
test('Phase 2B.3: Money Level 2 rendering (Book 📖, Crayons 🖍️, steps_total 2)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_money',
    level: 'Level 2',
    sub_level: null,
    content: {
      scenarios: [
        { item_name: 'Book', emoji: '📖', price: 15, given: 20, change_options: [3, 5, 7], correct_change: 5, currency: '₹' },
        { item_name: 'Crayons', emoji: '🖍️', price: 25, given: 50, change_options: [15, 25, 30], correct_change: 25, currency: '₹' },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        assignmentId: 'assign_money_l2',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 2');
  assert.equal(calls.start[0].sub_level, null);
  assert.equal(calls.start[0].steps_total, 2);
  assert.ok(container.textContent.includes('Book'));
  assert.ok(container.textContent.includes('📖'));
  assert.ok(container.textContent.includes('Price: ₹15'));

  await act(async () => { root.unmount(); });
});

// ── 7. CORRECT ANSWER EVALUATION ─────────────────────────────────────────────
test('Phase 2B.3: Correct answer evaluation advances score and accuracy', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_counting',
    level: 'Level 1',
    sub_level: 'A',
    content: {
      items: [
        { target: 2, item: '🐶', name: 'puppies', options: [1, 2] },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  const btn2 = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.trim() === '2')[0];
  await act(async () => {
    getReactProps(btn2).onClick({});
    await new Promise((r) => setTimeout(r, 20));
  });

  assert.equal(calls.complete.length, 1);
  assert.equal(calls.complete[0].payload.score, 1);
  assert.equal(calls.complete[0].payload.accuracy, 1);
  assert.equal(calls.complete[0].payload.items_correct, 1);
  assert.equal(calls.complete[0].payload.items_incorrect, 0);

  await act(async () => { root.unmount(); });
});

// ── 8. INCORRECT ANSWER FEEDBACK & ERROR PATTERNS ────────────────────────────
test('Phase 2B.3: Incorrect answer reports COUNTING_TARGET_MISMATCH and CHANGE_ARITHMETIC_ERROR', async () => {
  setupTestContext();

  // 1. Counting target mismatch
  {
    const { calls, api: mockApi } = createMockSessionApi();
    const container = fakeDocument.createElement('div');
    const root = createRoot(container);

    const mockContentApi = async () => ({
      activity_id: 'math_counting',
      level: 'Level 1',
      sub_level: 'A',
      content: {
        items: [
          { target: 2, item: '🐶', name: 'puppies', options: [1, 2] },
        ],
      },
    });

    await act(async () => {
      root.render(
        React.createElement(CountingActivity, {
          onBack: () => {},
          level: 'Level 1',
          subLevel: 'A',
          sessionApi: mockApi,
          contentApi: mockContentApi,
          transitionDelayMs: 5,
        })
      );
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

    // Select wrong counting option: 1 (target is 2)
    const wrongOptBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.trim() === '1')[0];
    await act(async () => {
      getReactProps(wrongOptBtn).onClick({});
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(calls.complete.length, 1);
    assert.equal(calls.complete[0].payload.score, 0);
    assert.equal(calls.complete[0].payload.accuracy, 0);
    assert.equal(calls.complete[0].payload.items_incorrect, 1);
    assert.deepEqual(calls.complete[0].payload.error_patterns, ['COUNTING_TARGET_MISMATCH']);

    await act(async () => { root.unmount(); });
  }

  // 2. Money Change arithmetic error
  {
    const { calls, api: mockApi } = createMockSessionApi();
    const container = fakeDocument.createElement('div');
    const root = createRoot(container);

    const mockContentApi = async () => ({
      activity_id: 'math_money',
      level: 'Level 1',
      sub_level: 'A',
      content: {
        scenarios: [
          { item_name: 'Toffee', emoji: '🍬', price: 1, given: 2, change_options: [1, 2], correct_change: 1, currency: '₹' },
        ],
      },
    });

    await act(async () => {
      root.render(
        React.createElement(MoneyChangeActivity, {
          onBack: () => {},
          level: 'Level 1',
          subLevel: 'A',
          sessionApi: mockApi,
          contentApi: mockContentApi,
          transitionDelayMs: 5,
        })
      );
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

    // Select wrong change option: ₹2
    const wrongBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('₹2'))[0];
    await act(async () => {
      getReactProps(wrongBtn).onClick({});
      await new Promise((r) => setTimeout(r, 20));
    });

    assert.equal(calls.complete.length, 1);
    assert.equal(calls.complete[0].payload.score, 0);
    assert.equal(calls.complete[0].payload.accuracy, 0);
    assert.equal(calls.complete[0].payload.items_incorrect, 1);
    assert.deepEqual(calls.complete[0].payload.error_patterns, ['CHANGE_ARITHMETIC_ERROR']);

    await act(async () => { root.unmount(); });
  }
});

// ── 9. LOADING STATES ────────────────────────────────────────────────────────
test('Phase 2B.3: Loading states render accessible status without starting sessions', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  // Content API promise that never resolves immediately
  const mockContentApi = () => new Promise(() => {});

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });

  assert.ok(container.textContent.includes('Loading activity content...'));
  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});

// ── 10. HTTP 404 HANDLING ────────────────────────────────────────────────────
test('Phase 2B.3: HTTP 404 unsupported content blocks launch and surfaces error', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    const err = new Error('Unsupported difficulty combination (404)');
    err.status = 404;
    throw err;
  };

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 3',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.ok(container.textContent.includes('Content Unavailable'));
  assert.ok(container.textContent.includes('Back to Dashboard'));
  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});

// ── 11. NETWORK FAILURE HANDLING ─────────────────────────────────────────────
test('Phase 2B.3: Network failure handling displays connection error notice', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new TypeError('Failed to fetch');
  };

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.ok(container.textContent.includes('Content Unavailable'));
  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});

// ── 12. LEVEL 1 OFFLINE FALLBACK ─────────────────────────────────────────────
test('Phase 2B.3: Level 1 offline fallback uses local baseline constants on failure', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  // Content API throws network error for Level 1 / null
  const mockContentApi = async () => {
    throw new TypeError('Network connection lost');
  };

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        assignmentId: 'assign_fallback_l1',
        sessionApi: mockApi,
        contentApi: mockContentApi,
        transitionDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  // Must cleanly start with 3 canonical items (Lions, Elephants, Giraffes)
  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].steps_total, 3);
  assert.ok(container.textContent.includes('lions'));

  await act(async () => { root.unmount(); });
});

// ── 13. LEVEL 1-A OFFLINE BLOCKING ───────────────────────────────────────────
test('Phase 2B.3: Level 1-A offline blocking when content unavailable', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Server unreachable (503)');
  };

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.ok(container.textContent.includes('Content Unavailable'));
  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});

// ── 14. LEVEL 2 OFFLINE BLOCKING ─────────────────────────────────────────────
test('Phase 2B.3: Level 2 offline blocking when content unavailable', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Server unreachable (503)');
  };

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.ok(container.textContent.includes('Content Unavailable'));
  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});

// ── 15. NO SESSION STARTS FOR UNSUPPORTED OR UNAVAILABLE CONTENT ─────────────
test('Phase 2B.3: No session starts for unsupported content combinations', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    const err = new Error('Not found');
    err.status = 404;
    throw err;
  };

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: 'B',
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});

// ── 16. DYNAMIC STEPS_TOTAL DERIVATION ────────────────────────────────────────
test('Phase 2B.3: steps_total matches loaded content length dynamically', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_money',
    level: 'Level 2',
    sub_level: null,
    content: {
      scenarios: [
        { item_name: 'Book', emoji: '📖', price: 15, given: 20, change_options: [3, 5, 7], correct_change: 5 },
        { item_name: 'Crayons', emoji: '🖍️', price: 25, given: 50, change_options: [15, 25, 30], correct_change: 25 },
      ],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(MoneyChangeActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start[0].steps_total, 2);
  assert.equal(calls.start[0].max_score, 2);

  await act(async () => { root.unmount(); });
});

// ── 17. ASSIGNMENT AND DIFFICULTY METADATA PRESERVATION ───────────────────────
test('Phase 2B.3: Preserves assignment_id, level, and sub_level accurately', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => ({
    activity_id: 'math_counting',
    level: 'Level 1',
    sub_level: 'A',
    content: {
      items: [{ target: 2, item: '🐶', name: 'puppies', options: [1, 2] }],
    },
  });

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        assignmentId: 'assign_custom_99',
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start[0].assignment_id, 'assign_custom_99');
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].sub_level, 'A');

  await act(async () => { root.unmount(); });
});

// ── 18. NO REGRESSION IN BACK EXIT AND RETRY FLOWS ───────────────────────────
test('Phase 2B.3: No regression in Back exit abandonment or Content Unavailable Back', async () => {
  setupTestContext();
  let backClicked = 0;
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    const err = new Error('Unavailable');
    err.status = 503;
    throw err;
  };

  await act(async () => {
    root.render(
      React.createElement(CountingActivity, {
        onBack: () => { backClicked += 1; },
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  const backBtn = findNodes(container, (n) => n.tagName === 'BUTTON' && n.textContent.includes('Back to Dashboard'))[0];
  assert.ok(backBtn);
  await act(async () => {
    getReactProps(backBtn).onClick({});
  });

  assert.equal(backClicked, 1);
  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});
