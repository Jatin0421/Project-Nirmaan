/**
 * Phase 3 Automated Five-Dashboard Browser E2E Verification
 *
 * Uses Microsoft Edge + Puppeteer-core against:
 *   - Vite dev server (http://127.0.0.1:5173) with VITE_USE_FIREBASE_EMULATOR=true
 *   - FastAPI backend (http://127.0.0.1:8000) with isolated synthetic JSON store
 *   - Firebase Auth Emulator (127.0.0.1:9099) & Firestore Emulator (127.0.0.1:8080)
 *
 * Strictly uses synthetic emulator accounts provided via E2E_CONFIG_JSON.
 */

const fs = require('fs');
const path = require('path');
const puppeteer = require(path.resolve(__dirname, '../../frontend/node_modules/puppeteer-core'));

const EDGE_PATH = process.env.EDGE_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const APP_URL = process.env.E2E_APP_URL || 'http://127.0.0.1:5173/';
const AUTH_EMU_HOST = process.env.FIREBASE_AUTH_EMULATOR_HOST || '127.0.0.1:9099';
const PROJECT_ID = process.env.FIREBASE_PROJECT_ID || 'demo-nirmaan-dev';

const configPath = process.env.E2E_CONFIG_JSON;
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

async function waitForBodyText(page, substring, timeoutMs = 15000) {
  const target = substring.toLowerCase();
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const txt = await page.evaluate(() => (document.body.innerText || '').toLowerCase());
    if (txt.includes(target)) return txt;
    await sleep(200);
  }
  const actual = await page.evaluate(() => document.body.innerText || '');
  throw new Error(`Timeout waiting for text "${substring}". Current snippet: ${actual.slice(0, 400)}`);
}

async function loginThroughUI(page, email, password) {
  await page.waitForSelector('#nirmaan-email', { timeout: 10000 });
  await page.waitForSelector('#nirmaan-password', { timeout: 10000 });
  await page.evaluate(() => {
    const e = document.querySelector('#nirmaan-email');
    const p = document.querySelector('#nirmaan-password');
    if (e) e.value = '';
    if (p) p.value = '';
  });
  await page.type('#nirmaan-email', email);
  await page.type('#nirmaan-password', password);
  await Promise.all([
    page.click('button[type="submit"]'),
  ]);
}

async function logoutThroughUI(page) {
  await page.waitForSelector('button[title="Sign out of Nirmaan"]', { timeout: 10000 });
  await page.evaluate(() => {
    window.scrollTo(0, 0);
    const btn = document.querySelector('button[title="Sign out of Nirmaan"]');
    if (btn) btn.click();
  });
  await page.waitForSelector('#nirmaan-email', { timeout: 15000 });
  await sleep(300);
}

async function apiCallInBrowser(page, method, url, body = null) {
  // Uses the signed-in user's real Firebase ID token from IndexedDB / Auth Emulator session via page fetch
  // Wait: ApiService keeps authToken in module scope; let's sign in via Auth Emulator REST with current email/pass
  // OR read from a helper in window? No, we shouldn't modify production code to expose tokens!
  // Instead, pass explicit bearerToken fetched directly from Auth Emulator REST in Node for cross-role API tests.
  throw new Error('Use apiCallWithToken helper');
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
    const errText = await res.text();
    throw new Error(`Emulator sign-in failed for ${email}: ${res.status} ${errText}`);
  }
  const data = await res.json();
  return data.idToken;
}

async function apiFetchWithToken(method, apiPath, token, body = null) {
  const headers = { Authorization: `Bearer ${token}` };
  if (body !== null) headers['Content-Type'] = 'application/json';
  const res = await fetch(`${APP_URL.replace(/\/$/, '')}${apiPath}`, {
    method,
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });
  let payload = null;
  try {
    payload = await res.json();
  } catch (_) {}
  return { status: res.status, body: payload };
}

async function clickButtonByText(page, textSubstring, containerSelector = 'body') {
  const clicked = await page.evaluate((sub, sel) => {
    const root = document.querySelector(sel) || document.body;
    const buttons = Array.from(root.querySelectorAll('button'));
    const match = buttons.find((b) => !b.disabled && (b.innerText || '').toLowerCase().includes(sub.toLowerCase()));
    if (!match) return false;
    match.click();
    return true;
  }, textSubstring, containerSelector);
  assert(clicked, `Expected clickable enabled button containing "${textSubstring}"`);
}

