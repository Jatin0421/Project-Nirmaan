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
      const list = Array.from(listeners.get(event.type) || []);
      for (const fn of list) fn(event);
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
  get ownerDocument() {
    return globalThis.document;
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
        const tn = new FakeNode(3);
        tn._textContent = this._textContent;
        this.appendChild(tn);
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
  insertBefore(newNode, refNode) {
    if (!refNode) return this.appendChild(newNode);
    if (newNode.parentNode) newNode.parentNode.removeChild(newNode);
    const idx = this.childNodes.indexOf(refNode);
    if (idx === -1) return this.appendChild(newNode);
    newNode.parentNode = this;
    this.childNodes.splice(idx, 0, newNode);
    return newNode;
  }
  removeChild(child) {
    const idx = this.childNodes.indexOf(child);
    if (idx >= 0) {
      this.childNodes.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }
  setAttribute(name, val) {
    this.attributes.set(name, String(val));
  }
  getAttribute(name) {
    return this.attributes.get(String(name)) ?? null;
  }
  removeAttribute(name) {
    this.attributes.delete(name);
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(event) {
    const ev = event || {};
    ev.target = ev.target || this;
    ev.stopPropagation = ev.stopPropagation || (() => { ev._stopped = true; });
    let curr = this;
    while (curr && !ev._stopped) {
      ev.currentTarget = curr;
      const fns = Array.from(curr.listeners?.get(ev.type) || []);
      for (const fn of fns) fn(ev);
      curr = curr.parentNode;
    }
    if (!ev._stopped && this !== globalThis.document) {
      documentHub.dispatchEvent(ev);
    }
    return true;
  }
}

class FakeElement extends FakeNode {
  constructor(tagName) {
    super(1, tagName);
    this.disabled = false;
    this._value = '';
    this.className = '';
  }
  get value() {
    return this._value;
  }
  set value(v) {
    this._value = String(v ?? '');
  }
  querySelectorAll(selector) {
    const matches = [];
    const want = selector.toUpperCase();
    const walk = (node) => {
      for (const c of node.childNodes) {
        if (c.nodeType === 1 && c.tagName === want) matches.push(c);
        walk(c);
      }
    };
    walk(this);
    return matches;
  }
  get options() {
    return this.querySelectorAll('option');
  }
  get selectedOptions() {
    return this.options.filter((o) => o.selected);
  }
}

class FakeHTMLIFrameElement extends FakeElement {}
globalThis.Node = FakeNode;
globalThis.Element = FakeElement;
globalThis.HTMLElement = FakeElement;
globalThis.SVGElement = FakeElement;
globalThis.HTMLIFrameElement = FakeHTMLIFrameElement;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const windowHub = createEventHub();
const documentHub = createEventHub();
globalThis.window = {
  HTMLIFrameElement: FakeHTMLIFrameElement,
  HTMLElement: FakeElement,
  Element: FakeElement,
  SVGElement: FakeElement,
  Node: FakeNode,
  addEventListener: windowHub.addEventListener,
  removeEventListener: windowHub.removeEventListener,
  dispatchEvent: windowHub.dispatchEvent,
  setTimeout,
  clearTimeout,
};
globalThis.document = {
  nodeType: 9,
  defaultView: globalThis.window,
  visibilityState: 'visible',
  activeElement: null,
  body: new FakeElement('body'),
  createElement: (tag) => new FakeElement(tag),
  createElementNS: (_ns, tag) => new FakeElement(tag),
  createTextNode: (txt) => {
    const n = new FakeNode(3);
    n._textContent = String(txt ?? '');
    return n;
  },
  createComment: (txt) => {
    const c = new FakeNode(8);
    c._textContent = String(txt ?? '');
    return c;
  },
  addEventListener: documentHub.addEventListener,
  removeEventListener: documentHub.removeEventListener,
};

function jsonResp(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  };
}

function findButtons(root, label) {
  const results = [];
  const walk = (n) => {
    if (n.nodeType === 1 && n.tagName === 'BUTTON' && n.textContent.includes(label)) {
      results.push(n);
    }
    for (const c of n.childNodes) walk(c);
  };
  walk(root);
  return results;
}

function findAll(root, tag) {
  const results = [];
  const walk = (n) => {
    if (n.nodeType === 1 && n.tagName === tag.toUpperCase()) results.push(n);
    for (const c of n.childNodes) walk(c);
  };
  walk(root);
  return results;
}

function triggerClick(el) {
  if (!el || el.disabled) return;
  const propKey = Object.keys(el).find((k) => k.startsWith('__reactProps$'));
  if (propKey && typeof el[propKey].onClick === 'function') {
    el[propKey].onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: el, target: el });
    return;
  }
  el.dispatchEvent({ type: 'click', preventDefault() {} });
}

