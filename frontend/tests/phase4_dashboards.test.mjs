import { register } from 'node:module';
import assert from 'node:assert/strict';
import test from 'node:test';

register('./test_loader.mjs', import.meta.url);

// Lightweight DOM + browser globals for React 19 UI rendering tests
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
    this.attributes.set(String(k), String(v));
  }
  getAttribute(k) {
    return this.attributes.get(String(k)) ?? null;
  }
  removeAttribute(k) {
    this.attributes.delete(String(k));
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type).add(fn);
  }
  removeEventListener(type, fn) {
    this.listeners.get(type)?.delete(fn);
  }
  dispatchEvent(event) {
    const list = Array.from(this.listeners.get(event.type) || []);
    for (const fn of list) fn(event);
    return true;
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
    return this.querySelectorAll('option').filter((o) => o.selected);
  }
  focus() {}
  blur() {}
}

function setupFakeBrowser() {
  const windowHub = createEventHub();
  const docHub = createEventHub();
  class FakeHTMLIFrameElement extends FakeNode {}

  const fakeDocument = new FakeNode(9);
  fakeDocument.visibilityState = 'visible';
  fakeDocument.documentElement = new FakeNode(1, 'html');
  fakeDocument.documentElement.ownerDocument = fakeDocument;
  fakeDocument.body = new FakeNode(1, 'body');
  fakeDocument.body.ownerDocument = fakeDocument;
  fakeDocument.activeElement = fakeDocument.body;
  fakeDocument.createElement = (tag) => {
    const el = new FakeNode(1, tag);
    el.ownerDocument = fakeDocument;
    return el;
  };
  fakeDocument.createElementNS = (_ns, tag) => {
    const el = new FakeNode(1, tag);
    el.ownerDocument = fakeDocument;
    return el;
  };
  fakeDocument.createTextNode = (txt) => {
    const n = new FakeNode(3);
    n._textContent = String(txt ?? '');
    n.ownerDocument = fakeDocument;
    return n;
  };
  fakeDocument.createComment = (txt) => {
    const c = new FakeNode(8);
    c._textContent = String(txt ?? '');
    c.ownerDocument = fakeDocument;
    return c;
  };
  fakeDocument.addEventListener = docHub.addEventListener.bind(docHub);
  fakeDocument.removeEventListener = docHub.removeEventListener.bind(docHub);

  const fakeWindow = {
    document: fakeDocument,
    HTMLIFrameElement: FakeHTMLIFrameElement,
    HTMLElement: FakeNode,
    Element: FakeNode,
    SVGElement: FakeNode,
    Node: FakeNode,
    IS_REACT_ACT_ENVIRONMENT: true,
    location: { href: 'http://localhost:5173/dashboard', pathname: '/dashboard', search: '' },
    navigator: { sendBeacon: () => true },
    addEventListener: windowHub.addEventListener.bind(windowHub),
    removeEventListener: windowHub.removeEventListener.bind(windowHub),
    dispatchEvent: windowHub.dispatchEvent.bind(windowHub),
    setTimeout,
    clearTimeout,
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
  return { fakeWindow, fakeDocument };
}

const { fakeDocument } = setupFakeBrowser();
const React = (await import('react')).default;
const { act } = await import('react');
const { createRoot } = await import('react-dom/client');
const api = await import('../src/services/api.js');

const AdminDashboard = (await import('../src/components/admin/AdminDashboard.jsx')).default;
const TeacherDashboard = (await import('../src/components/teacher/TeacherDashboard.jsx')).default;
const TherapistDashboard = (await import('../src/components/therapist/TherapistDashboard.jsx')).default;
const ParentDashboard = (await import('../src/components/parent/ParentDashboard.jsx')).default;
const ChildDashboard = (await import('../src/components/child/ChildDashboard.jsx')).default;

function findButtons(root, textMatch) {
  return root.querySelectorAll('button').filter((b) =>
    typeof textMatch === 'string' ? b.textContent.includes(textMatch) : textMatch(b)
  );
}

function triggerClick(el) {
  const propKey = Object.keys(el).find((k) => k.startsWith('__reactProps$'));
  if (propKey && typeof el[propKey].onClick === 'function') {
    el[propKey].onClick({ preventDefault() {}, stopPropagation() {}, currentTarget: el, target: el });
  }
}

function triggerChange(el, value) {
  const propKey = Object.keys(el).find((k) => k.startsWith('__reactProps$'));
  if (propKey && typeof el[propKey].onChange === 'function') {
    el[propKey].onChange({ target: { value } });
  }
}

function jsonResp(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

async function flush() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 35));
  });
}

