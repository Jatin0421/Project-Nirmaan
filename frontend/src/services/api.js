/**
 * API service for Project Nirmaan.
 * Connects frontend to the FastAPI Python backend on /api.
 *
 * Authentication model (Firebase):
 *   - Firebase ID token is used as the Bearer token
 *   - Token is refreshed by AuthContext every 50 minutes
 *   - FastAPI backend verifies the token using Firebase Admin SDK
 *   - No custom session tokens, no hardcoded credentials
 */

const API_BASE = (import.meta.env?.VITE_API_BASE_URL || '/api').replace(/\/+$/, '');

import {
  storeAttemptInFirestore,
  updateProgressInFirestore,
} from './firebase';

// In-memory token store — set by AuthContext after Firebase sign-in
let authToken = '';

export function setAuthToken(token) {
  authToken = token || '';
}

export function clearAuthToken() {
  authToken = '';
}

export function getAuthToken() {
  return authToken;
}

function authHeaders(customHeaders = {}) {
  const headers = { ...customHeaders };
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`;
  }
  return headers;
}

// ── AUTHENTICATION ENDPOINTS ────────────────────────────────────────────────
// Note: loginUser is no longer used for credential verification.
// Firebase Authentication handles credentials.
// fetchCurrentUser() is called after Firebase sign-in to get the Nirmaan profile.

/**
 * Fetch the authenticated user's Nirmaan profile from FastAPI.
 * FastAPI verifies the Bearer token using Firebase Admin SDK.
 * Returns { user, role } or null.
 */
export async function fetchCurrentUser() {
  if (!authToken) return null;
  try {
    const res = await fetch(`${API_BASE}/auth/me`, {
      headers: authHeaders(),
    });
    if (!res.ok) {
      clearAuthToken();
      return null;
    }
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Failed to fetch current user session:', err);
    return null;
  }
}

/**
 * Notify the backend of logout (allows server-side cleanup if needed).
 * Non-critical — failure does not prevent client-side logout.
 */
export async function logoutUser() {
  try {
    await fetch(`${API_BASE}/auth/logout`, {
      method: 'POST',
      headers: authHeaders(),
    });
  } catch (_) {
    // Ignore network error on logout
  }
}

export async function fetchUsers() {
  try {
    const res = await fetch(`${API_BASE}/auth/users`, {
      headers: authHeaders(),
    });
    if (!res.ok) throw new Error('Failed to fetch users');
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error fetching users:', err);
    return [];
  }
}

// ── CHILD PROFILES ──────────────────────────────────────────────────────────


export async function fetchChildren(role = '', userId = '', includeInactive = false) {
  const params = new URLSearchParams();

  if (role) params.append('role', role);
  if (userId) params.append('user_id', userId);
  if (includeInactive) params.append('include_inactive', 'true');

  const res = await fetch(`${API_BASE}/children?${params}`, {
    headers: authHeaders(),
  });

  const data = await res.json().catch(() => null);

  if (!res.ok) {
    const err = new Error(
      data?.detail || `Failed to fetch children (${res.status})`
    );
    err.status = res.status;
    throw err;
  }

  return Array.isArray(data) ? data : [];
}

export async function fetchChildProfile(childId) {
  const res = await fetch(`${API_BASE}/children/${childId}`, {
    headers: authHeaders(),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(body?.detail || `Failed to fetch profile (${res.status})`);
  }
  return body;
}

export async function createChild(data) {
  try {
    const res = await fetch(`${API_BASE}/children`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(data),
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      const err = new Error(errBody.detail || 'Failed to create learner profile');
      err.status = res.status;
      throw err;
    }
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error creating child:', err);
    throw err;
  }
}

export async function updateChildProfile(childId, data) {
  const res = await fetch(`${API_BASE}/children/${childId}`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const err = new Error(errBody.detail || 'Failed to update learner profile');
    err.status = res.status;
    throw err;
  }
  return await res.json();
}

export async function updateChildAssignments(childId, data) {
  const res = await fetch(`${API_BASE}/children/${childId}/assignments`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const err = new Error(errBody.detail || 'Failed to update learner assignments');
    err.status = res.status;
    throw err;
  }
  return await res.json();
}

export async function updateChildStatus(childId, data) {
  const res = await fetch(`${API_BASE}/children/${childId}/status`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const err = new Error(errBody.detail || 'Failed to update learner status');
    err.status = res.status;
    throw err;
  }
  return await res.json();
}

export async function fetchAuditLogs(targetId = '', action = '') {
  const params = new URLSearchParams();
  if (targetId) params.append('target_id', targetId);
  if (action) params.append('action', action);
  const query = params.toString() ? `?${params.toString()}` : '';
  const res = await fetch(`${API_BASE}/admin/audit-logs${query}`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const err = new Error(errBody.detail || 'Failed to fetch audit logs');
    err.status = res.status;
    throw err;
  }
  return await res.json();
}

// ── ACTIVITIES & CONTENT BANKS ──────────────────────────────────────────────

export async function fetchActivities(category = '') {
  try {
    const params = category ? `?category=${category}` : '';
    const res = await fetch(`${API_BASE}/activities${params}`, {
      headers: authHeaders(),
    });
    if (!res.ok) throw new Error('Failed to fetch activities');
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error fetching activities:', err);
    return [];
  }
}

export async function fetchActivityContent(activityId, level = 'Level 1', subLevel = null) {
  const params = new URLSearchParams({ level });
  if (subLevel) params.append('sub_level', subLevel);
  const res = await fetch(`${API_BASE}/activities/${activityId}/content?${params.toString()}`, {
    headers: authHeaders(),
  });
  if (!res.ok) {
    const errorBody = await res.json().catch(() => ({}));
    const err = new Error(
      errorBody?.detail || `Failed to fetch activity content (${res.status})`
    );
    err.status = res.status;
    err.detail = errorBody?.detail;
    throw err;
  }
  return await res.json();
}

// ── ATTEMPTS & ADAPTIVE EVALUATION ─────────────────────────────────────────

export async function submitAttempt(data) {
  try {
    const res = await fetch(`${API_BASE}/attempts`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(data),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to submit attempt');
    }
    const result = await res.json();

    // Persist attempt and progress tracking to Firebase Firestore
    try {
      if (data.child_id) {
        const attemptId = result.attempt?.attempt_id || `att_${Date.now()}`;
        await storeAttemptInFirestore(data.child_id, attemptId, {
          activity_id: data.activity_id,
          skill: data.skill,
          level: data.level,
          sub_level: data.sub_level,
          accuracy: data.accuracy,
          time_spent_seconds: data.time_spent_seconds,
          attempts_count: data.attempts_count,
          error_patterns: data.error_patterns || [],
          timestamp: new Date().toISOString(),
        });
        await updateProgressInFirestore(data.child_id, data.skill || data.activity_id, {
          last_accuracy: data.accuracy,
          last_level: data.level,
          last_sub_level: data.sub_level,
          last_attempt_at: new Date().toISOString(),
        });
      }
    } catch (fsErr) {
      console.warn('[Nirmaan Firestore] Non-blocking progress sync notice:', fsErr);
    }

    return result;
  } catch (err) {
    console.warn('[Nirmaan API] Error submitting attempt:', err);
    return { status: 'error', message: err.message };
  }
}

// ── RECOMMENDATIONS & HUMAN-IN-THE-LOOP ─────────────────────────────────────

export async function fetchRecommendations(childId = '', status = '') {
  try {
    const params = new URLSearchParams();
    if (childId) params.append('child_id', childId);
    if (status) params.append('status', status);
    const res = await fetch(`${API_BASE}/adaptive/recommendations?${params.toString()}`, {
      headers: authHeaders(),
    });
    if (!res.ok) throw new Error('Failed to fetch recommendations');
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error fetching recommendations:', err);
    return [];
  }
}

export async function reviewRecommendation(recId, action, reviewerId = '', customLevel = null) {
  const params = new URLSearchParams({ action });
  if (reviewerId) params.append('reviewer_id', reviewerId);
  if (customLevel) params.append('custom_level', customLevel);
  const res = await fetch(
    `${API_BASE}/adaptive/recommendations/${recId}/review?${params.toString()}`,
    {
      method: 'POST',
      headers: authHeaders(),
    }
  );
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(body?.detail || `Failed to review recommendation (${res.status})`);
  }
  return body;
}

// ── OPENCV COMPUTER VISION TRACE ANALYSIS ──────────────────────────────────

export async function analyzeTraceWithVision(templateType, strokePoints, canvasWidth = 500, canvasHeight = 500) {
  try {
    const res = await fetch(`${API_BASE}/vision/analyze-trace`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        template_type: templateType,
        stroke_points: strokePoints,
        canvas_width: canvasWidth,
        canvas_height: canvasHeight,
      }),
    });
    if (!res.ok) throw new Error('Failed OpenCV trace analysis');
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error analyzing trace:', err);
    return null;
  }
}

// ── QUALITATIVE ASSESSMENTS & BASELINES ────────────────────────────────────

export async function submitAssessment(data) {
  const res = await fetch(`${API_BASE}/assessments`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(data),
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(body?.detail || `Failed to submit assessment (${res.status})`);
  }
  return body;
}

export async function submitBaselineAssessment(data) {
  try {
    const res = await fetch(`${API_BASE}/assessments/baseline`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(data),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to submit baseline assessment');
    }
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error submitting baseline assessment:', err);
    throw err;
  }
}

export async function fetchBaselineAssessments(childId) {
  try {
    const res = await fetch(`${API_BASE}/assessments/baseline/${childId}`, {
      headers: authHeaders(),
    });
    if (!res.ok) throw new Error('Failed to fetch baseline assessments');
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error fetching baseline assessments:', err);
    return [];
  }
}

// ── REPORTS ─────────────────────────────────────────────────────────────────


export async function fetchChildReport(childId, params = {}) {
  const searchParams = new URLSearchParams();
  if (params && typeof params === 'object') {
    if (params.date_from) searchParams.set('date_from', String(params.date_from).trim());
    if (params.date_to) searchParams.set('date_to', String(params.date_to).trim());
    if (params.activity_id) searchParams.set('activity_id', String(params.activity_id).trim());
    if (params.session_limit != null) searchParams.set('session_limit', String(params.session_limit));
  }
  const qs = searchParams.toString();
  const url = `${API_BASE}/reports/child/${encodeURIComponent(childId)}${qs ? `?${qs}` : ''}`;

  const res = await fetch(url, {
    headers: authHeaders(),
  });

  const data = await res.json().catch(() => null);

  if (!res.ok) {
    const err = new Error(
      data?.detail || `Failed to fetch child report (${res.status})`
    );
    err.status = res.status;
    throw err;
  }

  return data;
}

export async function fetchAdminOverviewReport(params = {}) {
  const searchParams = new URLSearchParams();
  if (params && typeof params === 'object') {
    if (params.date_from) searchParams.set('date_from', String(params.date_from).trim());
    if (params.date_to) searchParams.set('date_to', String(params.date_to).trim());
    if (params.activity_id) searchParams.set('activity_id', String(params.activity_id).trim());
    if (params.status) searchParams.set('status', String(params.status).trim());
    if (params.child_id) searchParams.set('child_id', String(params.child_id).trim());
    if (params.recent_limit != null) searchParams.set('recent_limit', String(params.recent_limit));
  }
  const qs = searchParams.toString();
  const url = `${API_BASE}/reports/admin/overview${qs ? `?${qs}` : ''}`;

  const res = await fetch(url, {
    headers: authHeaders(),
  });

  const data = await res.json().catch(() => null);

  if (!res.ok) {
    const err = new Error(
      data?.detail || `Failed to fetch admin overview report (${res.status})`
    );
    err.status = res.status;
    throw err;
  }

  return data;
}

// ── REGISTRATION APPROVAL (PHASE 2) ──────────────────────────────────────────

export async function fetchRegistrationRequests() {
  try {
    const res = await fetch(`${API_BASE}/admin/registration-requests`, {
      headers: authHeaders(),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Failed to fetch registration requests');
    }
    return await res.json();
  } catch (err) {
    console.warn('[Nirmaan API] Error fetching registration requests:', err);
    throw err;
  }
}

export async function approveRegistrationRequest(uid) {
  const res = await fetch(`${API_BASE}/admin/registration-requests/${uid}/approve`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to approve registration');
  }
  return await res.json();
}

export async function rejectRegistrationRequest(uid, reason = '') {
  const res = await fetch(`${API_BASE}/admin/registration-requests/${uid}/reject`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ reason }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || 'Failed to reject registration');
  }
  return await res.json();
}

// ── PHASE 3: CHILD AUTH PROVISIONING & LIFECYCLE ─────────────────────────────

export async function activateChildAccount() {
  const res = await fetch(`${API_BASE}/auth/child/activate`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to activate learner account.');
  }
  return data;
}

export async function provisionChildAuth(childId, payload = {}) {
  const res = await fetch(`${API_BASE}/admin/children/${childId}/provision-auth`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to provision learner Firebase access.');
  }
  return data;
}

export async function reconcileChildAuth(childId, payload = {}) {
  const res = await fetch(`${API_BASE}/admin/children/${childId}/reconcile-auth`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to reconcile learner provisioning state.');
  }
  return data;
}

export async function setChildAuthSuspension(childId, suspended, reason = null) {
  const res = await fetch(`${API_BASE}/admin/children/${childId}/auth-suspension`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ suspended, reason }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to update learner sign-in suspension.');
  }
  return data;
}

export async function requestChildRecoveryEmail(childId) {
  const res = await fetch(`${API_BASE}/admin/children/${childId}/reset-link`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to send activation/recovery email.');
  }
  return data;
}

export async function fetchProvisioningStatus(childId) {
  const res = await fetch(`${API_BASE}/admin/provisioning-status/${childId}`, {
    headers: authHeaders(),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Unable to load provisioning status.');
  }
  return data;
}

// ── PHASE 3: CENTRAL ACTIVITY ASSIGNMENTS, HISTORY & GOALS ──────────────────

export async function fetchAssignableActivities(category = '') {
  const qs = category ? `?category=${encodeURIComponent(category)}` : '';
  const res = await fetch(`${API_BASE}/activities/assignable${qs}`, {
    headers: authHeaders(),
  });
  const data = await res.json().catch(() => []);
  if (!res.ok) {
    throw new Error(data?.detail || 'Failed to fetch assignable activities');
  }
  return Array.isArray(data) ? data : [];
}

export async function fetchChildAssignments(childId, status = '') {
  const qs = status ? `?status=${encodeURIComponent(status)}` : '';
  const res = await fetch(`${API_BASE}/children/${childId}/assignments${qs}`, {
    headers: authHeaders(),
  });
  const data = await res.json().catch(() => []);
  if (!res.ok) {
    throw new Error(data?.detail || 'Failed to fetch learner assignments');
  }
  return Array.isArray(data) ? data : [];
}

export async function assignChildActivity(childId, payload) {
  const res = await fetch(`${API_BASE}/children/${childId}/assignments`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Failed to assign activity');
  }
  return data;
}

export async function updateChildAssignment(childId, assignmentId, payload) {
  const res = await fetch(`${API_BASE}/children/${childId}/assignments/${assignmentId}`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Failed to update assignment');
  }
  return data;
}

export async function removeChildAssignment(childId, assignmentId) {
  const res = await fetch(`${API_BASE}/children/${childId}/assignments/${assignmentId}`, {
    method: 'DELETE',
    headers: authHeaders(),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Failed to remove assignment');
  }
  return data;
}

export async function fetchAssignmentHistory(childId) {
  const res = await fetch(`${API_BASE}/children/${childId}/assignment-history`, {
    headers: authHeaders(),
  });
  const data = await res.json().catch(() => []);
  if (!res.ok) {
    throw new Error(data?.detail || 'Failed to load assignment history');
  }
  return Array.isArray(data) ? data : [];
}

export async function addChildGoal(childId, payload) {
  const res = await fetch(`${API_BASE}/children/${childId}/goals`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Failed to add learning goal');
  }
  return data;
}

export async function updateChildGoal(childId, goalId, payload) {
  const res = await fetch(`${API_BASE}/children/${childId}/goals/${goalId}`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || 'Failed to update learning goal');
  }
  return data;
}

// ── PHASE 4: ACTIVITY SESSION LIFECYCLE APIS ────────────────────────────────

async function parseSessionApiError(res, fallbackMessage) {
  const errBody = await res.json().catch(() => ({}));
  const detail = errBody?.detail || errBody?.message || fallbackMessage;
  const err = new Error(detail);
  err.status = res.status;
  err.detail = detail;
  err.isNetworkError = false;
  err.retryable = res.status >= 500;
  return err;
}

function createNetworkApiError(err, fallbackMessage) {
  const netErr = new Error(err?.message || fallbackMessage);
  netErr.status = 0;
  netErr.detail = netErr.message;
  netErr.isNetworkError = true;
  netErr.retryable = true;
  return netErr;
}

async function sessionFetchJson(url, options, fallbackMessage) {
  let res;
  try {
    res = await fetch(url, options);
  } catch (err) {
    throw createNetworkApiError(err, fallbackMessage);
  }
  if (!res.ok) {
    throw await parseSessionApiError(res, fallbackMessage);
  }
  return await res.json();
}

export async function startActivitySession(payload = {}) {
  // Never trust or forward a client-chosen child_id from API helpers; identity comes from Firebase token.
  const {
    activity_id,
    assignment_id = null,
    level = null,
    sub_level = null,
    idempotency_key = null,
    steps_total = 0,
    max_score = null,
  } = payload || {};

  const body = { activity_id, steps_total };
  if (assignment_id !== null && assignment_id !== undefined) body.assignment_id = assignment_id;
  if (level !== null && level !== undefined) body.level = level;
  if ('sub_level' in (payload || {})) body.sub_level = sub_level;
  if (idempotency_key !== null && idempotency_key !== undefined) body.idempotency_key = idempotency_key;
  if (max_score !== null && max_score !== undefined) body.max_score = max_score;

  return sessionFetchJson(
    `${API_BASE}/activity-sessions/start`,
    {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    },
    'Failed to start activity session'
  );
}

export async function updateActivitySessionProgress(sessionId, payload = {}) {
  return sessionFetchJson(
    `${API_BASE}/activity-sessions/${encodeURIComponent(sessionId)}/progress`,
    {
      method: 'PATCH',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload || {}),
    },
    'Failed to update activity session progress'
  );
}

export async function recordActivitySessionHeartbeat(sessionId, payload = {}, options = {}) {
  const body = {};
  if (payload?.event_id) body.event_id = payload.event_id;
  return sessionFetchJson(
    `${API_BASE}/activity-sessions/${encodeURIComponent(sessionId)}/heartbeat`,
    {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
      ...(options?.keepalive ? { keepalive: true } : {}),
    },
    'Failed to record activity session heartbeat'
  );
}

export async function completeActivitySession(sessionId, payload = {}) {
  return sessionFetchJson(
    `${API_BASE}/activity-sessions/${encodeURIComponent(sessionId)}/complete`,
    {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload || {}),
    },
    'Failed to complete activity session'
  );
}

export async function endActivitySession(sessionId, payload = {}, options = {}) {
  return sessionFetchJson(
    `${API_BASE}/activity-sessions/${encodeURIComponent(sessionId)}/end`,
    {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload || {}),
      ...(options?.keepalive ? { keepalive: true } : {}),
    },
    'Failed to end activity session'
  );
}

export async function getChildActivitySessionHistory(childId, params = {}) {
  const qs = new URLSearchParams();
  if (params?.status) qs.append('status', params.status);
  if (params?.activity_id) qs.append('activity_id', params.activity_id);
  if (params?.limit !== undefined && params?.limit !== null) qs.append('limit', String(params.limit));
  if (params?.offset !== undefined && params?.offset !== null) qs.append('offset', String(params.offset));
  const query = qs.toString() ? `?${qs.toString()}` : '';
  return sessionFetchJson(
    `${API_BASE}/activity-sessions/child/${encodeURIComponent(childId)}${query}`,
    {
      headers: authHeaders(),
    },
    'Failed to fetch child activity session history'
  );
}


