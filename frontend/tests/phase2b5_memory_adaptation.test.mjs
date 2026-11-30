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
        t.ownerDocument = this.ownerDocument;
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
    child.ownerDocument = this.ownerDocument;
    this.childNodes.push(child);
    return child;
  }
  insertBefore(newChild, refChild) {
    if (!refChild) return this.appendChild(newChild);
    if (newChild.parentNode) newChild.parentNode.removeChild(newChild);
    const idx = this.childNodes.indexOf(refChild);
    if (idx < 0) return this.appendChild(newChild);
    newChild.parentNode = this;
    newChild.ownerDocument = this.ownerDocument;
    this.childNodes.splice(idx, 0, newChild);
    return newChild;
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
    return this.attributes.get(k) || null;
  }
  removeAttribute(k) {
    this.attributes.delete(k);
  }
  hasAttribute(k) {
    return this.attributes.has(k);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(event) {
    event.target = this;
    event.currentTarget = this;
    for (const fn of Array.from(this.listeners.get(event.type) || [])) fn(event);
    if (event.bubbles && this.parentNode) {
      this.parentNode.dispatchEvent(event);
    }
    return true;
  }
}

class FakeHTMLIFrameElement extends FakeNode {
  constructor() {
    super(1, 'IFRAME');
    this.contentWindow = {
      location: { href: 'about:blank' },
      postMessage: () => {},
    };
  }
}

function setupDom() {
  const windowHub = createEventHub();
  const documentHub = createEventHub();

  const fakeDocument = new FakeNode(9);
  fakeDocument.ownerDocument = fakeDocument;
  fakeDocument.documentElement = new FakeNode(1, 'HTML');
  fakeDocument.documentElement.ownerDocument = fakeDocument;
  fakeDocument.body = new FakeNode(1, 'BODY');
  fakeDocument.body.ownerDocument = fakeDocument;
  fakeDocument.head = new FakeNode(1, 'HEAD');
  fakeDocument.head.ownerDocument = fakeDocument;
  fakeDocument.documentElement.appendChild(fakeDocument.head);
  fakeDocument.documentElement.appendChild(fakeDocument.body);
  fakeDocument.appendChild(fakeDocument.documentElement);

  fakeDocument.createElement = (tag) => {
    const upper = tag.toUpperCase();
    let n;
    if (upper === 'IFRAME') {
      n = new FakeHTMLIFrameElement();
    } else {
      n = new FakeNode(1, tag);
    }
    n.ownerDocument = fakeDocument;
    return n;
  };
  fakeDocument.createElementNS = (ns, tag) => fakeDocument.createElement(tag);
  fakeDocument.createTextNode = (text) => {
    const t = new FakeNode(3);
    t._textContent = String(text ?? '');
    t.ownerDocument = fakeDocument;
    return t;
  };
  fakeDocument.createComment = () => {
    const c = new FakeNode(8);
    c.ownerDocument = fakeDocument;
    return c;
  };
  fakeDocument.addEventListener = documentHub.addEventListener;
  fakeDocument.removeEventListener = documentHub.removeEventListener;
  fakeDocument.dispatchEvent = documentHub.dispatchEvent;
  fakeDocument.createEvent = () => ({
    initEvent(type, bubbles) {
      this.type = type;
      this.bubbles = bubbles;
    },
  });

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
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    setInterval: globalThis.setInterval,
    clearInterval: globalThis.clearInterval,
    requestAnimationFrame: (cb) => setTimeout(cb, 16),
    cancelAnimationFrame: (id) => clearTimeout(id),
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
  globalThis.requestAnimationFrame = fakeWindow.requestAnimationFrame;
  globalThis.cancelAnimationFrame = fakeWindow.cancelAnimationFrame;
  globalThis.sessionStorage = {
    _data: new Map(),
    getItem(k) { return this._data.get(k) || null; },
    setItem(k, v) { this._data.set(k, String(v)); },
    removeItem(k) { this._data.delete(k); },
    clear() { this._data.clear(); },
  };

  return { fakeDocument, fakeWindow };
}

const { fakeDocument } = setupDom();
const React = (await import('react')).default;
const { act } = await import('react');
const { createRoot } = await import('react-dom/client');

const MemoryCardsActivity = (await import('../src/activities/MemoryCardsActivity.jsx')).default;
const {
  CANONICAL_L1_MEMORY_CONTENT,
  normalizeMemoryContent,
  MemoryCardsGameplay,
} = await import('../src/activities/MemoryCardsActivity.jsx');

