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
  insertBefore(child, ref) {
    if (!ref) return this.appendChild(child);
    if (child.parentNode) child.parentNode.removeChild(child);
    const idx = this.childNodes.indexOf(ref);
    child.parentNode = this;
    child.ownerDocument = this.ownerDocument;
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
  getBoundingClientRect() {
    return { top: 0, left: 0, width: 500, height: 500, right: 500, bottom: 500 };
  }
  getContext(type) {
    return {
      clearRect: () => {},
      fillRect: () => {},
      beginPath: () => {},
      arc: () => {},
      stroke: () => {},
      strokeRect: () => {},
      moveTo: () => {},
      lineTo: () => {},
      setLineDash: () => {},
      fillStyle: '#FFFFFF',
      strokeStyle: '#000000',
      lineWidth: 1,
      lineCap: 'round',
      lineJoin: 'round',
    };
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

const PhonicsActivity = (await import('../src/activities/PhonicsActivity.jsx')).default;
const TracingActivity = (await import('../src/activities/TracingActivity.jsx')).default;
const FishTappingActivity = (await import('../src/activities/FishTappingActivity.jsx')).default;

function createMockSessionApi() {
  const calls = { start: [], progress: [], heartbeat: [], complete: [], end: [] };
  let seq = 0;
  return {
    calls,
    api: {
      startActivitySession: async (payload) => {
        calls.start.push(payload);
        seq += 1;
        const sid = `sess_lit_vm_${seq}`;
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

function setupTestContext() {
  globalThis.__CONFETTI_CALLS__ = [];
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'child_aarav', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  globalThis.sessionStorage.clear();
}

// ── 1. PHONICS LEVEL 1 BASELINE PARITY ───────────────────────────────────────
test('Phase 2B.4: Phonics Level 1 canonical baseline parity (A, B, C)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async (activityId, level, subLevel) => {
    return {
      activity_id: 'lit_phonics',
      level: 'Level 1',
      sub_level: null,
      source: 'CATALOG_STATIC',
      content_version: '1.0.0',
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
    };
  };

  await act(async () => {
    root.render(
      React.createElement(PhonicsActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'lit_phonics');
  assert.equal(calls.start[0].steps_total, 3);
  assert.equal(calls.start[0].max_score, 3);

  assert.ok(container.textContent.includes('Letter A'));
  assert.ok(container.textContent.includes('Apple'));

  await act(async () => { root.unmount(); });
});

// ── 2. PHONICS LEVEL 2 PARITY (S, T) ─────────────────────────────────────────
test('Phase 2B.4: Phonics Level 2 parity (S, T) and dynamic steps_total = 2', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    return {
      activity_id: 'lit_phonics',
      level: 'Level 2',
      sub_level: null,
      source: 'CATALOG_STATIC',
      content_version: '1.0.0',
      content: {
        questions: [
          {
            letter: 'S',
            sound: 'sss',
            spoken_prompt: 'S makes the sound Sss. Which word begins with Sss?',
            correct_word: 'Sun',
            correct_emoji: '☀️',
            options: [
              { word: 'Sun', emoji: '☀️' },
              { word: 'Moon', emoji: '🌙' },
              { word: 'Star', emoji: '⭐' },
            ],
          },
          {
            letter: 'T',
            sound: 'tuh',
            spoken_prompt: 'T makes the sound Tuh. Which word begins with Tuh?',
            correct_word: 'Tree',
            correct_emoji: '🌳',
            options: [
              { word: 'Tree', emoji: '🌳' },
              { word: 'Bird', emoji: '🐦' },
              { word: 'Flower', emoji: '🌸' },
            ],
          },
        ],
      },
    };
  };

  await act(async () => {
    root.render(
      React.createElement(PhonicsActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'lit_phonics');
  assert.equal(calls.start[0].level, 'Level 2');
  assert.equal(calls.start[0].steps_total, 2);
  assert.equal(calls.start[0].max_score, 2);

  assert.ok(container.textContent.includes('Letter S'));
  assert.ok(container.textContent.includes('Sun'));

  await act(async () => { root.unmount(); });
});

// ── 3. PHONICS LEVEL 1 OFFLINE FALLBACK ─────────────────────────────────────
test('Phase 2B.4: Phonics Level 1 offline fallback to canonical baseline', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Network error (503)');
  };

  await act(async () => {
    root.render(
      React.createElement(PhonicsActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].steps_total, 3);
  assert.ok(container.textContent.includes('Letter A'));

  await act(async () => { root.unmount(); });
});

// ── 4. PHONICS LEVEL 2 OFFLINE BLOCKING ─────────────────────────────────────
test('Phase 2B.4: Phonics Level 2 offline blocking without falling back to Level 1', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Network error (503)');
  };

  await act(async () => {
    root.render(
      React.createElement(PhonicsActivity, {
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

// ── 5. PHONICS UNSUPPORTED DIFFICULTY BLOCKING ──────────────────────────────
test('Phase 2B.4: Phonics unsupported difficulty blocking (Level 3 or Sub-level A)', async () => {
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
      React.createElement(PhonicsActivity, {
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

// ── 6. TRACING LEVEL 1 CANONICAL BASELINE PARITY ────────────────────────────
test('Phase 2B.4: Tracing Level 1 canonical baseline parity (14px, 10px, 60%, Circle/Square/Letter A)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    return {
      activity_id: 'motor_trace',
      level: 'Level 1',
      sub_level: null,
      source: 'CATALOG_STATIC',
      content_version: '1.0.0',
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
    };
  };

  await act(async () => {
    root.render(
      React.createElement(TracingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'motor_trace');
  assert.equal(calls.start[0].steps_total, 1);
  assert.equal(calls.start[0].max_score, 100);

  assert.ok(container.textContent.includes('Circle Tracing'));
  assert.ok(container.textContent.includes('Templates:'));

  await act(async () => { root.unmount(); });
});

// ── 7. TRACING LEVEL 1 OFFLINE FALLBACK ─────────────────────────────────────
test('Phase 2B.4: Tracing Level 1 offline fallback to canonical config', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Network error (503)');
  };

  await act(async () => {
    root.render(
      React.createElement(TracingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].steps_total, 1);
  assert.ok(container.textContent.includes('Circle Tracing'));

  await act(async () => { root.unmount(); });
});

// ── 8. TRACING UNSUPPORTED DIFFICULTY BLOCKING ──────────────────────────────
test('Phase 2B.4: Tracing unsupported difficulty blocking (Level 2 or Sub-level A)', async () => {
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
      React.createElement(TracingActivity, {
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

// ── 9. FISH TAPPING LEVEL 1 CANONICAL BASELINE PARITY ───────────────────────
test('Phase 2B.4: Fish Tapping Level 1 baseline parity (speed 0.9, size 70, fish 3)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    return {
      activity_id: 'vm_fish_tap',
      level: 'Level 1',
      sub_level: null,
      source: 'CATALOG_STATIC',
      content_version: '1.0.0',
      content: {
        speed: 0.9,
        target_size: 70,
        fish_count: 3,
        distractor_count: 5,
        duration_seconds: 25,
        tick_interval_ms: 1000,
      },
    };
  };

  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].activity_id, 'vm_fish_tap');
  assert.equal(calls.start[0].steps_total, 25);
  assert.ok(container.textContent.includes('Fish Tapping'));
  assert.ok(container.textContent.includes('Tapped Fish:'));

  await act(async () => { root.unmount(); });
});

// ── 10. FISH TAPPING SUB-LEVEL A PARITY ─────────────────────────────────────
test('Phase 2B.4: Fish Tapping Sub-level A parity (speed 0.6, size 85, fish 3)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    return {
      activity_id: 'vm_fish_tap',
      level: 'Level 1',
      sub_level: 'A',
      source: 'CATALOG_STATIC',
      content_version: '1.0.0',
      content: {
        speed: 0.6,
        target_size: 85,
        fish_count: 3,
        distractor_count: 5,
        duration_seconds: 25,
        tick_interval_ms: 1000,
      },
    };
  };

  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: 'A',
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 1');
  assert.equal(calls.start[0].sub_level, 'A');
  assert.equal(calls.start[0].steps_total, 25);

  await act(async () => { root.unmount(); });
});

// ── 11. FISH TAPPING LEVEL 2 PARITY ─────────────────────────────────────────
test('Phase 2B.4: Fish Tapping Level 2 parity (speed 1.3, size 70, fish 4)', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    return {
      activity_id: 'vm_fish_tap',
      level: 'Level 2',
      sub_level: null,
      source: 'CATALOG_STATIC',
      content_version: '1.0.0',
      content: {
        speed: 1.3,
        target_size: 70,
        fish_count: 4,
        distractor_count: 5,
        duration_seconds: 25,
        tick_interval_ms: 1000,
      },
    };
  };

  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
        onBack: () => {},
        level: 'Level 2',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].level, 'Level 2');
  assert.equal(calls.start[0].steps_total, 25);

  await act(async () => { root.unmount(); });
});

// ── 12. FISH TAPPING LEVEL 1 OFFLINE FALLBACK ───────────────────────────────
test('Phase 2B.4: Fish Tapping Level 1 offline fallback to canonical config', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Network error (503)');
  };

  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
        onBack: () => {},
        level: 'Level 1',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 1);
  assert.equal(calls.start[0].steps_total, 25);
  assert.ok(container.textContent.includes('Fish Tapping'));

  await act(async () => { root.unmount(); });
});

// ── 13. FISH TAPPING SUB-LEVEL A AND LEVEL 2 OFFLINE BLOCKING ───────────────
test('Phase 2B.4: Fish Tapping Level 1-A and Level 2 offline blocking when uncached', async () => {
  setupTestContext();
  const { calls, api: mockApi } = createMockSessionApi();
  const container = fakeDocument.createElement('div');
  const root = createRoot(container);

  const mockContentApi = async () => {
    throw new Error('Network error (503)');
  };

  // Test Sub-level A
  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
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

  // Test Level 2
  await act(async () => {
    root.render(
      React.createElement(FishTappingActivity, {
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

// ── 14. NO SESSION STARTS BEFORE CONTENT VALIDATED ──────────────────────────
test('Phase 2B.4: Zero sessions started when content API fails or returns 404', async () => {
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
      React.createElement(FishTappingActivity, {
        onBack: () => {},
        level: 'Level 3',
        subLevel: null,
        sessionApi: mockApi,
        contentApi: mockContentApi,
      })
    );
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

  assert.equal(calls.start.length, 0);

  await act(async () => { root.unmount(); });
});