// =========================================================================
// 1. ADMIN DASHBOARD TESTS
// =========================================================================
test('AdminDashboard renders centralized overview metrics, applies filters, and surfaces errors safely', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'adm_1', full_name: 'Admin Priya', role: 'admin' },
  };
  api.setAuthToken('jwt_admin');

  const requestedUrls = [];
  globalThis.fetch = async (url) => {
    requestedUrls.push(String(url));
    if (String(url).includes('/reports/admin/overview')) {
      if (String(url).includes('status=ABANDONED')) {
        return jsonResp({
          filters: { status: 'ABANDONED' },
          learner_counts: {
            total_registered_learners: 4,
            active_learners: 3,
            inactive_learners: 1,
            learners_with_recorded_activity: 1,
          },
          session_summary: {
            total_sessions: 1,
            completed_sessions: 0,
            abandoned_sessions: 1,
            interrupted_sessions: 0,
            active_sessions: 0,
            ended_sessions_count: 1,
            completion_rate: 0,
            total_active_duration_seconds: 22,
            total_active_duration_minutes: 0.4,
          },
          attempt_summary: { total_attempts: 0, average_accuracy: null },
          activity_usage: [],
          daily_activity: [],
          recent_platform_activity: [
            {
              session_id: 's_ab_1',
              child_id: 'ch_1',
              learner_name: 'Riya',
              activity_id: 'math_counting',
              level: 'Level 1',
              status: 'ABANDONED',
              accuracy: null,
              duration_seconds: 22,
              started_at: 1794400000,
            },
          ],
          learner_options: [{ child_id: 'ch_1', name: 'Riya', is_active: true }],
        });
      }
      return jsonResp({
        filters: {},
        learner_counts: {
          total_registered_learners: 4,
          active_learners: 3,
          inactive_learners: 1,
          learners_with_recorded_activity: 2,
        },
        session_summary: {
          total_sessions: 7,
          completed_sessions: 5,
          abandoned_sessions: 1,
          interrupted_sessions: 1,
          active_sessions: 0,
          ended_sessions_count: 7,
          completion_rate: 0.7143,
          total_active_duration_seconds: 540,
          total_active_duration_minutes: 9.0,
        },
        attempt_summary: { total_attempts: 5, average_accuracy: 0.84 },
        activity_usage: [
          {
            activity_id: 'math_counting',
            activity_label: 'Count Friendly Animals',
            completed_sessions: 5,
            abandoned_sessions: 1,
            interrupted_sessions: 1,
            average_accuracy: 0.84,
            total_active_duration_seconds: 540,
            distinct_learners_count: 2,
          },
        ],
        daily_activity: [
          {
            date: '2026-11-11',
            sessions_started: 7,
            completed_sessions: 5,
            incomplete_sessions: 2,
            active_duration_seconds: 540,
            average_accuracy: 0.84,
          },
        ],
        recent_platform_activity: [
          {
            session_id: 's_1',
            child_id: 'ch_1',
            learner_name: 'Riya',
            activity_id: 'math_counting',
            level: 'Level 1',
            status: 'COMPLETED',
            accuracy: 0.84,
            duration_seconds: 110,
            started_at: 1794400000,
          },
        ],
        learner_options: [{ child_id: 'ch_1', name: 'Riya', is_active: true }],
      });
    }
    return jsonResp([]);
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(AdminDashboard));
  });
  await flush();

  const txt = container.textContent;
  assert.ok(txt.includes('Platform Activity & Session Reporting'));
  assert.ok(txt.includes('71%'));
  assert.ok(txt.includes('84%'));
  assert.ok(txt.includes('Count Friendly Animals'));
  assert.ok(txt.includes('Riya'));

  // Change status filter select to ABANDONED
  const statusSelect = container.querySelectorAll('select').find(
    (s) => s.getAttribute('aria-label') === 'Filter by session status'
  );
  assert.ok(statusSelect);
  await act(async () => {
    triggerChange(statusSelect, 'ABANDONED');
  });
  await flush();

  assert.ok(requestedUrls.some((u) => u.includes('status=ABANDONED')));
  assert.ok(container.textContent.includes('No data yet'));
  assert.ok(container.textContent.includes('Abandoned'));

  await act(async () => {
    root.unmount();
  });
});