function createMockSessionApi() {
  const calls = {
    start: [],
    progress: [],
    heartbeat: [],
    complete: [],
    end: [],
  };
  return {
    calls,
    api: {
      async startActivitySession(payload) {
        calls.start.push(payload);
        return { session_id: `sess_mem_${Date.now()}` };
      },
      async updateActivitySessionProgress(sessionId, payload) {
        calls.progress.push({ sessionId, payload });
        return { ok: true };
      },
      async recordActivitySessionHeartbeat(sessionId, payload) {
        calls.heartbeat.push({ sessionId, payload });
        return { ok: true };
      },
      async completeActivitySession(sessionId, payload) {
        calls.complete.push({ sessionId, payload });
        return {
          status: 'success',
          session: {
            session_id: sessionId,
            status: 'COMPLETED',
            score: payload.score,
            accuracy: payload.accuracy,
            duration_seconds: 10,
          },
          attempt: {
            attempt_id: 'att_mem_123',
            score: payload.score,
            accuracy: payload.accuracy,
            time_spent_seconds: 10,
          },
        };
      },
      async endActivitySession(sessionId, payload) {
        calls.end.push({ sessionId, payload });
        return { ok: true };
      },
    },
  };
}

function findNodes(root, predicate) {
  const res = [];
  function walk(node) {
    if (!node) return;
    if (predicate(node)) res.push(node);
    for (const child of node.childNodes || []) walk(child);
  }
  walk(root);
  return res;
}

function getReactProps(node) {
  const key = Object.keys(node).find((k) => k.startsWith('__reactProps$'));
  return key ? node[key] : {};
}

// ============================================================================
// TESTS: PHASE 2B.5 MEMORY CARDS ADAPTATION
// ============================================================================

test('Phase 2B.5: Canonical Level 1 baseline parity (3 pairs: Cat, Dog, Car; 900ms mismatch delay)', () => {
  assert.equal(CANONICAL_L1_MEMORY_CONTENT.total_pairs, 3);
  assert.equal(CANONICAL_L1_MEMORY_CONTENT.ideal_flips_baseline, 6);
  assert.equal(CANONICAL_L1_MEMORY_CONTENT.mismatch_delay_ms, 900);
  assert.equal(CANONICAL_L1_MEMORY_CONTENT.cards.length, 6);

  const labels = CANONICAL_L1_MEMORY_CONTENT.cards.map((c) => c.label);
  assert.deepEqual(labels, ['Cat', 'Cat', 'Dog', 'Dog', 'Car', 'Car']);
  const emojis = CANONICAL_L1_MEMORY_CONTENT.cards.map((c) => c.emoji);
  assert.deepEqual(emojis, ['🐱', '🐱', '🐶', '🐶', '🚗', '🚗']);
});

test('Phase 2B.5: Content validation & normalization rejects invalid cards', () => {
  assert.equal(normalizeMemoryContent(null), null);
  assert.equal(normalizeMemoryContent({}), null);
  assert.equal(normalizeMemoryContent({ cards: [] }), null);
  assert.equal(normalizeMemoryContent({ cards: [{ id: 'c1' }] }), null); // odd number

  const valid = normalizeMemoryContent(CANONICAL_L1_MEMORY_CONTENT);
  assert.ok(valid);
  assert.equal(valid.total_pairs, 3);
  assert.equal(valid.ideal_flips_baseline, 6);
  assert.equal(valid.cards.length, 6);
  assert.equal(valid.cards[0].name, 'Cat');
  assert.equal(valid.cards[0].pairId, 'p1');
});

test('Phase 2B.5: Memory Cards Level 1 loads successfully via Content API mock', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  const { calls, api: mockApi } = createMockSessionApi();
  const mockContentApi = async (aid, lvl, sub) => {
    assert.equal(aid, 'mem_cards');
    assert.equal(lvl, 'Level 1');
    assert.equal(sub, null);
    return {
      activity_id: 'mem_cards',
      level: 'Level 1',
      sub_level: null,
      content: CANONICAL_L1_MEMORY_CONTENT,
    };
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        assignmentId: 'assign_mem_l1',
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'mem_cards');
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].steps_total, 3);

  const cardButtons = findNodes(container, (n) => n.getAttribute('data-testid') === 'memory-card');
  assert.equal(cardButtons.length, 6);
  assert.ok(container.textContent.includes('Card Matching'));
  assert.ok(container.textContent.includes('Matches: 0 / 3'));
});

