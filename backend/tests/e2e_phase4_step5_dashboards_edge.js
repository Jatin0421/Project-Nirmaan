/**
 * Phase 4 Step 5 Real Browser Five-Dashboard E2E Verification
 *
 * Verifies end-to-end persistence & display across ALL 5 NIRMAAN dashboards in Microsoft Edge:
 *   1. Child plays & completes Count Friendly Animals -> updates My Badges from empty to earned
 *   2. Linked Parent sees real completed session & milestone without fabricated bursts
 *   3. Assigned Teacher sees centralized progress summary, completion rate, accuracy, & sessions
 *   4. Assigned Therapist sees centralized rehab telemetry, session history, & observation panel
 *   5. Admin sees Platform Activity & Session Reporting without clinical/diagnostic leakage
 *   6. Unrelated Teacher, Unrelated Parent, and non-Admin roles receive HTTP 403 on unauthorized APIs
 */

const fs = require('fs');
const path = require('path');
const puppeteer = require(path.resolve(__dirname, '../../frontend/node_modules/puppeteer-core'));

const EDGE_PATH = process.env.EDGE_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const APP_URL = process.env.E2E_APP_URL || 'http://127.0.0.1:5173/';
const AUTH_EMU_HOST = process.env.FIREBASE_AUTH_EMULATOR_HOST || '127.0.0.1:9099';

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

async function waitForBodyText(page, substring, timeoutMs = 20000) {
  const target = substring.toLowerCase();
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const txt = await page.evaluate(() => (document.body.innerText || '').toLowerCase());
    if (txt.includes(target)) return txt;
    await sleep(150);
  }
  const actual = await page.evaluate(() => document.body.innerText || '');
  throw new Error(`Timeout waiting for text "${substring}". Current snippet: ${actual.slice(0, 600)}`);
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

async function apiGet(apiPath, token) {
  const res = await fetch(`${APP_URL.replace(/\/$/, '')}${apiPath}`, {
    method: 'GET',
    headers: { Authorization: `Bearer ${token}` },
  });
  let body = null;
  try {
    body = await res.json();
  } catch (_) {}
  return { status: res.status, body };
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
}

async function logoutThroughUI(page) {
  await page.waitForSelector('button[aria-label="Sign out of Nirmaan"]', { timeout: 10000 });
  await page.click('button[aria-label="Sign out of Nirmaan"]');
  await page.waitForSelector('#nirmaan-email', { timeout: 12000 });
}

async function clickButtonContaining(page, substring) {
  const target = substring.toLowerCase();
  const ok = await page.evaluate((sub) => {
    const btns = Array.from(document.querySelectorAll('button')).filter(
      (b) => !b.disabled && (b.innerText || '').toLowerCase().includes(sub)
    );
    if (!btns.length) return false;
    btns[0].click();
    return true;
  }, target);
  assert(ok, `Expected enabled button containing "${substring}"`);
}

async function clickButtonExact(page, exact) {
  const ok = await page.evaluate((val) => {
    const btns = Array.from(document.querySelectorAll('button')).filter(
      (b) => !b.disabled && (b.innerText || '').trim() === val
    );
    if (!btns.length) return false;
    btns[0].click();
    return true;
  }, exact);
  assert(ok, `Expected enabled button with text "${exact}"`);
}

async function waitForButtonEnabled(page, exact, timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const ready = await page.evaluate((val) => {
      return Array.from(document.querySelectorAll('button')).some(
        (b) => !b.disabled && (b.innerText || '').trim() === val
      );
    }, exact);
    if (ready) return;
    await sleep(100);
  }
  throw new Error(`Timeout waiting for enabled button "${exact}"`);
}