// =========================================================================
// 2. TEACHER DASHBOARD TESTS
// =========================================================================
test('TeacherDashboard shows centralized report metrics, handles empty accuracy as "No data yet", and switches learners', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'tea_1', full_name: 'Teacher Meera', role: 'teacher' },
  };
  api.setAuthToken('jwt_teacher');

  const childA = { child_id: 'ch_a', name: 'Aarav', age: 8, is_active: true, strengths: ['Math'], difficulties: [], goals: [], active_assignments: [] };
  const childB = { child_id: 'ch_b', name: 'Diya', age: 7, is_active: true, strengths: [], difficulties: [], goals: [], active_assignments: [] };

  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children?')) return jsonResp([childA, childB]);
    if (s.includes('/recommendations')) return jsonResp([]);
    if (s.includes('/reports/child/ch_a')) {
      return jsonResp({
        child_info: childA,
        summary: { total_attempts: 2, average_accuracy: 0.88, total_minutes_practiced: 4.5, total_practice_seconds: 270, active_goals_count: 1 },
        session_summary: {
          total_sessions: 3,
          completed_sessions: 2,
          abandoned_sessions: 1,
          interrupted_sessions: 0,
          active_sessions: 0,
          ended_sessions_count: 3,
          completion_rate: 0.6667,
          total_active_duration_seconds: 270,
          total_active_duration_minutes: 4.5,
        },
        attempt_summary: { total_attempts: 2, average_accuracy: 0.88 },
        skills_breakdown: {
          MATH_COUNTING: { attempts: 2, average_accuracy: 0.88, last_level: 'Level 1', total_practice_seconds: 270 },
        },
        daily_practice: [
          { date: '2026-11-11', sessions_started: 3, completed_sessions: 2, incomplete_sessions: 1, active_duration_seconds: 270, average_accuracy: 0.88 },
        ],
        goal_progress: [
          { goal_id: 'g1', title: 'Counting Goal', status: 'IN_PROGRESS', linked_assignments_count: 1, completed_sessions_count: 2, average_accuracy: 0.88 },
        ],
        recent_sessions: [
          { session_id: 'sess_ok', activity_id: 'math_counting', level: 'Level 1', status: 'COMPLETED', accuracy: 0.88, duration_seconds: 120, started_at: 1794400000 },
          { session_id: 'sess_ab', activity_id: 'math_money', level: 'Level 1', status: 'ABANDONED', accuracy: null, duration_seconds: 30, started_at: 1794399000 },
        ],
        recent_attempts: [],
        qualitative_assessments: [],
      });
    }
    if (s.includes('/reports/child/ch_b')) {
      return jsonResp({
        child_info: childB,
        summary: { total_attempts: 0, average_accuracy: null, total_minutes_practiced: 0, total_practice_seconds: 0, active_goals_count: 0 },
        session_summary: {
          total_sessions: 0,
          completed_sessions: 0,
          abandoned_sessions: 0,
          interrupted_sessions: 0,
          active_sessions: 0,
          ended_sessions_count: 0,
          completion_rate: null,
          total_active_duration_seconds: 0,
          total_active_duration_minutes: 0,
        },
        attempt_summary: { total_attempts: 0, average_accuracy: null },
        skills_breakdown: {},
        daily_practice: [],
        goal_progress: [],
        recent_sessions: [],
        recent_attempts: [],
        qualitative_assessments: [],
      });
    }
    return jsonResp({});
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(TeacherDashboard));
  });
  await flush();

  assert.ok(container.textContent.includes('88%'));
  assert.ok(container.textContent.includes('67%'));
  assert.ok(container.textContent.includes('Counting Goal'));
  assert.ok(container.textContent.includes('Abandoned'));

  // Switch to Diya who has zero attempts -> MUST say No data yet / N/A, NEVER 0%
  const diyaCard = container.querySelectorAll('div').find(
    (d) => d.textContent.includes('Diya') && Object.keys(d).some((k) => k.startsWith('__reactProps$') && typeof d[k]?.onClick === 'function')
  );
  assert.ok(diyaCard);
  await act(async () => {
    triggerClick(diyaCard);
  });
  await flush();

  assert.ok(container.textContent.includes('No data yet'));
  assert.ok(container.textContent.includes('N/A'));
  assert.ok(!container.textContent.includes('0% Average Accuracy'));

  await act(async () => {
    root.unmount();
  });
});

