/**
 * Phase 2B.6.1 Real Microsoft Edge Browser E2E Assignment Verification Suite.
 *
 * Covers 10 distinct assignment lifecycle, security, and gameplay scenarios:
 *   1. Admin creates assignment (math_counting Level 1)
 *   2. Teacher creates assignment for assigned learner (math_money Level 1)
 *   3. Therapist creates assignment for assigned learner (vm_fish_tap Level 1)
 *   4. Child retrieves assignments (sees active only in Child Dashboard)
 *   5. Child launches assigned activity (math_counting Level 1) with assignment_id
 *   6. Child completes activity (verifying session + attempt records in isolated DB)
 *   7. Child launches unassigned activity (blocked with 403 Forbidden)
 *   8. Paused assignment launch blocked (409 Conflict)
 *   9. Cross-learner access blocked (403 Forbidden for teacher and child)
 *  10. Assignment history audit trail preserved with zero data loss
 *
 * Runs strictly against local Firebase Emulators (demo-nirmaan-dev) and an isolated
 * synthetic database (never touching live learner data).
 */

const fs = require('fs');
const path = require('path');
const puppeteer = require(path.resolve(__dirname, '../../frontend/node_modules/puppeteer-core'));

const EDGE_PATH =
  process.env.EDGE_PATH ||
  process.env.NIRMAAN_EDGE_PATH ||
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const APP_URL = process.env.E2E_APP_URL || 'http://127.0.0.1:5173/';
const AUTH_EMU_HOST = process.env.FIREBASE_AUTH_EMULATOR_HOST || '127.0.0.1:9099';

const configPath = process.env.E2E_CONFIG_JSON || process.argv[2];
if (!configPath || !fs.existsSync(configPath)) {
  console.error('Missing E2E_CONFIG_JSON configuration file.');
  process.exit(2);
}
const cfg = JSON.parse(fs.readFileSync(configPath, 'utf-8'));

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

async function waitForBodyText(page, substring, timeoutMs = 20000) {
  const target = substring.toLowerCase();
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const txt = await page.evaluate(() => (document.body.innerText || '').toLowerCase());
    if (txt.includes(target)) return txt;
    await sleep(150);
  }
  const actual = await page.evaluate(() => document.body.innerText || '');
  throw new Error(`Timeout waiting for text "${substring}". Current snippet: ${actual.slice(0, 500)}`);
}

async function getEmulatorIdToken(email, password) {
  const res = await fetch(
    `http://${AUTH_EMU_HOST}/identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=fake-emu-key`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password, returnSecureToken: true }),
    }
  );
  if (!res.ok) {
    throw new Error(`Auth emulator sign-in failed for ${email}: ${res.status}`);
  }
  const data = await res.json();
  return data.idToken;
}

async function apiFetch(method, apiPath, token, body = null) {
  const headers = { Authorization: `Bearer ${token}` };
  if (body !== null) headers['Content-Type'] = 'application/json';
  const res = await fetch(`http://127.0.0.1:8000${apiPath}`, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (_) {}
  return { status: res.status, ok: res.ok, body: data };
}

async function loginThroughUI(page, email, password) {
  await page.waitForSelector('#nirmaan-email', { timeout: 12000 });
  await page.waitForSelector('#nirmaan-password', { timeout: 12000 });
  await page.evaluate(() => {
    const e = document.querySelector('#nirmaan-email');
    const p = document.querySelector('#nirmaan-password');
    if (e) e.value = '';
    if (p) p.value = '';
  });
  await page.type('#nirmaan-email', email);
  await page.type('#nirmaan-password', password);
  await page.click('button[type="submit"]');
  await sleep(1000);
}

async function logoutThroughUI(page) {
  await page.waitForSelector('button[title="Sign out of Nirmaan"]', { timeout: 10000 });
  await page.evaluate(() => {
    window.scrollTo(0, 0);
    const btn = document.querySelector('button[title="Sign out of Nirmaan"]');
    if (btn) btn.click();
  });
  await page.waitForSelector('#nirmaan-email', { timeout: 15000 });
  await sleep(400);
}

async function waitForButtonEnabled(page, textSubstring, timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const found = await page.evaluate((sub) => {
      const buttons = Array.from(document.querySelectorAll('button'));
      return buttons.some((b) => (b.innerText || '').trim() === sub && !b.disabled);
    }, textSubstring);
    if (found) return;
    await sleep(100);
  }
  throw new Error(`Timeout waiting for button "${textSubstring}" to be enabled`);
}