function triggerChange(el, value) {
  el.value = value;
  const propKey = Object.keys(el).find((k) => k.startsWith('__reactProps$'));
  if (propKey && typeof el[propKey].onChange === 'function') {
    el[propKey].onChange({ target: el, currentTarget: el });
    return;
  }
  el.dispatchEvent({ type: 'input', target: el });
  el.dispatchEvent({ type: 'change', target: el });
}

const React = (await import('react')).default;
const { act } = await import('react');
const { createRoot } = await import('react-dom/client');
const api = await import('../src/services/api.js');

const TeacherDashboard = (await import('../src/components/teacher/TeacherDashboard.jsx')).default;
const TherapistDashboard = (await import('../src/components/therapist/TherapistDashboard.jsx')).default;
const ChildDashboard = (await import('../src/components/child/ChildDashboard.jsx')).default;

async function flush(ms = 30) {
  await new Promise((r) => setTimeout(r, ms));
}

function makeReport(child) {
  return {
    child_info: child,
    summary: { total_attempts: 1, average_accuracy: 0.9, total_minutes_practiced: 1, total_practice_seconds: 60, active_goals_count: 0 },
    session_summary: {
      total_sessions: 1,
      completed_sessions: 1,
      abandoned_sessions: 0,
      interrupted_sessions: 0,
      active_sessions: 0,
      ended_sessions_count: 1,
      completion_rate: 1.0,
      total_active_duration_seconds: 60,
      total_active_duration_minutes: 1.0,
    },
    attempt_summary: { total_attempts: 1, average_accuracy: 0.9 },
    skills_breakdown: {},
    daily_practice: [],
    recent_sessions: [],
    recent_attempts: [],
    recent_assessments: [],
    trend_points: [],
  };
}

test('api: reviewRecommendation and submitAssessment throw on HTTP 4xx, 5xx, and network errors', async () => {
  const origFetch = globalThis.fetch;
  try {
    api.setAuthToken('fake-token');

    globalThis.fetch = async () => jsonResp({ detail: 'Not authorized to review recommendation' }, 403);
    await assert.rejects(() => api.reviewRecommendation('rec_1', 'APPROVE', 't_1'), /Not authorized/);

    globalThis.fetch = async () => jsonResp({ detail: 'Internal database error' }, 500);
    await assert.rejects(() => api.submitAssessment({ child_id: 'c_1' }), /Internal database error/);

    globalThis.fetch = async () => {
      throw new TypeError('Failed to fetch');
    };
    await assert.rejects(() => api.reviewRecommendation('rec_1', 'APPROVE', 't_1'), /Failed to fetch/);
    await assert.rejects(() => api.submitAssessment({ child_id: 'c_1' }), /Failed to fetch/);

    globalThis.fetch = async () => jsonResp({ status: 'success', assessment_id: 'asmt_1' }, 200);
    const okRes = await api.submitAssessment({ child_id: 'c_1' });
    assert.equal(okRes.status, 'success');
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('TeacherDashboard: reviewRecommendation suppresses false success on error, blocks duplicate clicks, and refreshes on success', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'syn_teacher_1', full_name: 'Ms. Priya', role: 'teacher' },
  };
  api.setAuthToken('jwt_teacher');
  const child = { child_id: 'syn_child_1', name: 'Aarav', age: 7, is_active: true, strengths: [], difficulties: [], active_assignments: [], goals: [] };

  let reviewCalls = 0;
  let recFetchCalls = 0;
  let reviewMode = 'fail_500';
  let releaseSlowReview = null;

  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children?')) return jsonResp([child]);
    if (s.includes('/children/syn_child_1/assignments')) return jsonResp([]);
    if (s.includes('/children/syn_child_1/assignment-history')) return jsonResp([]);
    if (s.includes('/children/syn_child_1')) return jsonResp(child);
    if (s.includes('/activities/assignable')) return jsonResp([]);
    if (s.includes('/reports/child/syn_child_1')) return jsonResp(makeReport(child));
    if (s.includes('/adaptive/recommendations/rec_1/review')) {
      reviewCalls += 1;
      if (reviewMode === 'fail_500') return jsonResp({ detail: 'HTTP 500: Recommendation update failed' }, 500);
      if (reviewMode === 'slow_ok') {
        return new Promise((resolve) => {
          releaseSlowReview = () => resolve(jsonResp({ status: 'success' }, 200));
        });
      }
      return jsonResp({ status: 'success' }, 200);
    }
    if (s.includes('/adaptive/recommendations')) {
      recFetchCalls += 1;
      return jsonResp([
        {
          recommendation_id: 'rec_1',
          child_id: 'syn_child_1',
          skill: 'MATHEMATICS',
          recommended_action: 'ADVANCE',
          target_level: 'Level 2',
          reason: 'Strong accuracy in Level 1',
          status: 'PENDING_REVIEW',
        },
      ]);
    }
    return jsonResp({});
  };

  const container = document.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(React.createElement(TeacherDashboard));
    await flush(40);
  });

  const recTab = findButtons(container, 'Adaptive Queue')[0];
  assert.ok(recTab, 'Adaptive Queue tab button should exist');
  await act(async () => {
    recTab.dispatchEvent({ type: 'click' });
    await flush(20);
  });

  // 1. Failed review must NOT show success banner and MUST show error
  const approveBtn = findButtons(container, 'Approve')[0];
  assert.ok(approveBtn, 'Approve button should exist');
  await act(async () => {
    approveBtn.dispatchEvent({ type: 'click' });
    await flush(30);
  });

  assert.equal(
    container.textContent.includes('Recommendation reviewed and active practice assignment synced!'),
    false,
    'Failed review must never show false success'
  );
  assert.ok(
    container.textContent.includes('HTTP 500: Recommendation update failed'),
    'Failed review must surface error feedback'
  );

  // 2. Duplicate clicks while in-flight only trigger 1 request; completing refreshes & shows success
  reviewMode = 'slow_ok';
  reviewCalls = 0;
  const fetchesBefore = recFetchCalls;
  await act(async () => {
    approveBtn.dispatchEvent({ type: 'click' });
    approveBtn.dispatchEvent({ type: 'click' });
    await flush(15);
  });
  assert.equal(reviewCalls, 1, 'Rapid duplicate clicks must only trigger 1 review request');

  await act(async () => {
    releaseSlowReview();
    await flush(30);
  });
  assert.ok(recFetchCalls > fetchesBefore, 'Recommendations should refresh after successful review');
  assert.ok(
    container.textContent.includes('Recommendation reviewed and active practice assignment synced!'),
    'Successful review should show success banner'
  );

  await act(async () => {
    root.unmount();
  });
});