test('Phase 2B.5: Content caching in sessionStorage prevents redundant network requests', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  let apiCallCount = 0;
  const mockContentApi = async () => {
    apiCallCount += 1;
    return {
      activity_id: 'mem_cards',
      level: 'Level 1',
      sub_level: null,
      content: CANONICAL_L1_MEMORY_CONTENT,
    };
  };

  const container1 = fakeDocument.createElement('div');
  const root1 = createRoot(container1);
  await act(async () => {
    root1.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 1',
        sessionApi: createMockSessionApi().api,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  assert.equal(apiCallCount, 1);
  await act(async () => { root1.unmount(); });

  // Second mount with failing API should use cached content without error
  const failingApi = async () => {
    throw new Error('Network error');
  };
  const container2 = fakeDocument.createElement('div');
  const root2 = createRoot(container2);
  await act(async () => {
    root2.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 1',
        sessionApi: createMockSessionApi().api,
        contentApi: failingApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  const cardButtons = findNodes(container2, (n) => n.getAttribute('data-testid') === 'memory-card');
  assert.equal(cardButtons.length, 6);
  await act(async () => { root2.unmount(); });
});

test('Phase 2B.5: Level 1 offline fallback to canonical baseline on network failure', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  const { calls, api: mockApi } = createMockSessionApi();
  const failingApi = async () => {
    const err = new Error('Failed to fetch');
    err.status = 0;
    throw err;
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: failingApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

  // Falls back to canonical L1 content and starts session cleanly
  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  const cardButtons = findNodes(container, (n) => n.getAttribute('data-testid') === 'memory-card');
  assert.equal(cardButtons.length, 6);
});

test('Phase 2B.5: Strict Level 2 offline blocking without falling back to Level 1', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  const { calls, api: mockApi } = createMockSessionApi();
  const failingApi = async () => {
    const err = new Error('Network failure');
    err.status = 0;
    throw err;
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: failingApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

  // Zero sessions started!
  assert.equal(calls.start.length, 0);
  assert.ok(container.textContent.includes('Content Unavailable'));
  assert.ok(container.textContent.includes('Back to Dashboard'));
});

test('Phase 2B.5: Strict unsupported Level 1 Sub-level A blocking (HTTP 404)', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  const { calls, api: mockApi } = createMockSessionApi();
  const unsupportedApi = async () => {
    const err = new Error('Unsupported difficulty configuration');
    err.status = 404;
    throw err;
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        sessionApi: mockApi,
        contentApi: unsupportedApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

  assert.equal(calls.start.length, 0);
  assert.ok(container.textContent.includes('Content Unavailable'));
  assert.ok(container.textContent.includes('This difficulty level is not currently available.'));
});

test('Phase 2B.5: Strict unsupported Level 3 blocking (HTTP 404)', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  const { calls, api: mockApi } = createMockSessionApi();
  const unsupportedApi = async () => {
    const err = new Error('Unsupported difficulty configuration');
    err.status = 404;
    throw err;
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 3',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: unsupportedApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

  assert.equal(calls.start.length, 0);
  assert.ok(container.textContent.includes('Content Unavailable'));
});

test('Phase 2B.5: Full gameplay completion (6 flips = 100% accuracy, ideal baseline)', async (t) => {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const orderedDeck = [
    { id: 'c1', pairId: 'p1', emoji: '🐱', name: 'Cat' },
    { id: 'c2', pairId: 'p1', emoji: '🐱', name: 'Cat' },
    { id: 'c3', pairId: 'p2', emoji: '🐶', name: 'Dog' },
    { id: 'c4', pairId: 'p2', emoji: '🐶', name: 'Dog' },
    { id: 'c5', pairId: 'p3', emoji: '🚗', name: 'Car' },
    { id: 'c6', pairId: 'p3', emoji: '🚗', name: 'Car' },
  ];

  const { calls, api: mockApi } = createMockSessionApi();
  let backCount = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => { backCount += 1; },
        level: 'Level 1',
        subLevel: null,
        assignmentId: 'assign_mem_perf',
        sessionApi: mockApi,
        initialCards: orderedDeck,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  const getCards = () =>
    findNodes(container, (n) => n.getAttribute('data-testid') === 'memory-card');

  // Pair 1: Cat (idx 0 + idx 1)
  await act(async () => { getReactProps(getCards()[0]).onClick(); });
  await act(async () => { getReactProps(getCards()[1]).onClick(); });

  // Pair 2: Dog (idx 2 + idx 3)
  await act(async () => { getReactProps(getCards()[2]).onClick(); });
  await act(async () => { getReactProps(getCards()[3]).onClick(); });

  // Pair 3: Car (idx 4 + idx 5) -> 6 flips total
  await act(async () => { getReactProps(getCards()[4]).onClick(); });
  await act(async () => { getReactProps(getCards()[5]).onClick(); });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.complete.length, 1);
  const payload = calls.complete[0].payload;
  assert.equal(payload.activity_metrics.total_flips, 6);
  assert.equal(payload.activity_metrics.matched_pairs, 3);
  assert.equal(payload.activity_metrics.incorrect_matches, 0);
  assert.equal(payload.accuracy, 1.0);
  assert.equal(payload.score, 100);
  assert.deepEqual(payload.error_patterns, []);
  assert.ok(container.textContent.includes('Outstanding Work!'));

  // Click My Activities
  const myActivitiesBtn = findNodes(
    container,
    (n) => n.tagName === 'BUTTON' && n.textContent.includes('My Activities')
  )[0];
  await act(async () => {
    await getReactProps(myActivitiesBtn).onClick({});
  });
  assert.equal(backCount, 1);
  assert.equal(calls.end.length, 0); // No abandon on normal exit
});

test('Phase 2B.5: Error pattern EXTRA_MEMORY_RECALL_ATTEMPTS reported when flips > 12', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const orderedDeck = [
    { id: 'c1', pairId: 'p1', emoji: '🐱', name: 'Cat' },
    { id: 'c2', pairId: 'p1', emoji: '🐱', name: 'Cat' },
    { id: 'c3', pairId: 'p2', emoji: '🐶', name: 'Dog' },
    { id: 'c4', pairId: 'p2', emoji: '🐶', name: 'Dog' },
    { id: 'c5', pairId: 'p3', emoji: '🚗', name: 'Car' },
    { id: 'c6', pairId: 'p3', emoji: '🚗', name: 'Car' },
  ];

  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 1',
        sessionApi: mockApi,
        initialCards: orderedDeck,
        mismatchDelayMs: 5,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  const getCards = () =>
    findNodes(container, (n) => n.getAttribute('data-testid') === 'memory-card');

  // Trigger 4 intentional mismatches (8 flips) between Cat (0) and Dog (2)
  for (let m = 0; m < 4; m++) {
    await act(async () => { getReactProps(getCards()[0]).onClick(); });
    await act(async () => { getReactProps(getCards()[2]).onClick(); });
    await act(async () => { await new Promise((r) => setTimeout(r, 10)); });
  }

  // Now match the 3 pairs (6 flips) -> total flips = 8 + 6 = 14 flips (> 12)
  await act(async () => { getReactProps(getCards()[0]).onClick(); });
  await act(async () => { getReactProps(getCards()[1]).onClick(); });
  await act(async () => { getReactProps(getCards()[2]).onClick(); });
  await act(async () => { getReactProps(getCards()[3]).onClick(); });
  await act(async () => { getReactProps(getCards()[4]).onClick(); });
  await act(async () => { getReactProps(getCards()[5]).onClick(); });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.complete.length, 1);
  const payload = calls.complete[0].payload;
  assert.equal(payload.activity_metrics.total_flips, 14);
  assert.deepEqual(payload.error_patterns, ['EXTRA_MEMORY_RECALL_ATTEMPTS']);
});

test('Phase 2B.5: Clean Back exit records ABANDONED session telemetry', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };

  const { calls, api: mockApi } = createMockSessionApi();
  let backCount = 0;
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => { backCount += 1; },
        assignmentId: 'assign_mem_abandon',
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
  assert.equal(backCount, 1);
});

test('Phase 2B.5: Zero sessions started when Content API returns error for unsupported configuration', async (t) => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_mem_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();

  const { calls, api: mockApi } = createMockSessionApi();
  const mockFailingApi = async () => {
    const err = new Error('Not found');
    err.status = 404;
    throw err;
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  t.after(async () => {
    await act(async () => { root.unmount(); });
  });

  await act(async () => {
    root.render(
      React.createElement(MemoryCardsActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: 'A',
        sessionApi: mockApi,
        contentApi: mockFailingApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });

  assert.equal(calls.start.length, 0);
  assert.equal(calls.progress.length, 0);
  assert.equal(calls.complete.length, 0);
  assert.ok(container.textContent.includes('Content Unavailable'));
});