async function run() {
  const results = {};
  const consoleErrors = [];
  const server500s = [];

  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--window-size=1366,900'],
  });

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1366, height: 900 });

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (!txt.includes('favicon')) {
          consoleErrors.push(txt);
        }
      }
    });
    page.on('response', (res) => {
      if (res.status() >= 500) {
        server500s.push(`${res.status()} ${res.url()}`);
      }
    });

    await page.goto(APP_URL, { waitUntil: 'networkidle0', timeout: 20000 });
    await page.waitForSelector('#nirmaan-email', { timeout: 10000 });

    // ── A. ADMIN DASHBOARD ───────────────────────────────────────────────────
    console.log('[E2E] A. Admin Dashboard...');
    await loginThroughUI(page, cfg.admin.email, cfg.admin.password);
    await waitForBodyText(page, 'central learner management');
    await waitForBodyText(page, cfg.child1.name.toLowerCase());
    const adminBody = await waitForBodyText(page, cfg.teacher1.name.toLowerCase());
    assert(adminBody.includes('system administration'), 'Admin System Administration header missing');
    assert(adminBody.includes(cfg.child1.name.toLowerCase()), 'Child 1 missing from Admin learner table');
    assert(adminBody.includes('not_provisioned'), 'Initial Auth: NOT_PROVISIONED status indicator missing');
    assert(adminBody.includes(cfg.teacher1.name.toLowerCase()), 'Teacher assignment visibility missing in Admin table');
    assert(adminBody.includes(cfg.therapist1.name.toLowerCase()), 'Therapist assignment visibility missing in Admin table');
    assert(adminBody.includes(cfg.parent1.name.toLowerCase()), 'Parent assignment visibility missing in Admin table');

    // Open ChildAuthStatusModal for Child 1 and Provision Firebase Access
    const openedAuthModal1 = await page.evaluate((childId) => {
      const rows = Array.from(document.querySelectorAll('tbody tr'));
      const row = rows.find((r) => (r.innerText || '').includes(childId));
      if (!row) return false;
      const btn = row.querySelector('button[title="Manage Firebase learner sign-in & activation"]');
      if (!btn) return false;
      btn.click();
      return true;
    }, cfg.child1.child_id);
    assert(openedAuthModal1, 'Could not open Auth modal for Child 1');

    await waitForBodyText(page, 'learner firebase access');
    await waitForBodyText(page, 'provision firebase access');
    await clickButtonByText(page, 'Provision Firebase Access');
    await waitForBodyText(page, 'send guardian reset email');
    const modalText1 = await page.evaluate(() => document.body.innerText || '');
    assert(!modalText1.includes('oobCode') && !modalText1.includes('reset-password'), 'Reset link leaked into Admin modal');
    assert(modalText1.includes('Send Guardian Reset Email'), 'Recovery email button missing after provisioning');
    assert(modalText1.includes('Suspend Sign-In'), 'Suspend button missing after provisioning');

    // Close modal
    const closeBtn1 = await page.waitForSelector('button[aria-label="Close access modal"]', { timeout: 5000 });
    await closeBtn1.click();
    await sleep(300);

    // Open ChildAuthStatusModal for Reconcile Child (FAILED_RETRYABLE) and verify Reconcile Access
    const openedReconcileModal = await page.evaluate((childId) => {
      const rows = Array.from(document.querySelectorAll('tbody tr'));
      const row = rows.find((r) => (r.innerText || '').includes(childId));
      if (!row) return false;
      const btn = row.querySelector('button[title="Manage Firebase learner sign-in & activation"]');
      if (!btn) return false;
      btn.click();
      return true;
    }, cfg.childReconcile.child_id);
    assert(openedReconcileModal, 'Could not open Auth modal for Reconcile learner');
    await waitForBodyText(page, 'failed_retryable');
    await waitForBodyText(page, 'reconcile access');
    await clickButtonByText(page, 'Reconcile Access');
    await waitForBodyText(page, 'send guardian reset email');
    const closeBtn2 = await page.waitForSelector('button[aria-label="Close access modal"]', { timeout: 5000 });
    await closeBtn2.click();
    await sleep(300);

    // Verify Audit History panel shows CHILD_AUTH_PROVISIONED / CHILD_AUTH_RECONCILED
    await waitForBodyText(page, 'operational audit logs');
    const auditBody = await waitForBodyText(page, 'child_auth_reconciled');
    assert(
      auditBody.includes('child_auth_provisioned') && auditBody.includes('child_auth_reconciled'),
      'Admin Audit History missing provisioning/reconcile events'
    );
    results['A. Admin Dashboard'] = 'PASS';
    await logoutThroughUI(page);

    // ── B. TEACHER DASHBOARD ─────────────────────────────────────────────────
    console.log('[E2E] B. Teacher Dashboard...');
    await loginThroughUI(page, cfg.teacher1.email, cfg.teacher1.password);
    await waitForBodyText(page, 'special educator workspace');
    const teacherBody = await waitForBodyText(page, cfg.child1.name.toLowerCase());
    assert(
      teacherBody.includes('learner registration is managed centrally by the nirmaan administrator.'),
      'Admin-managed registration notice missing on Teacher Dashboard'
    );
    assert(teacherBody.includes(cfg.child1.name.toLowerCase()), 'Assigned Child 1 missing from Teacher roster');
    assert(!teacherBody.includes(cfg.child2.name.toLowerCase()), 'Unassigned Child 2 leaked into Teacher roster');

    // Verify 6-game dropdown & Level + Sub-level assignment
    await page.waitForSelector('select[aria-label="Implemented Activity"] option[value="math_counting"]', { timeout: 10000 });
    const gameOptions = await page.$$eval('select[aria-label="Implemented Activity"] option', (opts) =>
      opts.map((o) => o.value)
    );
    assert(gameOptions.length === 6, `Expected exactly 6 assignable games, found ${gameOptions.length}: ${gameOptions}`);
    for (const reqGame of ['math_counting', 'math_money', 'lit_phonics', 'motor_trace', 'vm_fish_tap', 'mem_cards']) {
      assert(gameOptions.includes(reqGame), `Missing assignable game ${reqGame}`);
    }

    await page.select('select[aria-label="Implemented Activity"]', 'math_counting');
    await page.select('select[aria-label="Assignment Level"]', 'Level 2');
    await page.waitForSelector('select[aria-label="Assignment Sub-level"] option[value="A"]', { timeout: 5000 });
    await page.select('select[aria-label="Assignment Sub-level"]', 'A');
    await clickButtonByText(page, 'Assign');
    await waitForBodyText(page, 'practice assignment updated.');
    const afterAssignText = await waitForBodyText(page, 'level 2 • sub-level: a');
    assert(afterAssignText.includes('count with friendly animals'), 'Assigned math_counting card missing');

    // Verify Assignment History
    await clickButtonByText(page, 'History (');
    await waitForBodyText(page, 'assignment change audit trail');
    const histBody = await waitForBodyText(page, 'math_counting [created]');
    assert(histBody.includes('math_counting [created]'), 'Assignment history missing math_counting CREATED entry');
    results['B. Teacher Dashboard'] = 'PASS';
    await logoutThroughUI(page);

    // ── C. THERAPIST DASHBOARD ───────────────────────────────────────────────
    console.log('[E2E] C. Therapist Dashboard...');
    await loginThroughUI(page, cfg.therapist1.email, cfg.therapist1.password);
    await waitForBodyText(page, 'therapist workspace');
    const therapistBody = await waitForBodyText(page, 'opencv geometric path tracing history');
    assert(therapistBody.includes(cfg.child1.name.toLowerCase()), 'Assigned Child 1 missing from Therapist workspace');
    assert(!therapistBody.includes(cfg.child2.name.toLowerCase()), 'Unassigned Child 2 leaked into Therapist workspace');

    // Verify existing assessment interface present (without creating fabricated clinical assessments)
    assert(therapistBody.includes('opencv geometric path tracing history'), 'OpenCV assessment section missing');
    assert(therapistBody.includes('therapy session notes & recommendations'), 'Therapy notes section missing');

    // Goal management (+ Add Goal)
    await clickButtonByText(page, '+ Add Goal');
    await page.waitForSelector('input[placeholder="Goal title..."]', { timeout: 5000 });
    await page.type('input[placeholder="Goal title..."]', 'Visual scanning E2E goal');
    await clickButtonByText(page, 'Save');
    await waitForBodyText(page, 'visual scanning e2e goal');

    // Activity assignment via Therapist
    await page.waitForSelector('select[aria-label="Implemented Activity"] option[value="vm_fish_tap"]', { timeout: 10000 });
    await page.select('select[aria-label="Implemented Activity"]', 'vm_fish_tap');
    await page.select('select[aria-label="Assignment Level"]', 'Level 1');
    await page.waitForSelector('select[aria-label="Assignment Sub-level"] option[value="A"]', { timeout: 5000 });
    await page.select('select[aria-label="Assignment Sub-level"]', 'A');
    await clickButtonByText(page, 'Assign');
    await waitForBodyText(page, 'supportive visual tracking: fish tapping');
    results['C. Therapist Dashboard'] = 'PASS';
    await logoutThroughUI(page);

    // ── D. PARENT DASHBOARD ──────────────────────────────────────────────────
    console.log('[E2E] D. Parent Dashboard...');
    await loginThroughUI(page, cfg.parent1.email, cfg.parent1.password);
    await waitForBodyText(page, 'parent & family portal');
    await waitForBodyText(page, 'assigned practice plan & goals (read-only)');
    const parentBody = await waitForBodyText(page, 'supportive visual tracking: fish tapping');
    assert(parentBody.includes(cfg.child1.name.toLowerCase()), 'Linked Child 1 missing from Parent Dashboard');
    assert(!parentBody.includes(cfg.child2.name.toLowerCase()), 'Unrelated Child 2 leaked into Parent Dashboard');
    assert(parentBody.includes('assigned practice plan & goals (read-only)'), 'Read-only practice plan heading missing');
    assert(parentBody.includes('count with friendly animals'), 'Assigned Math game missing in Parent view');
    assert(parentBody.includes('supportive visual tracking: fish tapping'), 'Assigned Fish game missing in Parent view');
    assert(parentBody.includes('visual scanning e2e goal'), 'Created goal missing in Parent view');
    const parentFormCount = await page.$$eval('form', (forms) => forms.length);
    assert(parentFormCount === 0, `Expected 0 mutation forms on read-only Parent Dashboard, found ${parentFormCount}`);
    results['D. Parent Dashboard'] = 'PASS';
    await logoutThroughUI(page);

    // ── E. CHILD DASHBOARD + ACTIVATION + DEACTIVATED BLOCK ──────────────────
    console.log('[E2E] E. Child Dashboard (Firebase Emulator OOB activation + Login)...');
    // Retrieve Child 1 provisioning status & OOB code from Auth Emulator (mimicking guardian email click)
    const adminToken = await getEmulatorIdToken(cfg.admin.email, cfg.admin.password);
    const provStatusRes = await apiFetchWithToken(
      'GET',
      `/api/admin/provisioning-status/${cfg.child1.child_id}`,
      adminToken
    );
    assert(provStatusRes.status === 200, `Expected 200 fetching Child 1 prov status, got ${provStatusRes.status}`);
    const childLoginEmail = provStatusRes.body.learner_login_email;
    assert(childLoginEmail && !childLoginEmail.endsWith('.local'), `Invalid child login email: ${childLoginEmail}`);

    const oobRes = await fetch(
      `http://${AUTH_EMU_HOST}/emulator/v1/projects/${PROJECT_ID}/oobCodes`,
      { method: 'GET' }
    );
    assert(oobRes.ok, 'Failed to read OOB codes from Auth Emulator');
    const oobData = await oobRes.json();
    const childOob = (oobData.oobCodes || [])
      .filter((c) => (c.email || '').toLowerCase() === childLoginEmail.toLowerCase())
      .pop();
    assert(childOob && childOob.oobCode, `No OOB reset code issued in Auth Emulator for ${childLoginEmail}`);

    const childPassword = cfg.child1.password;
    const resetConfirmRes = await fetch(
      `http://${AUTH_EMU_HOST}/identitytoolkit.googleapis.com/v1/accounts:resetPassword?key=fake-emu-key`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ oobCode: childOob.oobCode, newPassword: childPassword }),
      }
    );
    assert(resetConfirmRes.ok, 'Failed to set synthetic Child password via Auth Emulator OOB code');

    await loginThroughUI(page, childLoginEmail, childPassword);
    await waitForBodyText(page, `hello, ${cfg.child1.name.toLowerCase()}`);
    const childBody = await waitForBodyText(page, 'count friendly animals');
    assert(childBody.includes('count friendly animals'), 'Assigned Count Friendly Animals missing on Child Dashboard');
    assert(childBody.includes('fish tapping explorer'), 'Assigned Fish Tapping Explorer missing on Child Dashboard');
    assert(childBody.includes('level 2') && childBody.includes('sub-level a'), 'Expected Level 2 Sub-level A missing on Child Dashboard');
    assert(childBody.includes('level 1') && childBody.includes('sub-level a'), 'Expected Level 1 Sub-level A missing on Child Dashboard');

    for (const hiddenTitle of [
      'market store & money',
      'phonics sound explorer',
      'finger path tracing',
      'animal & car memory match',
    ]) {
      assert(!childBody.includes(hiddenTitle), `Unassigned game "${hiddenTitle}" should be hidden from Child Dashboard`);
    }

    // Confirm backend transitioned Child 1 from PENDING_ACTIVATION -> ACTIVE
    const postActivateStatus = await apiFetchWithToken(
      'GET',
      `/api/admin/provisioning-status/${cfg.child1.child_id}`,
      adminToken
    );
    assert(
      postActivateStatus.body.auth_provisioning_state === 'ACTIVE',
      `Expected Child 1 auth state ACTIVE after sign-in, got ${postActivateStatus.body.auth_provisioning_state}`
    );

    const childToken = await getEmulatorIdToken(childLoginEmail, childPassword);
    // Run active-child RBAC isolation checks BEFORE deactivating Child 1
    const activeChildChecks = [
      ['Child -> other child GET', await apiFetchWithToken('GET', `/api/children/${cfg.child2.child_id}`, childToken), 403],
      ['Child -> Admin provision-auth', await apiFetchWithToken('POST', `/api/admin/children/${cfg.child1.child_id}/provision-auth`, childToken, {}), 403],
      ['Child -> create assignment', await apiFetchWithToken('POST', `/api/children/${cfg.child1.child_id}/assignments`, childToken, { activity_id: 'mem_cards', level: 'Level 1' }), 403],
    ];
    for (const [label, resp, expected] of activeChildChecks) {
      assert(resp.status === expected, `${label} expected HTTP ${expected}, got ${resp.status}`);
    }
    await logoutThroughUI(page);

    // Verify deactivated child login is blocked
    const deactRes = await apiFetchWithToken(
      'PATCH',
      `/api/children/${cfg.child1.child_id}/status`,
      adminToken,
      { is_active: false, reason: 'TEMPORARY_LEAVE' }
    );
    assert(deactRes.status === 200 && deactRes.body.is_active === false, 'Admin failed to deactivate Child 1');

    await loginThroughUI(page, childLoginEmail, childPassword);
    const blockedBody = await waitForBodyText(page, 'unable to sign in');
    assert(!blockedBody.includes('assigned practice activities'), 'Deactivated child accessed dashboard');
    results['E. Child Dashboard (incl. Deactivated Block)'] = 'PASS';

    // ── F. CROSS-ROLE SECURITY CHECKS (API WITH REAL EMULATOR ID TOKENS) ────
    console.log('[E2E] F. Cross-Role Security Checks...');
    const tchrToken = await getEmulatorIdToken(cfg.teacher1.email, cfg.teacher1.password);
    const thpToken = await getEmulatorIdToken(cfg.therapist1.email, cfg.therapist1.password);
    const parToken = await getEmulatorIdToken(cfg.parent1.email, cfg.parent1.password);

    const crossChecks = [
      ['Teacher -> unassigned learner GET', await apiFetchWithToken('GET', `/api/children/${cfg.child2.child_id}`, tchrToken), 403],
      ['Therapist -> unassigned learner GET', await apiFetchWithToken('GET', `/api/children/${cfg.child2.child_id}`, thpToken), 403],
      ['Parent -> unrelated child GET', await apiFetchWithToken('GET', `/api/children/${cfg.child2.child_id}`, parToken), 403],
      ['Teacher -> Admin provision-auth', await apiFetchWithToken('POST', `/api/admin/children/${cfg.child1.child_id}/provision-auth`, tchrToken, {}), 403],
      ['Therapist -> Admin provision-auth', await apiFetchWithToken('POST', `/api/admin/children/${cfg.child1.child_id}/provision-auth`, thpToken, {}), 403],
      ['Parent -> Admin provision-auth', await apiFetchWithToken('POST', `/api/admin/children/${cfg.child1.child_id}/provision-auth`, parToken, {}), 403],
      ['Parent -> create assignment', await apiFetchWithToken('POST', `/api/children/${cfg.child1.child_id}/assignments`, parToken, { activity_id: 'mem_cards', level: 'Level 1' }), 403],
      ['Deactivated Child -> /auth/me (revoked/blocked)', await apiFetchWithToken('GET', '/api/auth/me', childToken), [401, 403]],
    ];

    for (const [label, resp, expected] of crossChecks) {
      const ok = Array.isArray(expected) ? expected.includes(resp.status) : resp.status === expected;
      assert(ok, `${label} expected HTTP ${expected}, got ${resp.status}`);
    }
    results['F. Cross-Role Security'] = 'PASS';

    assert(server500s.length === 0, `Unexpected HTTP 5xx responses: ${server500s.join('; ')}`);

    console.log('\n===== PHASE 3 EDGE E2E RESULTS =====');
    console.log(JSON.stringify({ results, consoleErrorsCount: consoleErrors.length }, null, 2));
    process.exit(0);
  } catch (err) {
    console.error('\n[E2E FAILURE]', err);
    console.error('Partial results:', results);
    console.error('Console errors:', consoleErrors);
    console.error('HTTP 500s:', server500s);
    process.exit(1);
  } finally {
    await browser.close();
  }
}

run();