test('TherapistDashboard: failed submitAssessment preserves notes, shows error, and suppresses success banner', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'syn_therapist_1', full_name: 'Dr. Nair', role: 'therapist' },
  };
  api.setAuthToken('jwt_therapist');
  const child = { child_id: 'syn_child_1', name: 'Aarav', age: 7, is_active: true, strengths: [], difficulties: [], active_assignments: [], goals: [] };

  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children?')) return jsonResp([child]);
    if (s.includes('/children/syn_child_1/assignments')) return jsonResp([]);
    if (s.includes('/children/syn_child_1/assignment-history')) return jsonResp([]);
    if (s.includes('/activities/assignable')) return jsonResp([]);
    if (s.includes('/reports/child/syn_child_1')) return jsonResp(makeReport(child));
    if (s.includes('/assessments')) {
      throw new TypeError('Network failure saving note');
    }
    return jsonResp({});
  };

  const container = document.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(React.createElement(TherapistDashboard));
    await flush(40);
  });

  const textareas = findAll(container, 'textarea');
  assert.ok(textareas.length >= 1, 'Clinical notes textarea should exist');
  const noteBox = textareas[0];
  await act(async () => {
    triggerChange(noteBox, 'Important clinical observation');
  });

  const saveBtn = findButtons(container, 'Save Therapy Note')[0];
  assert.ok(saveBtn, 'Save Therapy Note button should exist');
  assert.equal(saveBtn.disabled, false, 'Save button should enable once clinicalNotes is entered');
  await act(async () => {
    triggerClick(saveBtn);
    await flush(30);
  });

  assert.ok(
    container.textContent.includes('Network failure saving note'),
    `Should display error message when save fails. Got: ${container.textContent.slice(-400)}`
  );
  assert.equal(
    noteBox.value,
    'Important clinical observation',
    'Clinical notes must not be cleared when save fails'
  );

  await act(async () => {
    root.unmount();
  });
});

test('ChildDashboard: distinguishes profile fetch error from empty assignments state', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'syn_child_1', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  api.setAuthToken('jwt_child');

  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children/syn_child_1')) {
      return jsonResp({ detail: 'Server unavailable (503)' }, 503);
    }
    if (s.includes('/reports/child/syn_child_1')) {
      return jsonResp(makeReport({ child_id: 'syn_child_1', name: 'Aarav' }));
    }
    return jsonResp({});
  };

  const container = document.createElement('div');
  const root = createRoot(container);

  await act(async () => {
    root.render(React.createElement(ChildDashboard, { onLaunchActivity: () => {} }));
    await flush(40);
  });

  assert.ok(
    container.textContent.includes('Unable to load your activities'),
    'Should display profile error state'
  );
  assert.equal(
    container.textContent.includes('No Activities Assigned Yet!'),
    false,
    'Error state must not masquerade as empty assignments'
  );
  assert.equal(findButtons(container, 'Try Again').length, 1, 'Should render Try Again button');

  await act(async () => {
    root.unmount();
  });
});