// =========================================================================
// 3. THERAPIST DASHBOARD TESTS
// =========================================================================
test('TherapistDashboard separates measured rehab metrics, persisted therapist observations, and system suggestions', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'thp_1', full_name: 'Therapist Kabir', role: 'therapist' },
  };
  api.setAuthToken('jwt_therapist');

  const learner = {
    child_id: 'ch_thp',
    name: 'Kabir Learner',
    age: 9,
    support_context: ['DYSGRAPHIA'],
    goals: [{ goal_id: 'tg_1', title: 'Steady Line Tracing', target_date: '2026-12-15' }],
    active_assignments: [],
  };

  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children?')) return jsonResp([learner]);
    if (s.includes('/reports/child/ch_thp')) {
      return jsonResp({
        child_info: learner,
        summary: { total_attempts: 8, average_accuracy: 0.76, total_minutes_practiced: 12, total_practice_seconds: 720, active_goals_count: 1 },
        session_summary: {
          total_sessions: 8,
          completed_sessions: 7,
          abandoned_sessions: 0,
          interrupted_sessions: 1,
          active_sessions: 0,
          ended_sessions_count: 8,
          completion_rate: 0.875,
          total_active_duration_seconds: 720,
          total_active_duration_minutes: 12,
        },
        attempt_summary: { total_attempts: 8, average_accuracy: 0.76 },
        rehab_metrics: {
          motor_tracing: {
            sessions_total: 7,
            completed_sessions: 7,
            attempts_count: 7,
            average_path_accuracy: 0.79,
            average_deviation_pixels: 8.4,
            error_patterns: [{ pattern: 'corner_overshoot', count: 3 }],
            recent_records: [
              { attempt_id: 'tr_1', level: 'Level 1', path_accuracy: 0.85, deviation_score: 6.2, time_spent_seconds: 45, timestamp: 1794400000 },
            ],
          },
          visual_motor: {
            sessions_total: 2,
            completed_sessions: 1,
            attempts_count: 1,
            average_accuracy: 0.72,
            total_active_duration_seconds: 95,
          },
        },
        skills_breakdown: {},
        daily_practice: [],
        recent_sessions: [],
        qualitative_assessments: [
          {
            assessment_id: 'obs_1',
            evaluator_role: 'therapist',
            skill: 'REHABILITATION_INTERVENTION',
            behavioral_observations: '',
            intervention_notes: 'Steady grasp observed during circle trace.',
            timestamp: 1794400100,
          },
        ],
        recommendations: [
          {
            recommendation_id: 'rec_thp',
            recommended_action: 'MAINTAIN_LEVEL',
            target_level: 'Level 1',
            reason: 'Steady pace maintained.',
            status: 'PENDING_REVIEW',
          },
        ],
      });
    }
    return jsonResp({});
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(TherapistDashboard));
  });
  await flush();

  const txt = container.textContent;
  assert.ok(txt.includes('Measured Fine-Motor & OpenCV Path Tracing'));
  assert.ok(txt.includes('79%'));
  assert.ok(txt.includes('8.4px'));
  assert.ok(txt.includes('corner overshoot (3)'));
  assert.ok(txt.includes('Fish Tapping'));
  assert.ok(txt.includes('72%'));
  assert.ok(txt.includes('Steady grasp observed during circle trace.'));
  assert.ok(txt.includes('Steady pace maintained.'));

  await act(async () => {
    root.unmount();
  });
});