async function clickButtonExact(page, text) {
  const clicked = await page.evaluate((targetText) => {
    const buttons = Array.from(document.querySelectorAll('button'));
    const match = buttons.find((b) => (b.innerText || '').trim() === targetText && !b.disabled);
    if (!match) return false;
    match.click();
    return true;
  }, text);
  assert(clicked, `Could not click button with exact text "${text}"`);
}

async function clickButtonContaining(page, substring) {
  const clicked = await page.evaluate((sub) => {
    const buttons = Array.from(document.querySelectorAll('button'));
    const match = buttons.find((b) =>
      (b.innerText || '').toLowerCase().includes(sub.toLowerCase()) && !b.disabled
    );
    if (!match) return false;
    match.click();
    return true;
  }, substring);
  assert(clicked, `Could not click button containing "${substring}"`);
}

async function run() {
  console.log('[E2E-Phase2B.6.1] Starting Assignment E2E Verification in Microsoft Edge...');

  // 0. Pre-fetch Auth Tokens
  console.log('[Preflight] Authenticating synthetic roles via Firebase Auth Emulator...');
  const adminToken = await getEmulatorIdToken(cfg.admin.email, cfg.admin.password);
  const teacherToken = await getEmulatorIdToken(cfg.teacher.email, cfg.teacher.password);
  const therapistToken = await getEmulatorIdToken(cfg.therapist.email, cfg.therapist.password);
  const child1Token = await getEmulatorIdToken(cfg.child1.email, cfg.child1.password);
  const child2Token = await getEmulatorIdToken(cfg.child2.email, cfg.child2.password);

  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: [
      '--no-sandbox',
      '--disable-setuid-sandbox',
      '--disable-dev-shm-usage',
      '--window-size=1366,900',
    ],
  });

  const scenarioResults = {};

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1366, height: 900 });

    const consoleErrors = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (!text.includes('favicon')) {
          consoleErrors.push(text);
        }
      }
    });

    // ── Scenario 1: Admin creates assignment (math_counting Level 1) ─────────
    console.log('\n[Scenario 1/10] Admin creates assignment (math_counting Level 1)...');
    const s1Res = await apiFetch('POST', `/api/children/${cfg.child1.child_id}/assignments`, adminToken, {
      activity_id: 'math_counting',
      level: 'Level 1',
      sub_level: null,
      due_date: '2026-12-15',
    });
    assert(s1Res.ok, `Admin assignment failed with status ${s1Res.status}: ${JSON.stringify(s1Res.body)}`);
    assert(s1Res.body.status === 'ACTIVE', 'Admin assignment must be ACTIVE');
    assert(s1Res.body.assigned_by === cfg.admin.user_id, 'assigned_by must match admin user_id');
    assert(s1Res.body.assigned_by_role === 'admin', 'assigned_by_role must be admin');
    assert(s1Res.body.due_date === '2026-12-15', 'due_date must be 2026-12-15');
    const adminAssignmentId = s1Res.body.assignment_id;
    console.log(`   ✓ Admin created assignment: ${adminAssignmentId} (math_counting Level 1)`);
    scenarioResults['Scenario 1: Admin creates assignment'] = 'PASS';

    // ── Scenario 2: Teacher creates assignment for assigned learner ──────────
    console.log('\n[Scenario 2/10] Teacher creates assignment for assigned learner (math_money Level 1)...');
    const s2Res = await apiFetch('POST', `/api/children/${cfg.child1.child_id}/assignments`, teacherToken, {
      activity_id: 'math_money',
      level: 'Level 1',
      sub_level: null,
      due_date: '2026-12-20',
    });
    assert(s2Res.ok, `Teacher assignment failed with status ${s2Res.status}: ${JSON.stringify(s2Res.body)}`);
    assert(s2Res.body.status === 'ACTIVE', 'Teacher assignment must be ACTIVE');
    assert(s2Res.body.assigned_by === cfg.teacher.user_id, 'assigned_by must match teacher user_id');
    assert(s2Res.body.assigned_by_role === 'teacher', 'assigned_by_role must be teacher');
    const teacherAssignmentId = s2Res.body.assignment_id;
    console.log(`   ✓ Teacher created assignment: ${teacherAssignmentId} (math_money Level 1)`);
    scenarioResults['Scenario 2: Teacher creates assignment for assigned learner'] = 'PASS';

    // ── Scenario 3: Therapist creates assignment for assigned learner ────────
    console.log('\n[Scenario 3/10] Therapist creates assignment for assigned learner (vm_fish_tap Level 1)...');
    const s3Res = await apiFetch('POST', `/api/children/${cfg.child1.child_id}/assignments`, therapistToken, {
      activity_id: 'vm_fish_tap',
      level: 'Level 1',
      sub_level: null,
    });
    assert(s3Res.ok, `Therapist assignment failed with status ${s3Res.status}: ${JSON.stringify(s3Res.body)}`);
    assert(s3Res.body.status === 'ACTIVE', 'Therapist assignment must be ACTIVE');
    assert(s3Res.body.assigned_by === cfg.therapist.user_id, 'assigned_by must match therapist user_id');
    assert(s3Res.body.assigned_by_role === 'therapist', 'assigned_by_role must be therapist');
    const therapistAssignmentId = s3Res.body.assignment_id;
    console.log(`   ✓ Therapist created assignment: ${therapistAssignmentId} (vm_fish_tap Level 1)`);
    scenarioResults['Scenario 3: Therapist creates assignment for assigned learner'] = 'PASS';

    // ── Scenario 4: Child retrieves assignments (sees active only in UI) ─────
    console.log('\n[Scenario 4/10] Child retrieves assignments (sees active only in UI)...');
    await page.goto(APP_URL, { waitUntil: 'networkidle2' });
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, `hello, ${cfg.child1.name.toLowerCase()}`);
    await waitForBodyText(page, 'assigned practice activities');

    // Confirm the 3 active assigned cards are rendered
    await waitForBodyText(page, 'count friendly animals');
    await waitForBodyText(page, 'market store & money');
    await waitForBodyText(page, 'fish tapping explorer');

    // Confirm unassigned activities are NOT rendered
    const dashboardText = await page.evaluate(() => (document.body.innerText || '').toLowerCase());
    assert(!dashboardText.includes('animal & car memory match'), 'Unassigned Memory Cards must not appear');
    assert(!dashboardText.includes('finger path tracing'), 'Unassigned Finger Tracing must not appear');
    assert(!dashboardText.includes('phonics sound explorer'), 'Unassigned Phonics must not appear');
    console.log('   ✓ Child Dashboard displays strictly the 3 active assigned activity cards.');
    scenarioResults['Scenario 4: Child retrieves assignments (sees active only)'] = 'PASS';

    // ── Scenario 5: Child launches assigned activity (math_counting Level 1) ─
    console.log('\n[Scenario 5/10] Child launches assigned activity (math_counting Level 1)...');
    // Click "Play Activity" for Count Friendly Animals
    const launchedCounting = await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('.rounded-3xl'));
      const countCard = cards.find((c) => (c.innerText || '').includes('Count Friendly Animals'));
      if (!countCard) return false;
      const playBtn = countCard.querySelector('button');
      if (!playBtn) return false;
      playBtn.click();
      return true;
    });
    assert(launchedCounting, 'Could not find or click Play Activity for Count Friendly Animals');

    await waitForBodyText(page, 'tap each lions to count them');
    console.log('   ✓ CountingActivity loaded with Level 1 content (Lions) under assignmentId: ' + adminAssignmentId);
    scenarioResults['Scenario 5: Child launches assigned activity'] = 'PASS';

    // ── Scenario 6: Child completes activity (verifying session + attempt) ───
    console.log('\n[Scenario 6/10] Child completes activity (verifying session + attempt records)...');
    // Step 1: Lions (3). Options: 2, 3, 4
    await waitForButtonEnabled(page, '3');
    await clickButtonExact(page, '3');
    await sleep(1400);

    // Step 2: Elephants (4). Options: 3, 4, 5
    await waitForBodyText(page, 'tap each elephants to count them');
    await waitForButtonEnabled(page, '4');
    await clickButtonExact(page, '4');
    await sleep(1400);

    // Step 3: Giraffes (2). Options: 1, 2, 3
    await waitForBodyText(page, 'tap each giraffes to count them');
    await waitForButtonEnabled(page, '2');
    await clickButtonExact(page, '2');
    await sleep(1400);

    // Feedback Modal & Completion
    await waitForBodyText(page, 'outstanding work!');
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'assigned practice activities');

    // Verify session and attempt via API
    const sessRes = await apiFetch('GET', `/api/activity-sessions/child/${cfg.child1.child_id}?activity_id=math_counting`, child1Token);
    assert(sessRes.ok, 'Failed to fetch activity sessions');
    const sessionsList = Array.isArray(sessRes.body) ? sessRes.body : (sessRes.body?.items || sessRes.body?.sessions || []);
    const completedSessions = sessionsList.filter((s) => s.status === 'COMPLETED');
    assert(completedSessions.length >= 1, 'At least 1 COMPLETED session required');
    const latestSession = completedSessions[0];
    assert(latestSession.assignment_id === adminAssignmentId, `Session assignment_id must match ${adminAssignmentId}`);
    assert(latestSession.score === 3, 'Session score must be 3');
    assert(latestSession.max_score === 3, 'Session max_score must be 3');

    // Verify linked attempt
    const attRes = await apiFetch('GET', `/api/attempts/${cfg.child1.child_id}`, child1Token);
    assert(attRes.ok, 'Failed to fetch child attempts');
    const attemptsList = Array.isArray(attRes.body) ? attRes.body : (attRes.body?.items || []);
    const matchingAttempt = attemptsList.find((a) => a.session_id === latestSession.session_id);
    assert(matchingAttempt, 'Completed session must have matching attempt record');
    assert(matchingAttempt.assignment_id === adminAssignmentId, 'Attempt assignment_id must link to assignment');
    assert(matchingAttempt.accuracy === 1.0, 'Attempt accuracy must be 1.0');
    console.log(`   ✓ Session ${latestSession.session_id} and Attempt ${matchingAttempt.attempt_id} verified with assignment_id ${adminAssignmentId}`);
    scenarioResults['Scenario 6: Child completes activity (session + attempt linkage)'] = 'PASS';

    // ── Scenario 7: Child launches unassigned activity (blocked / 403) ───────
    console.log('\n[Scenario 7/10] Child launches unassigned activity (blocked with 403)...');
    const s7Res = await apiFetch('POST', '/api/activity-sessions/start', child1Token, {
      child_id: cfg.child1.child_id,
      activity_id: 'mem_cards',
      level: 'Level 1',
      sub_level: null,
      steps_total: 3,
      max_score: 3,
    });
    assert(s7Res.status === 403, `Unassigned activity must return 403, got ${s7Res.status}`);
    assert(
      (s7Res.body?.detail || '').toLowerCase().includes('not actively assigned'),
      `Expected not actively assigned error message, got: ${JSON.stringify(s7Res.body)}`
    );
    console.log('   ✓ Unassigned activity launch blocked with 403 Forbidden: ' + s7Res.body.detail);
    scenarioResults['Scenario 7: Child launches unassigned activity (blocked / 403)'] = 'PASS';

    // ── Scenario 8: Paused assignment launch blocked (409 Conflict) ───────────
    console.log('\n[Scenario 8/10] Paused assignment launch blocked (409 Conflict)...');
    // Pause the Teacher's math_money assignment
    const pauseRes = await apiFetch(
      'PATCH',
      `/api/children/${cfg.child1.child_id}/assignments/${teacherAssignmentId}`,
      teacherToken,
      { status: 'PAUSED' }
    );
    assert(pauseRes.status === 200, `Pause assignment failed with ${pauseRes.status}`);
    assert(pauseRes.body.status === 'PAUSED', 'Assignment status must be PAUSED');

    // Child attempts to start session for math_money with that assignmentId
    const s8Res = await apiFetch('POST', '/api/activity-sessions/start', child1Token, {
      child_id: cfg.child1.child_id,
      activity_id: 'math_money',
      assignment_id: teacherAssignmentId,
      level: 'Level 1',
      sub_level: null,
      steps_total: 3,
      max_score: 3,
    });
    assert(s8Res.status === 409, `Paused assignment launch must return 409, got ${s8Res.status}`);
    assert(
      (s8Res.body?.detail || '').toLowerCase().includes('not active'),
      `Expected not active message, got: ${JSON.stringify(s8Res.body)}`
    );
    console.log('   ✓ Paused assignment launch blocked with 409 Conflict: ' + s8Res.body.detail);
    scenarioResults['Scenario 8: Paused assignment launch blocked (409 Conflict)'] = 'PASS';

    // ── Scenario 9: Cross-learner access blocked (403 Forbidden) ─────────────
    console.log('\n[Scenario 9/10] Cross-learner access blocked (403 Forbidden)...');
    // 9a: Teacher attempts to assign Child 2 (who belongs to another teacher)
    const s9aRes = await apiFetch('POST', `/api/children/${cfg.child2.child_id}/assignments`, teacherToken, {
      activity_id: 'lit_phonics',
      level: 'Level 1',
      sub_level: null,
    });
    assert(s9aRes.status === 403, `Teacher assigning unrelated child must return 403, got ${s9aRes.status}`);

    // 9b: Child 1 attempts to retrieve Child 2 assignments
    const s9bRes = await apiFetch('GET', `/api/children/${cfg.child2.child_id}/assignments`, child1Token);
    assert(s9bRes.status === 403, `Child accessing another child's assignments must return 403, got ${s9bRes.status}`);

    console.log('   ✓ Cross-learner access blocked for unauthorized teacher and peer child with 403 Forbidden.');
    scenarioResults['Scenario 9: Cross-learner access blocked (403 Forbidden)'] = 'PASS';

    // ── Scenario 10: Assignment history audit trail preserved ────────────────
    console.log('\n[Scenario 10/10] Assignment history audit trail preserved...');
    const s10Res = await apiFetch('GET', `/api/children/${cfg.child1.child_id}/assignment-history`, teacherToken);
    assert(s10Res.status === 200, `Fetch assignment history failed with status ${s10Res.status}`);
    const historyList = s10Res.body;
    assert(Array.isArray(historyList), 'History must be an array');
    assert(historyList.length >= 1, 'History must contain audit events');

    // Verify the paused action on teacherAssignmentId is in history
    const pausedEvent = historyList.find(
      (h) => h.assignment_id === teacherAssignmentId && (h.new_status === 'PAUSED' || h.status === 'PAUSED')
    );
    assert(pausedEvent, 'Assignment history must record the PAUSED transition event');

    console.log(`   ✓ Assignment history audit trail verified (${historyList.length} total entries recorded).`);
    scenarioResults['Scenario 10: Assignment history audit trail preserved'] = 'PASS';

  } finally {
    await browser.close();
  }

  console.log('\n============================================================');
  console.log('PHASE 2B.6.1 EDGE E2E TEST RESULTS:');
  console.log('============================================================');
  let passCount = 0;
  for (const [scen, outcome] of Object.entries(scenarioResults)) {
    console.log(`  ${scen}: ${outcome}`);
    if (outcome === 'PASS') passCount++;
  }
  console.log('============================================================');
  console.log(`SUMMARY: ${passCount}/10 Scenarios PASSED (0 FAILED, 0 BLOCKED)`);
  console.log('============================================================\n');

  if (passCount !== 10) {
    process.exit(1);
  }
}

run().catch((err) => {
  console.error('\n[FATAL] E2E Run Failed:', err);
  process.exit(1);
});