async function run() {
  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--window-size=1366,900'],
  });

  const server500s = [];
  const consoleErrors = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1366, height: 900 });

    page.on('response', (resp) => {
      if (resp.status() >= 500) {
        server500s.push(`${resp.status()} ${resp.url()}`);
      }
    });
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (!txt.includes('favicon')) consoleErrors.push(txt);
      }
    });

    // 1. CHILD: Check empty state first -> then play & complete Count Friendly Animals -> verify Badges updated
    await page.goto(APP_URL, { waitUntil: 'networkidle2' });
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'count friendly animals');

    await clickButtonContaining(page, 'my badges');
    const emptyChildTxt = await waitForBodyText(page, 'no activities completed yet');
    assert(!emptyChildTxt.includes('counting champion'), 'Must not render static hardcoded badges');

    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'count friendly animals');
    await clickButtonContaining(page, 'play activity');
    await waitForBodyText(page, 'count the animals');
    for (const ans of ['3', '4', '2']) {
      await waitForButtonEnabled(page, ans);
      await clickButtonExact(page, ans);
      await sleep(1350);
    }
    await waitForBodyText(page, 'outstanding work!');
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'count friendly animals');

    await clickButtonContaining(page, 'my badges');
    const earnedChildTxt = await waitForBodyText(page, 'first activity completed');
    assert(earnedChildTxt.includes('count friendly animals'), 'Child Badges should list completed Counting game');
    assert(earnedChildTxt.includes('earned!'), 'Child milestone should be earned after completion');
    await logoutThroughUI(page);
    console.log('✓ Step 1: Child empty badges -> live game completion -> updated Badges verified');

    // 2. LINKED PARENT: Check centralized report shows Aarav's completed activity without fabricated claims
    await loginThroughUI(page, cfg.parent.email, cfg.parent.password);
    await waitForBodyText(page, 'parent & family portal');
    const parentTxt = await waitForBodyText(page, 'first activity completed');
    assert(parentTxt.includes('count friendly animals'), 'Parent must see completed Counting session');
    assert(parentTxt.includes('100%'), 'Parent must see 100% completion/accuracy');
    assert(!parentTxt.includes('15-minute bursts'), 'Parent must not show fabricated 15-minute bursts text');
    await logoutThroughUI(page);
    console.log('✓ Step 2: Parent Dashboard verified in Edge');

    // 3. ASSIGNED TEACHER: Check roster & centralized educational reporting
    await loginThroughUI(page, cfg.teacher.email, cfg.teacher.password);
    await waitForBodyText(page, 'centralized progress summary');
    const teacherTxt = await waitForBodyText(page, 'activity session lifecycle history');
    assert(teacherTxt.includes('step5 learner aarav'), 'Teacher must see assigned learner');
    assert(teacherTxt.includes('count friendly animals'), 'Teacher must see Counting session');
    assert(teacherTxt.includes('100%'), 'Teacher must see 100% accuracy/completion rate');
    await logoutThroughUI(page);
    console.log('✓ Step 3: Teacher Dashboard verified in Edge');

    // 4. ASSIGNED THERAPIST: Check telemetry vs observations separation + session history
    await loginThroughUI(page, cfg.therapist.email, cfg.therapist.password);
    await waitForBodyText(page, 'therapy & rehabilitation portal');
    const thpTxt = await waitForBodyText(page, 'measured fine-motor & opencv path tracing');
    assert(thpTxt.includes('step5 learner aarav'), 'Therapist must see assigned learner');
    assert(thpTxt.includes('count friendly animals'), 'Therapist must see learner session history');
    await logoutThroughUI(page);
    console.log('✓ Step 4: Therapist Dashboard verified in Edge');

    // 5. ADMIN: Check Platform Activity & Session Reporting + privacy
    await loginThroughUI(page, cfg.admin.email, cfg.admin.password);
    await waitForBodyText(page, 'platform activity & session reporting');
    const admTxt = await waitForBodyText(page, 'activity usage breakdown');
    assert(admTxt.includes('step5 learner aarav'), 'Admin overview shows recent platform session');
    assert(admTxt.includes('count friendly animals'), 'Admin overview shows Counting usage');
    assert(!admTxt.includes('secret clinical baseline note'), 'Admin UI must not display clinical notes');
    await logoutThroughUI(page);
    console.log('✓ Step 5: Admin Dashboard Platform Reporting verified in Edge');

    // 6. CROSS-ROLE AUTHORIZATION CHECKS (403 enforcement)
    const unrelTeacherToken = await getEmulatorIdToken(cfg.unrelatedTeacher.email, cfg.unrelatedTeacher.password);
    const unrelParentToken = await getEmulatorIdToken(cfg.unrelatedParent.email, cfg.unrelatedParent.password);
    const teacherToken = await getEmulatorIdToken(cfg.teacher.email, cfg.teacher.password);
    const adminToken = await getEmulatorIdToken(cfg.admin.email, cfg.admin.password);

    const r1 = await apiGet(`/api/reports/child/${cfg.childId}`, unrelTeacherToken);
    assert(r1.status === 403, `Expected 403 for unrelated teacher, got ${r1.status}`);

    const r2 = await apiGet(`/api/reports/child/${cfg.childId}`, unrelParentToken);
    assert(r2.status === 403, `Expected 403 for unrelated parent, got ${r2.status}`);

    const r3 = await apiGet('/api/reports/admin/overview', teacherToken);
    assert(r3.status === 403, `Expected 403 for teacher accessing admin overview, got ${r3.status}`);

    const r4 = await apiGet('/api/reports/admin/overview', adminToken);
    assert(r4.status === 200, `Expected 200 for admin overview, got ${r4.status}`);
    const serialized = JSON.stringify(r4.body);
    assert(!serialized.includes('Secret clinical baseline note'), 'Admin overview API leaked initial_observations');
    assert(!serialized.includes('secret-guardian@example.org'), 'Admin overview API leaked guardian_contact');
    assert(!serialized.includes('support_context'), 'Admin overview API leaked support_context');
    console.log('✓ Step 6: Cross-role 403 & Admin privacy enforcement verified');

    assert(server500s.length === 0, `Encountered server 5xx responses: ${server500s.join('; ')}`);
    assert(consoleErrors.length === 0, `Encountered browser console errors: ${consoleErrors.join('; ')}`);
    console.log('ALL PHASE 4 STEP 5 EDGE DASHBOARD E2E CHECKS PASSED!');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('Step 5 E2E Failed:', err);
  process.exit(1);
});