// =========================================================================
// 4. PARENT DASHBOARD TESTS
// =========================================================================
test('ParentDashboard supports multiple linked learners and displays honest metrics without fabricated bursts', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'par_1', full_name: 'Parent Ananya', role: 'parent' },
  };
  api.setAuthToken('jwt_parent');

  const c1 = { child_id: 'p_ch_1', name: 'Vivaan', age: 7, active_assignments: [], goals: [] };
  const c2 = { child_id: 'p_ch_2', name: 'Tara', age: 6, active_assignments: [], goals: [] };

  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children?')) return jsonResp([c1, c2]);
    if (s.includes('/reports/child/p_ch_1')) {
      return jsonResp({
        child_info: c1,
        summary: { total_attempts: 1, average_accuracy: 0.9, total_minutes_practiced: 2.0, total_practice_seconds: 120 },
        session_summary: {
          total_sessions: 1,
          completed_sessions: 1,
          abandoned_sessions: 0,
          interrupted_sessions: 0,
          active_sessions: 0,
          ended_sessions_count: 1,
          completion_rate: 1.0,
          total_active_duration_seconds: 120,
          total_active_duration_minutes: 2.0,
        },
        attempt_summary: { total_attempts: 1, average_accuracy: 0.9 },
        skills_breakdown: {},
        daily_practice: [],
        recent_sessions: [
          { session_id: 'ps_1', activity_id: 'lit_phonics', level: 'Level 1', status: 'COMPLETED', accuracy: 0.9, duration_seconds: 120, started_at: 1794400000 },
        ],
        milestones: [
          { id: 'first_step', title: 'First Activity Completed', description: 'Finished 1 activity', earned: true, current_value: 1, target_value: 1 },
        ],
        qualitative_assessments: [],
        recent_attempts: [],
      });
    }
    if (s.includes('/reports/child/p_ch_2')) {
      return jsonResp({
        child_info: c2,
        summary: { total_attempts: 0, average_accuracy: null, total_minutes_practiced: 0, total_practice_seconds: 0 },
        session_summary: {
          total_sessions: 0,
          completed_sessions: 0,
          abandoned_sessions: 0,
          interrupted_sessions: 0,
          active_sessions: 0,
          ended_sessions_count: 0,
          completion_rate: null,
          total_active_duration_seconds: 0,
          total_active_duration_minutes: 0,
        },
        attempt_summary: { total_attempts: 0, average_accuracy: null },
        skills_breakdown: {},
        daily_practice: [],
        recent_sessions: [],
        milestones: [
          { id: 'first_step', title: 'First Activity Completed', description: 'Finished 1 activity', earned: false, current_value: 0, target_value: 1 },
        ],
        qualitative_assessments: [],
        recent_attempts: [],
      });
    }
    return jsonResp({});
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(ParentDashboard));
  });
  await flush();

  assert.ok(container.textContent.includes('Vivaan'));
  assert.ok(container.textContent.includes('Phonics Sound Explorer'));
  assert.ok(!container.textContent.includes('15-minute bursts'));

  const taraBtn = findButtons(container, 'Tara')[0];
  assert.ok(taraBtn);
  await act(async () => {
    triggerClick(taraBtn);
  });
  await flush();

  assert.ok(container.textContent.includes('No data yet'));
  assert.ok(container.textContent.includes('In Progress'));

  await act(async () => {
    root.unmount();
  });
});

// =========================================================================
// 5. CHILD DASHBOARD TESTS (ZERO STATIC BADGES + ERROR/EMPTY HANDLING)
// =========================================================================
test('ChildDashboard removes static hardcoded badges and renders real backend milestones or empty state safely', async () => {
  globalThis.__MOCK_AUTH__ = {
    currentUser: { user_id: 'ch_real', full_name: 'Aarav', role: 'child' },
    speakText: () => {},
  };
  api.setAuthToken('jwt_child');

  let reportMode = 'empty';
  globalThis.fetch = async (url) => {
    const s = String(url);
    if (s.includes('/children/ch_real')) {
      return jsonResp({ child_id: 'ch_real', name: 'Aarav', active_assignments: [] });
    }
    if (s.includes('/reports/child/ch_real')) {
      if (reportMode === 'error') {
        return jsonResp({ detail: 'Simulated report failure' }, 500);
      }
      if (reportMode === 'earned') {
        return jsonResp({
          child_info: { child_id: 'ch_real', name: 'Aarav' },
          summary: { total_attempts: 1, total_minutes_practiced: 1.5, total_practice_seconds: 90 },
          session_summary: { total_sessions: 1, completed_sessions: 1 },
          milestones: [
            { id: 'first_step', title: 'First Activity Completed', description: 'Completed 1st activity.', earned: true, current_value: 1, target_value: 1 },
            { id: 'money_helper', title: 'Market Helper', description: 'Completed Market Store.', earned: false, current_value: 0, target_value: 1 },
          ],
          recent_sessions: [
            { session_id: 'cs_1', activity_id: 'math_counting', level: 'Level 1', status: 'COMPLETED', duration_seconds: 90, started_at: 1794400000 },
          ],
        });
      }
      return jsonResp({
        child_info: { child_id: 'ch_real', name: 'Aarav' },
        summary: { total_attempts: 0, total_minutes_practiced: 0, total_practice_seconds: 0 },
        session_summary: { total_sessions: 0, completed_sessions: 0 },
        milestones: [],
        recent_sessions: [],
      });
    }
    return jsonResp({});
  };

  const container = fakeDocument.createElement('div');
  const root = createRoot(container);
  await act(async () => {
    root.render(React.createElement(ChildDashboard, { onLaunchActivity: () => {} }));
  });
  await flush();

  // Switch to My Badges tab
  const progressTabBtn = findButtons(container, 'My Badges')[0];
  assert.ok(progressTabBtn);
  await act(async () => {
    triggerClick(progressTabBtn);
  });
  await flush();

  // Never show hardcoded badges!
  assert.ok(!container.textContent.includes('Counting Champion'));
  assert.ok(!container.textContent.includes('Money Master'));
  assert.ok(!container.textContent.includes('Smooth Tracer'));
  assert.ok(container.textContent.includes('No activities completed yet'));

  // Now simulate real earned progress + Refresh
  reportMode = 'earned';
  const refreshBtn = findButtons(container, 'Refresh Progress')[0];
  assert.ok(refreshBtn);
  await act(async () => {
    triggerClick(refreshBtn);
  });
  await flush();

  assert.ok(container.textContent.includes('First Activity Completed'));
  assert.ok(container.textContent.includes('Earned!'));
  assert.ok(container.textContent.includes('Count Friendly Animals'));

  // Simulate error state
  reportMode = 'error';
  await act(async () => {
    triggerClick(findButtons(container, 'Refresh Progress')[0]);
  });
  await flush();
  assert.ok(container.textContent.includes('Simulated report failure'));

  await act(async () => {
    root.unmount();
  });
});
